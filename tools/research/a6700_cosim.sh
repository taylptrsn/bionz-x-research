#!/bin/bash
# Canonical ILCE-6700 lockstep co-sim launcher (E9605).  Needs a QEMU binary built at or after E9605
# (hardware models default ON); it passes only what is NOT a default: the CP-stub stand-in (from the
# harness base), the run inputs, the co-sim port counts and whatever stand-ins you add.
#
# usage: tools/research/a6700_cosim.sh NAME BUDGET_GUEST_S [a6700_link_harness args...]
#   e.g. tools/research/a6700_cosim.sh r1 3000 --load-pair e9605 --stop-at-epoch 40000
#
# env (all optional except QBIN):
#   QBIN             qemu-system-aarch64 built at/after E9605 (refused otherwise)
#   A6700_PY         python (default: $A6400_VENV/bin/python, else <repo>/venv/bin/python)
#   A6700_RUNS       run directory root (default: $HOME/a6700-runs); the run is $A6700_RUNS/<RUNPFX>-NAME
#   RUNPFX           run name prefix (default: cosim)
#   A6700_PAIR_ROOT  pair rung root (read by tools.research.a6700_cosim_snapshot)
#   CP_BACKUP, NOR_IMAGE, IDT_PRELOAD   run inputs (defaults: the E9598 set, repo-relative)
#   AP_STANDINS      extra AP machine options appended to the harness base list: stand-ins
#                    ("cp-front-key=on") and flag-off controls ("pciedma-strict=off")
#   CP_MORE, AP_MORE extra CP / AP runner arguments; CP flag-off control:
#                    CP_MORE="--qemu-arg=-machine --qemu-arg=cp-vph-sync=off"
#   GATES=1          PC gates: needs A6700_GATE_PLUGIN, CP_GATES and AP_GATES (files)
#   LEGACY_RUNG_QEMU  sha256 of the binary a pre-E9605 rung was saved with (for example the e9594 rung:
#                    f81609a05e3c4c11040ca65a3f0d312a89c9044acc187ddd46f7d501b9a1ad1e): exports the recorded
#                    rebind (A6700_REBIND_QEMU plus the dropped explicit tokens of the E9465/E9594 option set)
#   A6700_REBIND_*   any further recorded rebind variable is passed through unchanged
# E9211 still applies: a claim that execution stops needs one run without gdbstub or single-stepping.
set -u
NAME=${1:?run name}; BUD=${2:?budget in guest seconds}; shift 2
REPO=$(cd "$(dirname "$0")/../.." && pwd)
A6700_PY=${A6700_PY:-${A6400_VENV:+$A6400_VENV/bin/python}}
A6700_PY=${A6700_PY:-$REPO/venv/bin/python}
A6700_RUNS=${A6700_RUNS:-$HOME/a6700-runs}
RD=$A6700_RUNS/${RUNPFX:-cosim}-$NAME
ART=$REPO/artifacts
CP_BACKUP=${CP_BACKUP:-$ART/a6700-boot/analysis/caminit-overlay/Backup-caminit-overlay-6c7b-mapB-g29a-tp-lif-l5-ld-6cB.bin}
NOR_IMAGE=${NOR_IMAGE:-$ART/tests/a6700-nor-image/nor_flash.bin}
IDT_PRELOAD=${IDT_PRELOAD:-$ART/a6700-boot/analysis/idt-cam-preload-9315/idt_cam.bin}
[ -n "${QBIN:-}" ] && [ -x "$QBIN" ] || { echo "QBIN must name an executable qemu-system-aarch64" >&2; exit 2; }
grep -a -q "default-on options inert" "$QBIN" || {
  echo "QBIN predates E9605 (no default-on hardware models): this launcher would run with them off" >&2; exit 2; }
export QBIN
if [ -n "${LEGACY_RUNG_QEMU:-}" ]; then
  # E9605: a rung saved before the flip recorded the option set below explicitly.
  export A6700_REBIND_QEMU=$LEGACY_RUNG_QEMU
  export A6700_REBIND_DROPPED_OPTS=${A6700_REBIND_DROPPED_OPTS-cp-link-bell=on,cp-link-pull=on,cp-link-pull-defer=on,cp-link-bell-latch=on,cp-link-defer-all=on,pciedma-irq-mask=on,pciedma-strict=on,cp-link-serve-pull=on,cp-link-serve-pull-split=on,ldec=on,cp-link-bell-pulse=on,cp-link-bell-ch1-pin=on,cp-link-icdt-dma=on}
  export A6700_REBIND_DROPPED_CP_ARGS=${A6700_REBIND_DROPPED_CP_ARGS---cp-ospi-model --cp-dram-window --cp-link-bell-out --cp-link-peer-pull --qemu-arg=-machine --qemu-arg=cp-link-peer-pull-split=on --qemu-arg=-machine --qemu-arg=cp-gpe=sync --qemu-arg=-machine --qemu-arg=cp-mtg-recv-tick=on --qemu-arg=-machine --qemu-arg=cp-link-dram-write=on}
fi
APG=; CPG=
if [ "${GATES:-0}" = 1 ]; then
  : "${A6700_GATE_PLUGIN:?GATES=1 needs A6700_GATE_PLUGIN}" "${CP_GATES:?GATES=1 needs CP_GATES}" "${AP_GATES:?GATES=1 needs AP_GATES}"
  CPG="--gates $CP_GATES --pc-gate-plugin $A6700_GATE_PLUGIN "
  APG="--gates $AP_GATES --pc-gate-plugin $A6700_GATE_PLUGIN "
fi
# The harness base option list (a6700_link_harness.AP_MACHINE_OPTS) carries cp-stub=on; only add stand-ins.
MO=()
[ -n "${AP_STANDINS:-}" ] && MO=(--machine-opts "$(cd "$REPO" && "$A6700_PY" -c 'import sys; from tools.research import a6700_link_harness as h; print(h.AP_MACHINE_OPTS + "," + sys.argv[1])' "$AP_STANDINS")")
mkdir -p "$A6700_RUNS"
echo "start $(date -Is) qbin $QBIN" > "$RD.pids"
cd "$REPO" || exit 2
setsid "$A6700_PY" -m tools.research.a6700_link_harness "$RD" --side both --peer protocol --timebase lockstep --quantum-us 1000 \
  ${MO[@]+"${MO[@]}"} --qemu-timeout 7200 \
  --cp-extra="--backup $CP_BACKUP --mmio-stop off --cp-camtdl-ports 5 --cp-tdlaif-ports 3 --cp-ospi-flash $NOR_IMAGE --preload 0x9139000=$IDT_PRELOAD --max-wall 7200 ${CPG}${CP_MORE:-}" \
  --ap-extra="--max-wall 7200 --log-level summary ${APG}${AP_MORE:-}" \
  --budget "$BUD" --idle 0 "$@" > "$RD.out" 2>&1 < /dev/null
echo "end $(date -Is) rc $?" >> "$RD.pids"
