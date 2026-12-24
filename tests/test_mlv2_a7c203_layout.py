"""The v2 loader's ILCE-7C FW 2.03 target (MLV2_TARGET_A7C_203) against a7c_layout.py's FW203 block.

The binary-identity checks need the FW 2.03 libraries themselves (viewUnified2.so SHA-256
236532d4..., libObj.so a05b335e..., libtestcmd.so c0f79975..., im.elf ed01c9b3..., E0828).
They do NOT exist on this machine and are never committed, so they are skipped unless the
images are present (set A7C203_BINS_ROOT to a directory holding viewUnified2.so, libObj.so,
libtestcmd.so and im.elf from the ILCE-7C 2.03 nflasha15/nflasha7 unpack, or put them in
artifacts/ilce7c-203/). The source/header static checks (block extraction and constant parity
with a7c_layout.FW203_*) always run.
"""

import os
import re
import unittest
from pathlib import Path
from unittest import mock

from tools.native_camera.mlv2 import a7c_layout as layout

ROOT = Path(__file__).resolve().parents[1]
MLV2_DIR = ROOT / 'tools/native_camera/mlv2'
BINS_ROOT = Path(os.environ.get('A7C203_BINS_ROOT', '')) if os.environ.get('A7C203_BINS_ROOT') else (ROOT / 'artifacts/ilce7c-203')
VIEW_IMAGE = BINS_ROOT / 'viewUnified2.so'
LIBOBJ_IMAGE = BINS_ROOT / 'libObj.so'
TESTCMD_IMAGE = BINS_ROOT / 'libtestcmd.so'
IM_ELF_IMAGE = BINS_ROOT / 'im.elf'


def _block_after(text, marker):
    """The active #define block that follows MARKER, up to the next #elif/#else/#endif."""
    return re.split(r'#(?:elif|else|endif)\b', text.split(marker, 1)[1], maxsplit=1)[0]


def _hex_defines(block, pattern):
    return {name: int(value, 16)
            for name, value in re.findall(pattern, block)}


class TestA7C203View(unittest.TestCase):
    """Identity checks against the pinned FW 2.03 viewUnified2.so (skipped without the image)."""

    @classmethod
    def setUpClass(cls):
        if not VIEW_IMAGE.is_file():
            raise unittest.SkipTest('the ILCE-7C 2.03 viewUnified2.so is not present in this checkout')
        cls.image = VIEW_IMAGE.read_bytes()

    def test_image_identity(self):
        self.assertEqual(layout.FW203_VIEWUNIFIED2_SHA256,
                         __import__('hashlib').sha256(self.image).hexdigest())

    def test_three_view_hooks_resolve(self):
        hooks = layout.verify_fw203_view(self.image)
        self.assertEqual(hooks['set_root']['offset'], 0x800bc0)
        self.assertEqual(hooks['refresh']['offset'], 0x800ff8)
        self.assertEqual(hooks['open_item']['offset'], 0x8015bc)

    def test_plt_constants_resolve_to_stubs(self):
        hooks = layout.verify_fw203_view(self.image)
        self.assertEqual(hooks['SET_TEXT']['offset'], 0x1821ec)
        self.assertEqual(hooks['SET_MODE']['offset'], 0x18910c)

    def test_fw200_plt_entries_are_refused(self):
        # The FW 2.00 entries (0x181c84 / 0x188b7c) are other imports' entries in the 2.03 file,
        # as E2766 showed the reverse for the 2.00 file.
        for wrong in (0x181c84, 0x188b7c):
            constants = {**layout.FW203_CONSTANTS,
                         'SET_TEXT': {**layout.FW203_CONSTANTS['SET_TEXT'], 'a7c_203': wrong}}
            with mock.patch.object(layout, 'FW203_CONSTANTS', constants):
                with self.assertRaises(layout.LayoutMismatch):
                    layout.verify_fw203_view(self.image)

    def test_unknown_build_is_refused(self):
        with self.assertRaises(layout.LayoutMismatch):
            layout.verify_fw203_view(self.image, expect_sha256='0' * 64)

    def test_moved_site_is_refused(self):
        data = bytearray(self.image)
        off = layout.FW203_HOOKS['set_root']['a7c_203']
        data[off:off + 2] = b'\x00\x00'
        with self.assertRaises(layout.LayoutMismatch):
            layout.verify_fw203_view(bytes(data), expect_sha256=None)

    def test_rect_tables_resolve(self):
        out = layout.verify_fw203_view(self.image)
        self.assertEqual(out['rect_tbl1_slot6']['offset'], layout.FW203_RECT_TABLES['rect_tbl1_slot6']['a7c_203'])
        self.assertEqual(out['rect_tbl2_slot6']['offset'], layout.FW203_RECT_TABLES['rect_tbl2_slot6']['a7c_203'])


class TestA7C203LibObj(unittest.TestCase):
    """Identity checks against the pinned FW 2.03 libObj.so (skipped without the image)."""

    @classmethod
    def setUpClass(cls):
        if not LIBOBJ_IMAGE.is_file():
            raise unittest.SkipTest('the ILCE-7C 2.03 libObj.so is not present in this checkout')
        cls.image = LIBOBJ_IMAGE.read_bytes()

    def test_image_identity(self):
        import hashlib
        self.assertEqual(layout.FW203_LIBOBJ_SHA256, hashlib.sha256(self.image).hexdigest())

    def test_event_symbols_resolve(self):
        out = layout.verify_fw203_libobj(self.image)
        self.assertEqual(out['event_new']['offset'], 0x00108c40)
        self.assertEqual(out['event_ctor']['offset'], 0x008a02e9)
        self.assertEqual(out['event_push']['offset'], 0x008a1895)
        self.assertEqual(out['event_mgr']['offset'], 0x0148d210)
        self.assertEqual(out['got_reloc']['got'], 0x013d9e74)

    def test_unknown_build_is_refused(self):
        with self.assertRaises(layout.LayoutMismatch):
            layout.verify_fw203_libobj(self.image, expect_sha256='0' * 64)


class TestA7C203ShimCaveAndImElf(unittest.TestCase):
    """Identity checks for the FW 2.03 libtestcmd.so cave and im.elf (skipped without the images)."""

    def test_cave_identity_and_shape(self):
        if not TESTCMD_IMAGE.is_file():
            self.skipTest('the ILCE-7C 2.03 libtestcmd.so is not present in this checkout')
        import hashlib
        image = TESTCMD_IMAGE.read_bytes()
        self.assertEqual(layout.FW203_TESTCMD_SHA256, hashlib.sha256(image).hexdigest())
        cave = layout.FW203_CAVE
        self.assertEqual(len(image), cave['file_size'])
        self.assertEqual(cave['rx_filesz'], 0x203c)
        self.assertEqual(cave['shim_offset'], 0x2800)

    def test_im_elf_identity_and_entries(self):
        if not IM_ELF_IMAGE.is_file():
            self.skipTest('the ILCE-7C 2.03 im.elf is not present in this checkout')
        import hashlib
        image = IM_ELF_IMAGE.read_bytes()
        self.assertEqual(layout.FW203_IM_ELF_SHA256, hashlib.sha256(image).hexdigest())
        self.assertEqual(layout.FW203_IM_ELF['entry'], 0x92b1)
        self.assertEqual(layout.FW203_IM_ELF['main'], 0xa229)


class TestA7C203TargetWiring(unittest.TestCase):
    """Static checks that always run: the FW 2.03 target is wired and matches a7c_layout.FW203_*."""

    def test_mlv2_sources_define_a7c_203_target(self):
        for name in ('mlv2.h', 'mlv2_guard.c', 'core.c', 'mlv2_trampoline.S'):
            self.assertIn('#elif defined(MLV2_TARGET_A7C_203)',
                          (MLV2_DIR / name).read_text(encoding='utf-8'), name)
        for name in ('build_macos.sh', 'build_wsl.sh'):
            self.assertIn('target_defs=(-DMLV2_TARGET_A7C_203=1)',
                          (MLV2_DIR / name).read_text(encoding='utf-8'), name)
        package = (MLV2_DIR / 'package.py').read_text(encoding='utf-8')
        for name in ('"a7c_203"', '"ilce_7c_203"'):
            self.assertIn(name, package)

    def test_header_plt_offsets_match_the_layout(self):
        header = (MLV2_DIR / 'mlv2.h').read_text(encoding='utf-8')
        block = _block_after(header, '#elif defined(MLV2_TARGET_A7C_203)')
        values = _hex_defines(block, r'#define\s+MLV2_(SET_TEXT|SET_MODE)_OFF\s+(0x[0-9a-fA-F]+)u')
        self.assertEqual(values,
                         {name: row['a7c_203'] for name, row in layout.FW203_CONSTANTS.items()})

    def test_header_menu_refresh_and_v1_anchor_match_the_layout(self):
        header = (MLV2_DIR / 'mlv2.h').read_text(encoding='utf-8')
        block = _block_after(header, '#elif defined(MLV2_TARGET_A7C_203)')
        self.assertEqual(int(re.search(r'#define\s+MLV2_MENU_REFRESH_OFF\s+(0x[0-9a-fA-F]+)u', block).group(1), 16),
                         layout.FW203_MENU_REFRESH_OFF)
        anchor = re.search(r'#define\s+MLV2_V1_ANCHOR\s+\(MLV2_REF_VIEW_BASE \+ (0x[0-9a-fA-F]+)u\)', block)
        self.assertEqual(int(anchor.group(1), 16), layout.FW203_V1_ANCHOR['offset'])

    def test_header_flush_mask_matches_the_body(self):
        # Same ILCE-7C body as MLV2_TARGET_A7C: cacheflush stays on CPUs 0-1 (E9318).
        header = (MLV2_DIR / 'mlv2.h').read_text(encoding='utf-8')
        block = _block_after(header, '#elif defined(MLV2_TARGET_A7C_203)')
        self.assertEqual(int(re.search(r'#define\s+MLV2_FLUSH_CPU_MASK\s+(0x[0-9a-fA-F]+)u', block).group(1), 16), 0x3)
        sys_header = (MLV2_DIR / 'mlv2_sys.h').read_text(encoding='utf-8')
        self.assertIn('#ifndef MLV2_FLUSH_CPU_MASK', sys_header)

    def test_guard_hook_and_rect_offsets_match_the_layout(self):
        guard = (MLV2_DIR / 'mlv2_guard.c').read_text(encoding='utf-8')
        block = _block_after(guard, '#elif defined(MLV2_TARGET_A7C_203)')
        hooks = _hex_defines(block, r'#define\s+HOOK_(SET_ROOT|REFRESH|OPEN_ITEM)\s+\(REF_VIEW_BASE \+ (0x[0-9a-fA-F]+)u\)')
        self.assertEqual(hooks, {name.upper(): row['a7c_203'] for name, row in layout.FW203_HOOKS.items()})
        rects = _hex_defines(block, r'#define\s+(RECT_TBL[12]_SLOT6)\s+\(REF_VIEW_BASE \+ (0x[0-9a-fA-F]+)u\)')
        self.assertEqual(rects, {name.upper(): row['a7c_203'] for name, row in layout.FW203_RECT_TABLES.items()})

    def test_trampoline_hook_offsets_match_the_layout(self):
        text = (MLV2_DIR / 'mlv2_trampoline.S').read_text(encoding='utf-8')
        block = _block_after(text, '#elif defined(MLV2_TARGET_A7C_203)')
        hooks = {name: int(value, 16)
                 for name, value in re.findall(r'#define\s+HOOK_(SET_ROOT_OFF|REFRESH_OFF|OPEN_ITEM_OFF)\s+(0x[0-9a-fA-F]+)', block)}
        self.assertEqual(hooks, {name.upper() + '_OFF': row['a7c_203'] for name, row in layout.FW203_HOOKS.items()})

    def test_core_event_offsets_match_the_layout(self):
        core = (MLV2_DIR / 'core.c').read_text(encoding='utf-8')
        a7c = core.index('#elif defined(MLV2_TARGET_A7C)')
        block = _block_after(core[a7c:], '#elif defined(MLV2_TARGET_A7C_203)')
        values = _hex_defines(block, r'#define\s+REF_(EVMGR_DIRECT|OP_NEW|EV_CTOR|EVMGR_PUSH)\s+\(REF_LIBOBJ_BASE \+ (0x[0-9a-fA-F]+)u\)')
        events = layout.FW203_LIBOBJ_EVENTS
        self.assertEqual(values, {'EVMGR_DIRECT': events['event_mgr']['a7c_203'],
                                  'OP_NEW': events['event_new']['a7c_203'],
                                  'EV_CTOR': events['event_ctor']['a7c_203'],
                                  'EVMGR_PUSH': events['event_push']['a7c_203']})

    def test_core_guards_name_a7c_203_where_a7c_is_named(self):
        core = (MLV2_DIR / 'core.c').read_text(encoding='utf-8')
        # Every '#if' that enumerates targets by name and mentions A7C must also mention A7C_203,
        # except mtl_present() where A7C_203 has its own ModsTabLook hook branch.
        joined = re.sub(r'\\\n\s*', ' ', core)
        chains = re.findall(r'^#[ \t]*if\b(.*)$', joined, re.M)
        named = [c for c in chains if 'defined(MLV2_TARGET_A7C)' in c]
        mtl = [c for c in named if 'defined(MLV2_TARGET_ILCE7RM4A)' not in c]
        other = [c for c in named if c not in mtl]
        self.assertEqual(len(mtl), 1)
        self.assertGreaterEqual(len(other), 3)     # two CTX v2 checks, post_menu_key
        for cond in other:
            self.assertIn('defined(MLV2_TARGET_A7C_203)', cond, cond.strip())
        # mtl_present() must still have an explicit A7C_203 branch checking 0x0085321e.
        self.assertIn('#elif defined(MLV2_TARGET_A7C_203)   /* ModsTabLook */', core)

    def test_a7c_203_blocks_follow_the_a7c_blocks(self):
        # Mirrors the existing pattern: the FW 2.03 branch sits directly after the FW 2.00 branch.
        for name, nxt in (('mlv2.h', '#elif defined(MLV2_TARGET_ILCE7M3)'),
                          ('mlv2_guard.c', '#elif defined(MLV2_TARGET_ILCE7M3)'),
                          ('mlv2_trampoline.S', '#elif defined(MLV2_TARGET_ILCE7M3)'),
                          ('core.c', '#elif defined(MLV2_TARGET_ILCE7M3)')):
            text = (MLV2_DIR / name).read_text(encoding='utf-8')
            try:
                a7c = text.index('#elif defined(MLV2_TARGET_A7C)')
                new = text.index('#elif defined(MLV2_TARGET_A7C_203)', a7c)
                after = text.index(nxt)
            except ValueError as exc:
                self.fail(f'{name}: {exc}')
            self.assertLess(a7c, new, name)
            self.assertLess(new, after, name)

    def test_fw203_offsets_differ_from_fw200(self):
        for name, row in layout.FW203_HOOKS.items():
            self.assertNotEqual(row['a7c_203'], layout.HOOKS[name]['a7c'])
        for name, row in layout.FW203_CONSTANTS.items():
            self.assertNotEqual(row['a7c_203'], layout.CONSTANTS[name]['a7c'])
        self.assertNotEqual(layout.FW203_MENU_REFRESH_OFF, 0x7fada8)
        self.assertNotEqual(layout.FW203_V1_ANCHOR['offset'], layout.V1_ANCHOR['offset'])

    def test_a7c_203_layout_keeps_the_fw200_values(self):
        # The 2.03 constants were added beside them; nothing of the 2.00 block may move.
        self.assertEqual(layout.CONSTANTS['SET_TEXT']['a7c'], 0x181c84)
        self.assertEqual(layout.CONSTANTS['SET_MODE']['a7c'], 0x188b7c)
        self.assertEqual(layout.HOOKS['set_root']['a7c'], 0x7fa2e0)
        self.assertEqual(layout.HOOKS['refresh']['a7c'], 0x7fa718)
        self.assertEqual(layout.HOOKS['open_item']['a7c'], 0x7facdc)
        self.assertEqual(layout.RECT_TABLES['rect_tbl1_slot6']['a7c'], 0x9ff308)
        self.assertEqual(layout.RECT_TABLES['rect_tbl2_slot6']['a7c'], 0x9ff388)
        self.assertEqual(layout.V1_ANCHOR['offset'], 0xd9e550)


if __name__ == '__main__':
    unittest.main()
