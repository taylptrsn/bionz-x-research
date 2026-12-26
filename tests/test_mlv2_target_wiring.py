"""Every Mod Loader v2 target is wired into each per-body block of the loader sources.

mlv2.h, mlv2_guard.c, mlv2_trampoline.S and core.c pick each body's addresses with
'#if defined(MLV2_TARGET_X) ... #elif ... #else ... #endif' chains whose '#else' holds the ILCE-6400
addresses. A target whose '#elif' block is lost (for example when two target branches are merged)
still compiles, silently, with the ILCE-6400 addresses. These tests evaluate the chains the way the C
preprocessor does for each target of build_wsl.sh and check that every per-body address comes from a
branch that names that target. They also pin which targets take each shared path (4.04 replays, no
CTX v2 migration, no ModsTabLook, direct g_pEvtMgr, no native refresh), the V1_BUILDS list of
package.py, the per-target lines of build_wsl.sh and the CI builds. Adding a target means adding it here.
"""
import re
import unittest
from pathlib import Path
from tests.doc_pins import doc_pin  # doc/source-text pins run with PRISM_DOC_TESTS=1

ROOT = Path(__file__).resolve().parents[1]
MLV2 = ROOT / 'tools/native_camera/mlv2'

# build_wsl.sh --target -> the macro its target_defs define (ilce_6400 is every chain's #else).
TARGETS = {
    'ilce_6400': None,
    'ilce_6400a': 'MLV2_TARGET_ILCE6400A',
    'a6100': 'MLV2_TARGET_A6100',
    'a7c': 'MLV2_TARGET_A7C',
    'a7c_203': 'MLV2_TARGET_A7C_203',
    'ilce_7m3': 'MLV2_TARGET_ILCE7M3',
    'ilce_7rm3a': 'MLV2_TARGET_ILCE7RM3A',
    'zv_e10': 'MLV2_TARGET_ZVE10',
    'ilce_7rm4a': 'MLV2_TARGET_ILCE7RM4A',
}
# Per-body macros: every target other than ilce_6400 must define them in a branch that names it.
PER_BODY = {
    'mlv2.h': ('MLV2_REF_VIEW_BASE', 'MLV2_REF_TESTCMD_BASE', 'MLV2_SET_TEXT_OFF', 'MLV2_SET_MODE_OFF',
               'MLV2_V1_ANCHOR', 'MLV2_REF_SHIM_ADDR'),
    'mlv2_guard.c': ('HOOK_SET_ROOT', 'HOOK_REFRESH', 'HOOK_OPEN_ITEM', 'RECT_TBL1_SLOT6', 'RECT_TBL2_SLOT6',
                     'RECT_TBL1_SLOT6_FW200', 'RECT_TBL2_SLOT6_FW200'),
    'mlv2_trampoline.S': ('HOOK_SET_ROOT_OFF', 'HOOK_REFRESH_OFF', 'HOOK_OPEN_ITEM_OFF'),
    'core.c': ('REF_OP_NEW', 'REF_EV_CTOR', 'REF_EVMGR_PUSH'),
}
# Defined only by targets that call the native menu refresh; then it must come from their own block.
OPTIONAL_PER_BODY = {'mlv2.h': ('MLV2_MENU_REFRESH_OFF',)}
NOT_6400 = set(TARGETS) - {'ilce_6400'}
# (file, a line that only one path compiles, the targets that compile it)
SHARED = (
    ('core.c', '#define V2_MAX_MODS  12u', {'ilce_6400'}),                         # CTX v2 live-upgrade layout
    ('core.c', 'if (c->magic == CTX_MAGIC && c->version == 2u) {', {'ilce_6400'}),
    ('core.c', 'return 0;   /* a6100/a7c have no v1 ModsTabLook hook; always use the sixth tab\'s icon */',
     {'a6100', 'a7c', 'ilce_7rm3a', 'zv_e10'}),
    ('core.c', 'return *(volatile uint32_t *)(REF_LIBOBJ_BASE + 0x0085321eu + 2u + core_libobj_bias) == 0xf000f8dfu;',
     {'a7c_203'}),                                                                     # ModsTabLook on ILCE-7C 2.03
    ('core.c', 'return *(volatile uint32_t *)(REF_LIBOBJ_BASE + 0x85fbdeu + 2u + core_libobj_bias) == 0xf000f8dfu;',
     {'ilce_7rm4a'}),                                                                   # ModsTabLook on 1.13 (E0829)
    ('core.c', 'uint32_t mgr = *(volatile uint32_t *)(REF_EVMGR_DIRECT + b);',
     {'a6100', 'a7c', 'a7c_203', 'ilce_7m3', 'ilce_7rm3a', 'zv_e10', 'ilce_7rm4a'}),
    ('core.c', 'uint32_t slot = *(volatile uint32_t *)(REF_EVMGR_SLOT + b);', {'ilce_6400', 'ilce_6400a'}),
    ('mlv2.h', '#define MLV2_NO_MENU_REFRESH  1', {'a6100'}),
    ('mlv2_guard.c', '#define SET_ROOT_PAD 2u', {'ilce_7m3', 'ilce_7rm3a'}),        # the 4.04 original bytes
    ('mlv2_trampoline.S', 'add.w r3, r3, #0x1ac', {'ilce_7m3', 'ilce_7rm3a'}),      # the 4.04 replays
    ('mlv2_trampoline.S', 'sub sp, #92', {'ilce_7m3', 'ilce_7rm3a'}),
    ('mlv2_trampoline.S', 'push.w {r4, r5, r6, r7, r8, r9, lr}', {'ilce_7m3', 'ilce_7rm3a'}),
    # The row draw's original bytes and replay: the ZV-E10 2.02 frame (0x74/0x18, menu in r5), else the 6400 one.
    ('mlv2_guard.c', '0x2d, 0xe9, 0xf0, 0x4f, 0x9d, 0xb0, 0x06, 0xaf, 0x05, 0x46, 0x07, 0xf1, 0x24, 0x00, 0x4f, 0xf0};',
     {'zv_e10'}),
    ('mlv2_guard.c', '0x2d, 0xe9, 0xf0, 0x4f, 0x9b, 0xb0, 0x06, 0xaf, 0x04, 0x46, 0x07, 0xf1, 0x20, 0x00, 0x4f, 0xf0};',
     {'ilce_6400', 'ilce_6400a', 'a6100', 'a7c', 'a7c_203', 'ilce_7rm4a'}),
    ('mlv2_trampoline.S', 'sub sp, #116', {'zv_e10'}),
    ('mlv2_trampoline.S', 'sub sp, #108', {'ilce_6400', 'ilce_6400a', 'a6100', 'a7c', 'a7c_203', 'ilce_7rm4a'}),
)
# package.py: targets whose guard request carries no v1 hook entries (build_wsl.sh aliases included).
V1_NONE = {'ilce_6400a', 'a6100', 'ilce_6100', 'a7c', 'ilce_7c', 'a7c_203', 'ilce_7c_203', 'ilce_7m3', 'ilce_7rm3a', 'zv_e10', 'ilce_7rm4a'}
CI_TARGETS = {'ilce_6400', 'a6100', 'a7c', 'a7c_203', 'ilce_7m3', 'ilce_7rm3a', 'zv_e10', 'ilce_7rm4a'}


def _logical_lines(text):
    """(source line, code) pairs: backslash continuations joined, comments removed from the code, the
    source line kept as written (its first physical line)."""
    raw = text.split('\n')
    code = re.sub(r'/\*.*?\*/', lambda m: '\n' * m.group(0).count('\n'), text, flags=re.S).split('\n')
    buf, start = '', None
    for no, line in enumerate(code):
        line = re.sub(r'//.*$', '', line) if line.lstrip().startswith('#') else line
        if start is None:
            start = no
        if line.endswith('\\'):
            buf += line[:-1] + ' '
            continue
        yield raw[start].strip(), (buf + line).strip()
        buf, start = '', None


def _eval(cond, defs):
    expr = re.sub(r'defined\s*\(\s*(\w+)\s*\)|defined\s+(\w+)',
                  lambda m: ' 1 ' if (m.group(1) or m.group(2)) in defs else ' 0 ', cond)
    expr = expr.replace('&&', ' and ').replace('||', ' or ')
    expr = re.sub(r'!(?!=)', ' not ', expr)
    expr = re.sub(r'\b[A-Za-z_]\w*\b', lambda m: m.group(0) if m.group(0) in ('and', 'or', 'not') else '0', expr)
    return bool(eval(expr, {'__builtins__': {}}, {}))   # noqa: S307 - operands are only 0/1 and operators


def compiled(text, target, defs=None):
    """What the preprocessor keeps for build_wsl.sh --target TARGET: a list of (source line, code,
    enclosing taken conditions), and {macro: enclosing taken conditions of its active #define}. Local
    '#include "..."' files next to the source are followed for their defines (core.c reads mlv2.h)."""
    defs = ({TARGETS[target]} - {None}) if defs is None else defs
    stack, lines, defines = [], [], {}
    for src, line in _logical_lines(text):
        m = re.match(r'#\s*(ifdef|ifndef|if|elif|else|endif|define|undef|include)\b\s*(.*)', line)
        live = all(f['active'] for f in stack)
        conds = tuple(f['cond'] for f in stack)
        if not m:
            if live:
                lines.append((src, line, conds))
            continue
        d, rest = m.group(1), m.group(2).strip()
        if d in ('ifdef', 'ifndef', 'if'):
            cond = {'ifdef': f'defined({rest})', 'ifndef': f'!defined({rest})', 'if': rest}[d]
            val = live and _eval(cond, defs)
            stack.append({'parent': live, 'taken': val, 'active': val, 'cond': cond})
        elif d == 'elif':
            f = stack[-1]
            val = f['parent'] and not f['taken'] and _eval(rest, defs)
            f.update(active=val, taken=f['taken'] or val, cond=rest)
        elif d == 'else':
            f = stack[-1]
            f.update(active=f['parent'] and not f['taken'], taken=True, cond='else')
        elif d == 'endif':
            stack.pop()
        elif live and d == 'include':
            inc = re.match(r'"([^"]+)"', rest)
            if inc and (MLV2 / inc.group(1)).is_file():
                defines.update(compiled((MLV2 / inc.group(1)).read_text(encoding='utf-8'), target, defs)[1])
        elif live:
            name = re.match(r'\w+', rest).group(0)
            if d == 'define':
                defs.add(name)
                defines[name] = conds
                lines.append((src, line, conds))
            else:
                defs.discard(name)
                defines.pop(name, None)
    return lines, defines


def _names(conds, macro):
    """True when one of the taken conditions selects MACRO positively."""
    return any(re.search(r'(?<!!)defined\s*\(\s*' + macro + r'\s*\)', c) for c in conds)


def _source(name):
    return (MLV2 / name).read_text(encoding='utf-8')


class TestMlv2TargetWiring(unittest.TestCase):
    def test_build_script_targets_are_the_pinned_ones(self):
        build = _source('build_wsl.sh')
        found = dict(re.findall(r'\[\[ "\$TARGET" == "(\w+)" \]\]; then\n(?:\s*#[^\n]*\n)*\s*target_defs=\(-D(\w+)=1', build))
        self.assertEqual(found, {t: m for t, m in TARGETS.items() if m})
        self.assertIn('elif [[ "$TARGET" == "ilce_6400" ]]; then', build)

    def test_each_build_script_target_sets_its_own_shim_link_and_relocation_bases(self):
        build = _source('build_wsl.sh')
        for target in TARGETS:
            m = re.search(r'(?:if|elif) \[\[ "\$TARGET" == "' + target + r'" \]\]; then\n(.*?)\n(?:elif|else)\b', build, re.S)
            self.assertIsNotNone(m, target)
            block = m.group(1)
            for needle in ('SHIM_LD=', '"$D/shim.ld" > "$OUT/shim-reloc.ld"', 'RELOC_SHIM=0x', 'RELOC_VIEW=0x'):
                self.assertIn(needle, block, f'{target}: {needle}')

    def test_every_per_body_address_comes_from_the_targets_own_block(self):
        for name, macros in PER_BODY.items():
            text = _source(name)
            for target in NOT_6400:
                _, defines = compiled(text, target)
                for macro in macros + OPTIONAL_PER_BODY.get(name, ()):
                    if macro not in defines and macro in OPTIONAL_PER_BODY.get(name, ()):
                        continue
                    self.assertIn(macro, defines, f'{name}: {target} does not define {macro}')
                    self.assertTrue(_names(defines[macro], TARGETS[target]),
                                    f'{name}: {target} takes {macro} from {defines[macro]} (its block is missing)')

    def test_ilce_6400_takes_every_else(self):
        for name, macros in PER_BODY.items():
            _, defines = compiled(_source(name), 'ilce_6400')
            for macro in macros:
                self.assertIn(macro, defines, f'{name}: {macro}')
                self.assertFalse(any(_names(defines[macro], m) for m in TARGETS.values() if m), f'{name}: {macro}')

    def test_shared_paths_are_taken_by_the_pinned_targets(self):
        for name, needle, want in SHARED:
            text = _source(name)
            self.assertIn(needle, text, f'{name}: {needle}')
            got = {t for t in TARGETS if any(src == needle for src, _, _ in compiled(text, t)[0])}
            self.assertEqual(got, want, f'{name}: {needle}')

    def test_menu_key_path_uses_an_event_manager_the_target_defines(self):
        text = _source('core.c')
        for target in TARGETS:
            lines, defines = compiled(text, target)
            used = {mac for _, code, _ in lines if not code.startswith('#')
                    for mac in re.findall(r'\b(REF_EVMGR_(?:DIRECT|SLOT))\b', code)}
            self.assertEqual(len(used), 1, target)
            self.assertTrue(used <= set(defines), f'{target} uses {used}')

    def test_package_targets_and_v1_builds(self):
        package = _source('package.py')
        choices = re.search(r'"--target", choices=\(([^)]*)\)', package, re.S)
        self.assertIsNotNone(choices)
        self.assertTrue(set(TARGETS) <= set(re.findall(r'"(\w+)"', choices.group(1))))
        m = re.search(r'if args\.target in \(([^)]*)\):\n\s*V1_BUILDS = \{\n\s*"none"', package)
        self.assertIsNotNone(m)
        v1_none = set(re.findall(r'"(\w+)"', m.group(1)))
        self.assertEqual(v1_none, V1_NONE)
        self.assertEqual(NOT_6400 - v1_none, set())

    @doc_pin
    def test_ci_builds_the_pinned_targets(self):
        ci = (ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8')
        built = set(re.findall(r'MLV2_TARGET=(\w+) bash tools/native_camera/mlv2/build_wsl\.sh', ci))
        if re.search(r'CI_SKIP_SYSROOT=1 bash tools/native_camera/mlv2/build_wsl\.sh', ci):
            built.add('ilce_6400')
        self.assertEqual(built, CI_TARGETS)

    def test_a_dropped_block_is_caught(self):
        # The failure this file exists for: remove the ILCE-7RM3A block of a chain and the target
        # silently takes the ILCE-6400 #else.
        text = _source('mlv2_trampoline.S')
        start = text.index('#elif defined(MLV2_TARGET_ILCE7RM3A)')
        dropped = text[:start] + text[text.index('#else', start):]
        _, defines = compiled(dropped, 'ilce_7rm3a')
        self.assertFalse(_names(defines['HOOK_SET_ROOT_OFF'], 'MLV2_TARGET_ILCE7RM3A'))
        _, defines = compiled(text, 'ilce_7rm3a')
        self.assertTrue(_names(defines['HOOK_SET_ROOT_OFF'], 'MLV2_TARGET_ILCE7RM3A'))


if __name__ == '__main__':
    unittest.main()
