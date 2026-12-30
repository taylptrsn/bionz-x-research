"""Unit tests for Mod Loader v2 RAM + SD MODS.CFG persistence contracts.

Author / contributor: taylptrsn
Target: Sony ILCE-7C FW 2.03 (untested on ILCE-6400 / other bodies).
"""
from __future__ import annotations

import pathlib
import unittest

CORE_C = pathlib.Path(__file__).resolve().parents[1] / "tools" / "native_camera" / "mlv2" / "core.c"


class TestMlv2ModsCfgPersistence(unittest.TestCase):
    def setUp(self) -> None:
        self.src = CORE_C.read_text(encoding="utf-8")

    def test_separate_write_api_preserves_readonly_resolver(self) -> None:
        self.assertIn("static int fsys_resolve_api(FsysApi *out)", self.src)
        self.assertIn("static int fsys_resolve_write_api(FsysWriteApi *out)", self.src)
        # Verify pinned ILCE-7C FW 2.03 FNV-1a hashes for write/remove/rename
        self.assertIn("0x487c5b98u", self.src)  # Fsys_WriteAndFlush
        self.assertIn("0xee864f85u", self.src)  # Fsys_Remove
        self.assertIn("0x7fa70338u", self.src)  # Fsys_Rename

    def test_mods_cfg_apply_supports_legacy_and_submenu_syntax(self) -> None:
        self.assertIn("static int mods_cfg_apply(Ctx *c, Mod *nm)", self.src)
        self.assertIn("int cfg = mods_cfg_apply(c, nm);", self.src)
        self.assertIn("buf[vstart] == ':'", self.src)
        self.assertIn("if (acc < limit) nm->sub_vals[si] = (uint8_t)acc;", self.src)

    def test_mods_cfg_save_guards_sd_drive_a_only_and_atomic_rename(self) -> None:
        self.assertIn("static void mods_cfg_save(Ctx *c)", self.src)
        # Verified physical ILCE-7C FW 2.03 mounts SD on A: (fsys_drv=0x41); allow A..Z.
        self.assertIn("c->fsys_drv >= (uint8_t)'A' && c->fsys_drv <= (uint8_t)'Z'", self.src)
        self.assertIn('const char *rest_t = ":/MODS/MODS.TMP";', self.src)
        self.assertIn('const char *rest_d = ":/MODS/MODS.CFG";', self.src)
        # Fsys_Rename requires a bare destination filename ("MODS.CFG"), not full path.
        self.assertIn('wapi.f_rename(tmp_p, "MODS.CFG")', self.src)
        self.assertIn('ml_open("/tmp_bt/mlv2/mods.cfg", ML_O_WR_CREAT_TRUNC)', self.src)

    def test_dev_folder_non_exclusive_and_transient_err_guards(self) -> None:
        self.assertIn('static int is_excl_folder(const char *f) { return f && f[0] && !eq_ci(f, "Dev") && !eq_ci(f, "Video"); }', self.src)
        self.assertIn('sub_labels[0] = "Dev";', self.src)
        self.assertIn('sub_labels[1] = "Video";', self.src)
        self.assertIn('if (eq_ci(c->folder_names[f], "Dev")) c->view_map[n++]', self.src)
        self.assertIn("if (rc > 3) m->invalid = 1;", self.src)
        self.assertIn("m->present = (!fsys_ok && is_sd_mod) ? 1u : 0u;", self.src)
        self.assertNotIn("nm->invalid |= old->invalid;", self.src)

    def test_ui_thread_mutation_sites_call_mods_cfg_save(self) -> None:
        # Must cover radio off/select/toggle, submenu toggle/item, non-submenu toggle, ui_toggle_mod, and ui_set_sub_val
        self.assertGreaterEqual(self.src.count("mods_cfg_save(c);"), 8)


if __name__ == "__main__":
    unittest.main()
