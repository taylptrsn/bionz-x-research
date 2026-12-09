"""E9605 policy pins (owner decision 2026-12-08): hardware models default ON, stand-ins opt-in.

No QEMU, camera, USB or SD.  Parses the C sources of both ILCE-6700 machines:
 - every bool property of ``sony-a6700`` / ``sony-a6700-cp`` must be classified here, so a new
   property forces a decision (hardware model = default on, anything else = default off);
 - the hardware models are set true in ``instance_init``, the stand-ins/probes/debug/alternatives are not;
 - a defaulted option with an absent prerequisite is dropped (inert), an explicit one is not;
 - the recorded rebind of a pre-flip rung (``A6700_REBIND_DROPPED_*``) only waives tokens the rung recorded.
"""

import os
import re
import unittest
from pathlib import Path
from unittest import mock

from tools.research import a6700_cosim_snapshot as cs
from tools.research import a6700_snapshot as snaps

from project_paths import emulator_dir, emulators_location

if emulators_location()[1] == "in-tree":
    # The pre-split emulators/ copy in this repository is frozen; this module checks the current sources.
    raise unittest.SkipTest("needs a checkout of AlphaPrism-dev/emulators (docs/A6700_SESSION_SETUP.md section 0)")

ROOT = Path(__file__).resolve().parents[1]
AP = (emulator_dir("qemu-a6700") / "hw/arm/sony-a6700.c").read_text(encoding="utf-8")
CP = (emulator_dir("qemu-a6700") / "hw/arm/sony-a6700-cp.c").read_text(encoding="utf-8")

# --- classification -----------------------------------------------------------------------------
AP_HW_ON = {
    "gpe-execute", "sfifo-complete", "gpe-draw", "hwtimer-irq", "adc-complete", "sysv-clock",
    "gpio-model", "ldec", "crypt-window-wait", "pl330-dmaend-flush", "pcie-ep", "pciedma",
    "pciedma-irq-mask", "pciedma-strict", "cp-link-bell", "cp-link-pull", "cp-link-pull-defer",
    "cp-link-defer-all", "cp-link-bell-latch", "cp-link-bell-pulse", "cp-link-bell-ch1-pin",
    "cp-link-icdt-dma", "cp-link-serve-pull", "cp-link-serve-pull-split",
    "gpio-key-idle-high",
}
# CP property name -> state field
CP_HW_ON = {
    "cp-timer-irq": "timer_irq", "cp-dma-window": "dma_window", "cp-aif-window": "aif_window",
    "cp-aif-window2": "aif_window2", "cp-vph-window": "vph_window", "cp-f348-window": "f348_window",
    "cp-zpd-window": "zpd_window", "cp-camtdl-window": "camtdl_window",
    "cp-hs-latch": "gap_hs_latch", "cp-prc-ports": "gap_prc_ports", "cp-scu-cmd": "gap_scu_cmd",
    "cp-adc-irq": "gap_adc_irq", "cp-ospi-model": "ospi_model", "cp-jpeg": "cp_jpeg",
    "cp-mtg-recv-tick": "mtg_recv_tick", "cp-vph-sync": "vph_sync", "cp-dram-window": "cp_dram_ext",
    "cp-dmac-model": "dmac_model", "cp-link-bell-out": "cp_link_bell_out",
    "cp-link-peer-pull": "cp_link_peer_pull", "cp-link-peer-pull-split": "cp_link_peer_pull_split",
    "cp-link-dram-write": "cp_link_dram_write", "cp-mtg-status": "mtg_status",
}
# Everything else stays opt-in.  Reason classes: stand-in (host-made reply or input), probe, debug,
# alternative (mutually exclusive or boot mode), input-bound (needs a host file/drive), harness-managed.
AP_OPT_IN = {
    "cp-stub": "stand-in", "cp-peer": "stand-in", "cp-dmm-reply": "stand-in", "cp-opt-reply": "stand-in",
    "cp-capid-reply": "stand-in", "cp-capidtbl-reply": "stand-in", "cp-seq-reply": "stand-in",
    "cp-osd-reply": "stand-in", "cp-front-key": "stand-in", "cp-icdt-reply": "stand-in",
    "cp-adf-016a-reply": "stand-in", "cp-adf-async": "stand-in", "cp-img-set-ack": "stand-in",
    "cp-img-set-dispres0": "stand-in", "cp-adf-status-reply": "stand-in", "cp-adf-st5": "stand-in",
    "cp-adf-st5-freq10": "stand-in", "cp-adf-st6": "stand-in", "cp-adf-st7": "stand-in",
    "cp-adf-svc909c": "stand-in", "cp-adf-svc909a": "stand-in", "cp-adf-svc9284": "stand-in",
    "cp-adf-so10": "stand-in", "cp-adf-so10-vdf": "probe", "cp-adf-svc0165-zero": "probe",
    "cp-seq-probe-ackall": "probe", "cp-seq-probe-zero-sync": "probe", "cp-hdmi-probe-zero": "probe",
    "cp-adf-probe-0329-zero": "probe", "cp-adf-probe-0327-zero": "probe", "cp-adf-svc033f": "stand-in",
    "cp-adf-svc0330": "stand-in", "cp-vdf-timecode": "stand-in", "cp-adf-svc9004": "stand-in",
    "cp-adf-vdf020b": "stand-in", "cp-adf-svc9004-4037": "stand-in", "cp-adf-img401c": "stand-in",
    "cp-adf-img404e": "stand-in", "cp-adf-img4043": "stand-in", "cp-adf-img4070": "stand-in",
    "cp-adf-img4028": "stand-in", "cp-adf-img4022": "stand-in", "cp-adf-img4023": "stand-in",
    "cp-adf-img4084": "stand-in", "cp-adf-svc909a-0127": "stand-in", "cp-adf-img40fb": "stand-in",
    "cp-adf-img409c": "stand-in", "cp-dmatx": "stand-in",
    "gpe-draw-spc": "probe", "ap-send-trace": "debug", "display-scanout": "debug",
    "dwc3-gadget": "alternative", "pcie-rtsta-w1c": "alternative",
    "pcie-link-gen3": "alternative", "sd-slot": "input-bound", "sd-card-detect": "input-bound",
    "cp-link-snap": "harness-managed",
}
# scanout-console was already default on before E9605 (a viewer option of display-scanout, which is off)
AP_UNCHANGED_ON = {"scanout-console"}
CP_OPT_IN = {
    "cp-loader": "alternative", "cp-loader-exec": "alternative", "mmio-stop": "alternative",
    "mmio-trace": "debug", "cp-dma330": "alternative", "adam-stub": "alternative",
    "cp-ospi-flash": "input-bound", "cp-pc-sample": "debug", "cp-link-snap": "harness-managed",
}
# properties registered with the add_bool helper of a macro or through a non-bool type are out of scope
AP_MODEL_DEFAULT_OFF_MUST_STAY = {"cp-stub", "cp-peer", "cp-front-key", "gpe-draw-spc", "ap-send-trace",
                                  "cp-link-snap", "dwc3-gadget", "sd-slot"}


def _registered_bools(src: str) -> set:
    return set(re.findall(r'object_class_property_add_bool\(oc,\s*"([^"]+)"', src))


def _init_body(src: str, name: str) -> str:
    start = src.index(f"static void {name}(Object *obj)")
    return src[start:src.index("\n}\n", start)]


class ClassificationTests(unittest.TestCase):
    def test_every_ap_bool_property_is_classified(self):
        known = AP_HW_ON | set(AP_OPT_IN) | AP_UNCHANGED_ON
        self.assertEqual(sorted(_registered_bools(AP) - known), [], "unclassified AP property")
        self.assertEqual(sorted(known - _registered_bools(AP)), [], "classified but not registered")

    def test_every_cp_bool_property_is_classified(self):
        known = set(CP_HW_ON) | set(CP_OPT_IN)
        cp_props = _registered_bools(CP)
        # CP_GAP_PROP and the timebase/runctl helpers register through macros or other files
        cp_props |= set(re.findall(r'object_class_property_add_bool\(oc, "([^"]+)", cp_get_gap', CP))
        macro_props = {"runctl", "uart-tap"}
        unclassified = {p for p in cp_props - known if not p.startswith(("runctl", "timebase", "uart"))}
        self.assertEqual(sorted(unclassified - macro_props), [], "unclassified CP property")

    def test_hardware_models_default_on_in_ap(self):
        body = _init_body(AP, "sony_a6700_instance_init")
        for prop in sorted(AP_HW_ON):
            field = prop.replace("-", "_")
            with self.subTest(prop):
                self.assertRegex(body, rf"s->{field} = true;")

    def test_stand_ins_probes_and_debug_stay_off_in_ap(self):
        body = _init_body(AP, "sony_a6700_instance_init")
        for prop in sorted(AP_OPT_IN):
            field = prop.replace("-", "_")
            with self.subTest(prop):
                self.assertNotRegex(body, rf"s->{field} = true;")
        for prop in AP_MODEL_DEFAULT_OFF_MUST_STAY:
            self.assertIn(prop, AP_OPT_IN)

    def test_hardware_models_default_on_in_cp(self):
        body = _init_body(CP, "sony_a6700_cp_instance_init")
        for prop, field in sorted(CP_HW_ON.items()):
            with self.subTest(prop):
                self.assertRegex(body, rf"\)->{field} = true;")
        self.assertIn('->cp_gpe = g_strdup("sync");', body)
        self.assertIn("->aif_family = 9;", body)
        self.assertIn("->tdlaif_ports = 3;", body)
        self.assertIn("->camtdl_ports = 5;", body)

    def test_cp_opt_ins_stay_off(self):
        body = _init_body(CP, "sony_a6700_cp_instance_init")
        fields = {"cp-loader": "loader", "cp-loader-exec": "loader_exec", "mmio-trace": "mmio_trace",
                  "cp-ospi-flash": "ospi_flash", "cp-pc-sample": "pc_sample"}
        for prop, field in fields.items():
            with self.subTest(prop):
                self.assertNotRegex(body, rf"\)->{field} = true;")
        self.assertIn("->mmio_stop = true;", body)       # the fail-closed guard is untouched
        self.assertNotRegex(body, r"\)->(dma330|adam_stub|pcie_ep|rdcl0_groups) = (true|[1-9])")


class DependencyTests(unittest.TestCase):
    def test_defaulted_options_with_absent_prerequisites_stay_inert(self):
        self.assertIn("static void a6700_defon_resolve(", AP)
        self.assertIn("static void cp_defon_resolve(", CP)
        # resolve runs before the first existing prerequisite check of each machine
        self.assertLess(AP.index("    a6700_defon_resolve(ms);"),
                        AP.index('error_report("cp-peer requires cp-stub=on'))
        self.assertIn("cp_defon_resolve(SONY_A6700_CP_MACHINE(machine));", CP)
        for bit in ("A6700_DEFON_PCIEDMA", "A6700_DEFON_ICDT_DMA", "A6700_DEFON_SERVE_PULL_SPLIT"):
            self.assertIn(f"defon_explicit |= {bit};", AP)
        for bit in ("CP_DEFON_VPH_SYNC", "CP_DEFON_PEER_PULL", "CP_DEFON_DRAM_WRITE"):
            self.assertIn(f"defon_explicit |= {bit};", CP)

    def test_explicit_on_without_prerequisite_still_errors(self):
        for msg in ("cp-link-bell-latch requires cp-link", "cp-link-icdt-dma requires cp-link and pciedma=on",
                    "pciedma requires pcie-ep=on", "cp-link-serve-pull=on requires cp-link with pcie-ep=on",
                    "pciedma-strict=on requires pciedma-irq-mask=on"):
            self.assertIn(msg, AP)
        for msg in ("cp-vph-sync needs cp-vph-window=on", "cp-link-peer-pull=on needs cp-link",
                    "cp-link-dram-write=on needs cp-link"):
            self.assertIn(msg, CP)

    def test_resolve_only_drops_non_explicit_options(self):
        for macro_src, cond in ((AP, "!(ms->defon_explicit & (bit))"), (CP, "!(s->defon_explicit & (bit))")):
            self.assertIn(cond, macro_src)


class RecordedRebindTests(unittest.TestCase):
    OLD = "a" * 64
    NEW = "b" * 64

    def _rec_cur(self, rec_opts, cur_opts, rec_cp=(), cur_cp=()):
        q = 1000
        rec = cs.pair_identity(qemu_sha256=self.OLD, quantum_ns=q,
                               ap_runner=["--machine-opts", ",".join(rec_opts)], cp_runner=list(rec_cp),
                               ap_identity={"q": self.OLD})
        cur = cs.pair_identity(qemu_sha256=self.NEW, quantum_ns=q,
                               ap_runner=["--machine-opts", ",".join(cur_opts)], cp_runner=list(cur_cp),
                               ap_identity={"q": self.NEW})
        return rec, cur

    def _diff(self, env, rec, cur):
        with mock.patch.dict(os.environ, env, clear=False):
            return cs.identity_diff(rec, cur)

    def test_dropped_defaulted_tokens_are_waived_only_when_recorded(self):
        rec, cur = self._rec_cur(["a=on", "x=on", "y=on"], ["a=on"], ["--k", "--m", "--n"], ["--k"])
        env = {"A6700_REBIND_QEMU": self.OLD, "A6700_REBIND_CP_ARGS": "",
               "A6700_REBIND_DROPPED_OPTS": "x=on,y=on", "A6700_REBIND_DROPPED_CP_ARGS": "--m --n"}
        self.assertEqual(self._diff(env, rec, cur), [])
        # nothing declared, no rebind, a token the rung never recorded, or a changed quantum: refused
        self.assertTrue(self._diff(dict(env, A6700_REBIND_DROPPED_OPTS=""), rec, cur))
        self.assertTrue(self._diff(dict(env, A6700_REBIND_DROPPED_CP_ARGS=""), rec, cur))
        self.assertTrue(self._diff(dict(env, A6700_REBIND_QEMU=""), rec, cur))
        self.assertTrue(self._diff(dict(env, A6700_REBIND_DROPPED_OPTS="z=on"), rec, cur))
        self.assertTrue(self._diff(env, rec, dict(cur, quantum_ns=2000)))

    def test_snapshot_identity_waives_recorded_only_machine_opts(self):
        base = {"machine": "sony-a6700", "icount": "x", "rtc": "r", "backing": {}, "inputs": {},
                "generated": {}}
        rec = dict(base, machine_opts=["a=on", "x=on"], qemu={"sha256": self.OLD})
        cur = dict(base, machine_opts=["a=on"], qemu={"sha256": self.NEW})
        env = {"A6700_REBIND_QEMU": self.OLD, "A6700_REBIND_DROPPED_OPTS": "x=on",
               "A6700_REBIND_AP_OPTS": ""}
        with mock.patch.dict(os.environ, env, clear=False):
            self.assertEqual(snaps.compare_identity(rec, cur), [])
        with mock.patch.dict(os.environ, dict(env, A6700_REBIND_DROPPED_OPTS=""), clear=False):
            self.assertTrue(snaps.compare_identity(rec, cur))


if __name__ == "__main__":
    unittest.main()
