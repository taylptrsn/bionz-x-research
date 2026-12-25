"""Host-side unit tests for prism_usb_debugd.c and prism_watchd.c (Phase 2)."""
from __future__ import annotations

import os
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = Path(os.environ.get("PRISM_PHASE2_BUILD_DIR", "/tmp/prism-link-phase2-build"))
WATCHD_SRC = ROOT / "tools" / "native_camera" / "prism_watchd.c"
DEBUGD_SRC = ROOT / "tools" / "native_camera" / "prism_usb_debugd.c"


def _elf_info(path: Path) -> dict[str, int]:
    raw = path.read_bytes()
    if raw[:4] != b"\x7fELF":
        raise AssertionError(f"{path} is not an ELF")
    e_type, e_machine = struct.unpack_from("<HH", raw, 16)
    e_phoff = struct.unpack_from("<I", raw, 28)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", raw, 42)
    pt_dynamic = 0
    for i in range(e_phnum):
        p_type = struct.unpack_from("<I", raw, e_phoff + i * e_phentsize)[0]
        if p_type == 2:
            pt_dynamic += 1
    return {
        "size": len(raw),
        "e_type": e_type,
        "e_machine": e_machine,
        "pt_dynamic": pt_dynamic,
    }


class TestPrismWatchdAndDebugd(unittest.TestCase):
    def test_armv7_elf_headers_and_no_sys_reboot(self) -> None:
        watchd_elf = BUILD_DIR / "prism_watchd.elf"
        debugd_elf = BUILD_DIR / "prism_usb_debugd.elf"
        if not (watchd_elf.is_file() and debugd_elf.is_file()):
            self.skipTest(f"Prebuilt ARMv7 ELFs not found in {BUILD_DIR}")

        for elf in (watchd_elf, debugd_elf):
            info = _elf_info(elf)
            self.assertEqual(info["e_machine"], 40, f"{elf} must be EM_ARM (40)")
            self.assertEqual(info["pt_dynamic"], 0, f"{elf} must be static (no PT_DYNAMIC)")
            self.assertLess(info["size"], 12288, f"{elf} must be < 12 KiB")
            self.assertNotIn(b"/tmp/prism_", elf.read_bytes(), f"{elf} must use /tmp_bt lockfiles, not /tmp")

        # Verify zero SYS_reboot (#88 = 0x58) emitted via svc #0 in prism_watchd.elf
        objdump = subprocess.run(
            ["/opt/homebrew/opt/llvm@22/bin/llvm-objdump", "-d", str(watchd_elf)],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        lines = objdump.splitlines()
        for idx, line in enumerate(lines):
            if "svc" in line and "#0" in line:
                window = "\n".join(lines[max(0, idx - 6) : idx])
                self.assertNotIn("r7, #88", window, f"SYS_reboot found near: {line}")
                self.assertNotIn("r7, #0x58", window, f"SYS_reboot hex found near: {line}")

    def test_debugd_host_safe_read_and_threads(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            driver = td_p / "dbg_driver.c"
            exe = td_p / "dbg_driver"
            driver.write_text(
                r"""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "prism_usb_debugd.c"

int main(int argc, char **argv) {
    assert(argc == 2);
    g_dbg_root = argv[1];

    /* safe_read_path allow/deny */
    assert(safe_read_path("/proc/uptime") == 1);
    assert(safe_read_path("/proc/klog") == 1);
    assert(safe_read_path("/proc/tmonitor") == 1);
    assert(safe_read_path("/proc/osal/uipc") == 1);
    assert(safe_read_path("/proc/udm/dmm_info") == 1);
    assert(safe_read_path("/dev/mem") == 0);
    assert(safe_read_path("/dev/kmem") == 0);
    assert(safe_read_path("/dev/stream") == 0);
    assert(safe_read_path("/proc/kmsg") == 0);
    assert(safe_read_path("/proc/wdt") == 0);
    assert(safe_read_path("/proc/osal/minfo") == 0);
    assert(safe_read_path("/proc/osal/ulogio") == 0);
    assert(safe_read_path("/proc/udm/dmm_global_que") == 0);
    assert(safe_read_path("/proc/udm/dmm_local_que") == 0);
    assert(safe_read_path("/proc/../etc/passwd") == 0);

    /* handle_threads modes 0, 1, 2 */
    struct packet q, r;
    mem_zero(&q, sizeof(q));
    mem_zero(&r, sizeof(r));
    q.arg0 = 162;

    q.arg1 = 0;
    handle_threads(&q, &r);
    assert(r.status == 0);
    ((char *)r.data)[r.length] = 0;
    printf("MODE0:\n%s", (char *)r.data);

    mem_zero(&r, sizeof(r));
    q.arg1 = 1;
    handle_threads(&q, &r);
    assert(r.status == 0);
    ((char *)r.data)[r.length] = 0;
    printf("MODE1:\n%s", (char *)r.data);

    mem_zero(&r, sizeof(r));
    q.arg1 = 2;
    handle_threads(&q, &r);
    assert(r.status == 0);
    ((char *)r.data)[r.length] = 0;
    printf("MODE2:\n%s", (char *)r.data);
    return 0;
}
""",
                encoding="utf-8",
            )
            fake_root = td_p / "root"
            t1 = fake_root / "proc/162/task/101"
            t2 = fake_root / "proc/162/task/102"
            t3 = fake_root / "proc/162/task/103"
            t1.mkdir(parents=True)
            t2.mkdir(parents=True)
            t3.mkdir(parents=True)
            (t1 / "comm").write_text("idle_thr\n")
            (t1 / "stat").write_text("101 (idle_thr) S 1 1 1 0 -1 0 0 0 0 0 5 0 0 0\n")
            (t1 / "wchan").write_text("futex_wait_queue_me\n")
            (t2 / "comm").write_text("stuck_thr\n")
            (t2 / "stat").write_text("102 (stuck_thr) D 1 1 1 0 -1 0 0 0 0 0 77 0 0 0\n")
            (t2 / "wchan").write_text("vpool_alloc\n")
            (t3 / "comm").write_text("osal_idle\n")
            (t3 / "stat").write_text("103 (osal_idle) S 1 1 1 0 -1 0 0 0 0 0 9 0 0 0\n")
            (t3 / "wchan").write_text("osal_rcv_msg_tmo\n")

            subprocess.run(
                [
                    "cc", "-std=c11", "-Wall", "-Wextra", "-Wno-unused-function",
                    "-DPRISM_DEBUGD_HOST_TEST",
                    f"-I{DEBUGD_SRC.parent}",
                    str(driver), "-o", str(exe),
                ],
                check=True,
            )
            out = subprocess.run([str(exe), str(fake_root)], check=True, capture_output=True, text=True).stdout
            m0, rest = out.split("MODE1:\n", 1)
            m1, m2 = rest.split("MODE2:\n", 1)
            self.assertIn("101 idle_thr", m0)
            self.assertIn("102 stuck_thr", m0)
            self.assertIn("101 S 5 idle_thr futex_wait_queue_me", m1)
            self.assertIn("102 D 77 stuck_thr vpool_alloc", m1)
            self.assertNotIn("101 ", m2)
            self.assertNotIn("103 ", m2)
            self.assertIn("102 D 77 stuck_thr vpool_alloc", m2)

    def test_watchd_host_state_machine_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            driver = td_p / "wd_driver.c"
            exe = td_p / "wd_driver"
            driver.write_text(
                r"""
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "prism_watchd.c"

static void write_hb(uint32_t pid, uint32_t ui, uint32_t hl, uint32_t flags) {
    struct pl_heartbeat hb = { PL_HB_MAGIC, PL_HB_VER, pid, 157, 200, ui, hl, flags };
    int fd = wd_open("/tmp_bt/prism/hb.bin", O_WRONLY | O_CREAT | O_TRUNC, 0644);
    assert(fd >= 0);
    assert(wd_write(fd, &hb, sizeof(hb)) == (int32_t)sizeof(hb));
    wd_close(fd);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    g_host_root = argv[1];
    zmem(&g_ctx, sizeof(g_ctx));
    g_ctx.thresh_s = 5;
    g_ctx.own_pid = 900;

    /* 1. Normal ticking: no dump */
    write_hb(162, 1, 1, 1);
    wd_step(&g_ctx, 1000, 1000);
    write_hb(162, 2, 2, 1);
    wd_step(&g_ctx, 2000, 2000);
    assert(g_ctx.dump_count == 0);

    /* 2. Suspend/wake jump (+10s boottime jump): grace period, no dump */
    wd_step(&g_ctx, 3000, 13000);
    assert(g_ctx.wake_count == 1);
    assert(g_ctx.dump_count == 0);
    for (int i = 0; i < 11; i++) {
        wd_step(&g_ctx, 4000 + i * 1000, 14000 + i * 1000);
    }
    assert(g_ctx.dump_count == 0);

    /* 3. suspending=1 flag immunity: no dump even past threshold */
    write_hb(162, 2, 2, 1 | 2);
    for (int i = 0; i < 8; i++) {
        wd_step(&g_ctx, 15000 + i * 1000, 25000 + i * 1000);
    }
    assert(g_ctx.dump_count == 0);

    /* 4. Real UI stall (helper ticks, UI stuck): exactly 1 report per episode */
    for (int i = 0; i < 10; i++) {
        write_hb(162, 2, 10 + i, 1);
        wd_step(&g_ctx, 23000 + i * 1000, 33000 + i * 1000);
    }
    assert(g_ctx.dump_count == 1);
    return 0;
}
""",
                encoding="utf-8",
            )
            fake_root = td_p / "root"
            for rel in (
                "tmp_bt/prism",
                "proc/162/task/101",
                "proc/162/task/102",
                "proc/162/task/103",
                "proc/162/task/157",
                "proc/osal",
                "proc/udm",
                "proc/sys/kernel/random",
            ):
                (fake_root / rel).mkdir(parents=True, exist_ok=True)
            (fake_root / "proc/162/comm").write_text("im.elf\n")
            (fake_root / "proc/uptime").write_text("123.45 200.00\n")
            (fake_root / "proc/sys/kernel/random/boot_id").write_text("5586f0db-45f0-4f31-acfb-4ea687d0b31a\n")
            (fake_root / "proc/meminfo").write_text("MemFree: 5652 kB\nInactive(file): 40248 kB\n")
            (fake_root / "proc/162/task/101/comm").write_text("idle_thr\n")
            (fake_root / "proc/162/task/101/stat").write_text("101 (idle_thr) S 1\n")
            (fake_root / "proc/162/task/101/wchan").write_text("futex_wait_queue_me\n")
            (fake_root / "proc/162/task/102/comm").write_text("vpool_thr\n")
            (fake_root / "proc/162/task/102/stat").write_text("102 (vpool_thr) D 1\n")
            (fake_root / "proc/162/task/102/wchan").write_text("vpool_alloc\n")
            (fake_root / "proc/162/task/103/comm").write_text("uipc_idle\n")
            (fake_root / "proc/162/task/103/stat").write_text("103 (uipc_idle) S 1\n")
            (fake_root / "proc/162/task/103/wchan").write_text("__k_4u_wait_cb\n")
            (fake_root / "proc/162/task/157/comm").write_text("Appframework\n")
            (fake_root / "proc/162/task/157/stat").write_text("157 (Appframework) S 1\n")
            (fake_root / "proc/162/task/157/wchan").write_text("osal_rcv_msg_tmo\n")
            (fake_root / "proc/osal/uipc").write_text(
                "HEADER\nGMSGQ\n13A 1078 0\n13B 0 0\n01C 0 F=1 vblock\n"
            )
            (fake_root / "proc/udm/dmm_info").write_text("dmm_info_line\n")
            (fake_root / "proc/udm/dmm_rule").write_text("dmm_rule_line\n")
            (fake_root / "proc/udm/dmm_units").write_text("unit0\n")
            (fake_root / "proc/udm/dmm_log").write_text("S_MSG(0000cd62) dmm_log_line\n")
            (fake_root / "proc/tmonitor").write_text("tmon_line\n")
            (fake_root / "proc/klog").write_text("[ 1.000] klog_sysrq_blocked_trace\n")
            (fake_root / "proc/mounts").write_text(
                "/dev/nflasha10 /tmp vfat rw 0 0\n"
                "/dev/mmca1 /mnt/sd vfat rw 0 0\n"
            )
            (fake_root / "mnt/sd").mkdir(parents=True, exist_ok=True)
            # Opt-in sysrq + SD mirror flags
            (fake_root / "tmp_bt/prism/watchd.sysrq").write_text("1\n")
            (fake_root / "tmp_bt/prism/watchd.sd").write_text("1\n")
            (fake_root / "proc/sysrq-trigger").write_text("")

            subprocess.run(
                [
                    "cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                    "-DPRISM_WATCHD_HOST_TEST",
                    f"-I{WATCHD_SRC.parent}",
                    str(driver), "-o", str(exe),
                ],
                check=True,
            )
            subprocess.run([str(exe), str(fake_root)], check=True)
            rep = (fake_root / "tmp_bt/prism/freeze_report.txt").read_text(encoding="utf-8")
            self.assertLessEqual(len(rep.encode("utf-8")), 32768)
            self.assertIn("PRISM_FREEZE_REPORT v1", rep)
            self.assertIn("reason=ui_stall", rep)
            self.assertIn("sysrq_w=1", rep)
            self.assertIn("102 D vpool_thr vpool_alloc", rep)
            self.assertIn("157 S Appframework osal_rcv_msg_tmo [UI]", rep)
            self.assertNotIn("101 S idle_thr", rep)
            self.assertNotIn("103 S uipc_idle", rep)
            self.assertIn("13A 1078 0", rep)
            self.assertIn("01C 0 F=1 vblock", rep)
            self.assertIn("dmm_rule_line", rep)
            self.assertIn("=== DMM LOG ===", rep)
            self.assertIn("dmm_log_line", rep)
            self.assertIn("tmon_line", rep)
            self.assertIn("=== SYSRQ / KLOG TAIL ===", rep)
            self.assertIn("klog_sysrq_blocked_trace", rep)
            self.assertEqual((fake_root / "proc/sysrq-trigger").read_text(), "w")
            sd_rep = fake_root / "mnt/sd/prism_diag/freeze_123.txt"
            self.assertTrue(sd_rep.is_file(), "SD mirror report missing")
            self.assertEqual(sd_rep.read_text(encoding="utf-8"), rep)

            # Negative control: watchd.sd MUST strictly refuse /dev/nflash* mounts (E0222)
            (fake_root / "proc/mounts").write_text("/dev/nflasha10 /mnt/sd vfat rw 0 0\n")
            sd_rep.unlink()
            (fake_root / "tmp_bt/prism/freeze_report.txt").unlink()
            subprocess.run([str(exe), str(fake_root)], check=True)
            self.assertTrue((fake_root / "tmp_bt/prism/freeze_report.txt").is_file())
            self.assertFalse(sd_rep.exists(), "SD mirror MUST NOT write to nflash mount")


if __name__ == "__main__":
    unittest.main(verbosity=2)
