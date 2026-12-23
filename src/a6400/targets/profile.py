"""BIONZ X (``CXD90045``) target-profile schema.

A :class:`TargetProfile` is a *declaration of verified, per-body invariants*: the
model identity, the firmware/kernel versions it was read from, the kernel symbol
addresses and UIPC queue IDs the execution platform needs, its USB identity and its
hash-pinned module components.

Design rules (enforced in ``__post_init__``, not by convention):

* Every populated field is a **claim** and every claim must reference at least one
  :class:`EvidenceRef`. A claim without a source cannot be constructed.
* An ``unverified`` profile may not carry any claim at all. New bodies start as an
  explicit stub; nothing is guessed to make a table look complete.
* The platform is the BIONZ X ``CXD90045``. One earlier SoC, ``CXD90014`` (ILCE-6000),
  is accepted as well, but its profiles live in a separate registry
  (``CXD90014_REGISTRY``), so code that walks ``DEFAULT_REGISTRY`` only sees
  ``CXD90045`` bodies. ``soc_verified`` records whether the body-level identity is
  evidence-backed.

Nothing in this module touches a camera, a firmware image or the network.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Mapping

SOC_BIONZ_X = "CXD90045"
#: ILCE-6000 SoC (quad Cortex-A5); its profiles are kept out of DEFAULT_REGISTRY.
SOC_CXD90014 = "CXD90014"
SUPPORTED_SOCS = (SOC_BIONZ_X, SOC_CXD90014)

#: A profile that carries only evidence-backed values.
STATUS_VERIFIED = "verified"
#: A profile used as a reference component set (not runnable as a target).
STATUS_REFERENCE = "reference"
#: A declared stub: identity only, no claims, explicitly not verified.
STATUS_UNVERIFIED = "unverified"

TARGET_STATUSES = (STATUS_VERIFIED, STATUS_REFERENCE, STATUS_UNVERIFIED)

TARGET_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")

_UINT32_MAX = 0xFFFFFFFF


@dataclass(frozen=True)
class EvidenceRef:
    """A file in this repository plus the specific detail it supports."""

    path: str
    detail: str

    def __post_init__(self) -> None:
        if not self.path or not self.detail:
            raise ValueError("an evidence reference needs a repo-relative path and a detail")


@dataclass(frozen=True)
class ModuleComponent:
    """A hash-pinned module or library the target is known to contain/reference."""

    size: int
    sha256: str
    role: str

    def __post_init__(self) -> None:
        if self.size <= 0:
            raise ValueError(f"module size must be positive, got {self.size}")
        if not re.fullmatch(r"[0-9a-f]{64}", self.sha256):
            raise ValueError(f"module sha256 must be 64 lowercase hex characters, got {self.sha256!r}")
        if not self.role:
            raise ValueError("module role must say what the component does")


#: PID present in the stock USB descriptor set read from the firmware image.
PID_TIER_STOCK = "stock_descriptor"
#: PID physically observed on the host bus in a given camera mode.
PID_TIER_OBSERVED = "observed"
#: PID introduced by this project's own composite module/overlay, not by Sony.
PID_TIER_PROJECT_AUTHORED = "project_authored"
USB_PID_TIERS = (PID_TIER_STOCK, PID_TIER_OBSERVED, PID_TIER_PROJECT_AUTHORED)


@dataclass(frozen=True)
class UsbPid:
    """One USB product id, with the tier that justifies it.

    The tier keeps a stock descriptor value from being conflated with a host-observed
    mode identity or with this project's authored composite identity.
    """

    value: int
    tier: str

    def __post_init__(self) -> None:
        if not 0 < self.value <= 0xFFFF:
            raise ValueError(f"pid must be a 16-bit integer, got {self.value:#x}")
        if self.tier not in USB_PID_TIERS:
            raise ValueError(f"pid tier must be one of {USB_PID_TIERS}, got {self.tier!r}")


@dataclass(frozen=True)
class UsbIdentity:
    """USB identity of the body in the modes this project has observed or authored."""

    vid: int
    pids: Mapping[str, UsbPid]
    bcd_device: int | None = None

    def __post_init__(self) -> None:
        if not 0 < self.vid <= 0xFFFF:
            raise ValueError(f"vid must be a 16-bit integer, got {self.vid:#x}")
        for name in self.pids:
            if not name:
                raise ValueError("every usb pid needs a mode name")
        if self.bcd_device is not None and not 0 <= self.bcd_device <= 0xFFFF:
            raise ValueError(f"bcd_device must be a 16-bit integer, got {self.bcd_device:#x}")


@dataclass(frozen=True)
class BootLayoutSpec:
    """Evidence-backed boot and memory layout for a CXD90045 body."""

    machine_id: int
    page_offset: int = 0x60000000
    kernel_load: int = 0x00108000
    initrd_load: int = 0x00700000
    boot_params: int = 0x00103000
    ram_banks: tuple[tuple[int, int], ...] = ((0x00000000, 0x40000000), (0x80000000, 0x40000000))
    uart_base: int = 0xF2000000

    def __post_init__(self) -> None:
        if not 0 < self.machine_id < 0x10000:
            raise ValueError(f"machine_id must be a positive 16-bit integer, got {self.machine_id:#x}")
        if not self.ram_banks:
            raise ValueError("boot layout needs at least one RAM bank")


@dataclass(frozen=True)
class RuntimeFidelitySpec:
    """Verified on-device runtime constraints used by camera-faithful QEMU staging.

    Per-body fields that have not yet been physically observed on that specific body
    should remain ``None`` rather than asserting unverified parity.
    """

    tmp_bt_kib: int
    senser_upload_mode: int | None = None
    strict_align8: bool | None = None

    def __post_init__(self) -> None:
        if isinstance(self.tmp_bt_kib, bool) or not isinstance(self.tmp_bt_kib, int) or self.tmp_bt_kib <= 0:
            raise ValueError(f"tmp_bt_kib must be a positive int, got {self.tmp_bt_kib!r}")
        if self.senser_upload_mode is not None:
            if (
                isinstance(self.senser_upload_mode, bool)
                or not isinstance(self.senser_upload_mode, int)
                or not 0 <= self.senser_upload_mode <= 0o777
            ):
                raise ValueError(f"senser_upload_mode out of range: {self.senser_upload_mode!r}")
        if self.strict_align8 is not None and not isinstance(self.strict_align8, bool):
            raise ValueError(f"strict_align8 must be bool or None, got {self.strict_align8!r}")


@dataclass(frozen=True)
class TargetProfile:
    """Verified per-body invariants and the evidence that backs each claim."""

    target_id: str
    model_name: str
    status: str
    soc_verified: bool
    soc: str = SOC_BIONZ_X
    #: Opaque Sony GetModelInfo wire code, not the updater container's model id.
    product_code: str | None = None
    firmware_version: str | None = None
    live_build_version: str | None = None
    kernel_version: str | None = None
    kallsyms: Mapping[str, int | None] = field(default_factory=dict)
    uipc_queues: Mapping[str, int | None] = field(default_factory=dict)
    usb: UsbIdentity | None = None
    modules: Mapping[str, ModuleComponent] = field(default_factory=dict)
    boot_layout: BootLayoutSpec | None = None
    runtime_fidelity: RuntimeFidelitySpec | None = None
    sources: Mapping[str, tuple[EvidenceRef, ...]] = field(default_factory=dict)
    boundaries: tuple[str, ...] = ()
    notes: str = ""

    def __post_init__(self) -> None:
        if not TARGET_ID_PATTERN.match(self.target_id):
            raise ValueError(f"target_id must be lower snake case, got {self.target_id!r}")
        if not self.model_name:
            raise ValueError(f"{self.target_id}: model_name is required")
        if self.status not in TARGET_STATUSES:
            raise ValueError(f"{self.target_id}: status must be one of {TARGET_STATUSES}, got {self.status!r}")
        if self.soc not in SUPPORTED_SOCS:
            raise ValueError(
                f"{self.target_id}: only the {SOC_BIONZ_X} BIONZ X family (and {SOC_CXD90014}) "
                f"is modeled, got {self.soc!r}"
            )
        if self.status == STATUS_VERIFIED and not self.soc_verified:
            raise ValueError(f"{self.target_id}: a verified profile must set soc_verified")
        if self.status == STATUS_UNVERIFIED and self.soc_verified:
            raise ValueError(f"{self.target_id}: an unverified stub must not claim a verified SoC identity")

        for name, value in self.kallsyms.items():
            if value is not None and not 0 < value <= _UINT32_MAX:
                raise ValueError(f"{self.target_id}: kallsyms[{name!r}] must be a 32-bit address, got {value!r}")
        for name, value in self.uipc_queues.items():
            if value is not None and not 0 < value <= _UINT32_MAX:
                raise ValueError(f"{self.target_id}: uipc_queues[{name!r}] must be a 32-bit id, got {value!r}")

        claims = self.claims()
        missing = sorted(set(claims) - set(self.sources))
        if missing:
            raise ValueError(
                f"{self.target_id}: claims without an evidence source: {missing}; "
                "either add the source or leave the field unknown"
            )
        unsourced = sorted(set(self.sources) - set(claims))
        if unsourced:
            raise ValueError(
                f"{self.target_id}: evidence sources for fields that are not populated: {unsourced}"
            )
        for claim, refs in self.sources.items():
            if not refs:
                raise ValueError(f"{self.target_id}: claim {claim!r} has an empty evidence list")

        if self.status == STATUS_UNVERIFIED:
            if claims:
                raise ValueError(
                    f"{self.target_id}: an unverified stub must carry no claims, found {sorted(claims)}"
                )
            if not self.boundaries:
                raise ValueError(f"{self.target_id}: an unverified stub must state its boundaries")
        if self.status == STATUS_VERIFIED and not any(value is not None for value in self.kallsyms.values()):
            raise ValueError(f"{self.target_id}: a verified profile needs at least one resolved kallsyms address")

    def claims(self) -> dict[str, object]:
        """Every populated field mapped to the claim name used in ``sources``."""
        found: dict[str, object] = {}
        if self.product_code is not None:
            found["product_code"] = self.product_code
        if self.firmware_version is not None:
            found["firmware_version"] = self.firmware_version
        if self.live_build_version is not None:
            found["live_build_version"] = self.live_build_version
        if self.kernel_version is not None:
            found["kernel_version"] = self.kernel_version
        for name, value in self.kallsyms.items():
            if value is not None:
                found[f"kallsyms.{name}"] = value
        for name, value in self.uipc_queues.items():
            if value is not None:
                found[f"uipc_queues.{name}"] = value
        if self.usb is not None:
            found["usb"] = self.usb
        for name, component in self.modules.items():
            found[f"modules.{name}"] = component
        if self.boot_layout is not None:
            found["boot_layout"] = self.boot_layout
        if self.runtime_fidelity is not None:
            found["runtime_fidelity"] = self.runtime_fidelity
        return found

    def as_dict(self) -> dict[str, object]:
        """JSON-ready view; unknown (``None``) values are kept explicit."""
        return {
            "target_id": self.target_id,
            "model_name": self.model_name,
            "status": self.status,
            "soc": self.soc,
            "soc_verified": self.soc_verified,
            "product_code": self.product_code,
            "firmware_version": self.firmware_version,
            "live_build_version": self.live_build_version,
            "kernel_version": self.kernel_version,
            "kallsyms": dict(self.kallsyms),
            "uipc_queues": dict(self.uipc_queues),
            "usb": None
            if self.usb is None
            else {
                "vid": self.usb.vid,
                "pids": {
                    name: {"value": pid.value, "tier": pid.tier}
                    for name, pid in self.usb.pids.items()
                },
                "bcd_device": self.usb.bcd_device,
            },
            "modules": {
                name: {"size": component.size, "sha256": component.sha256, "role": component.role}
                for name, component in self.modules.items()
            },
            "boot_layout": None
            if self.boot_layout is None
            else {
                "machine_id": self.boot_layout.machine_id,
                "page_offset": self.boot_layout.page_offset,
                "kernel_load": self.boot_layout.kernel_load,
                "initrd_load": self.boot_layout.initrd_load,
                "boot_params": self.boot_layout.boot_params,
                "ram_banks": [list(bank) for bank in self.boot_layout.ram_banks],
                "uart_base": self.boot_layout.uart_base,
            },
            "runtime_fidelity": None
            if self.runtime_fidelity is None
            else {
                "tmp_bt_kib": self.runtime_fidelity.tmp_bt_kib,
                "senser_upload_mode": None
                if self.runtime_fidelity.senser_upload_mode is None
                else f"{self.runtime_fidelity.senser_upload_mode:04o}",
                "strict_align8": self.runtime_fidelity.strict_align8,
            },
            "sources": {
                claim: [{"path": ref.path, "detail": ref.detail} for ref in refs]
                for claim, refs in self.sources.items()
            },
            "boundaries": list(self.boundaries),
            "notes": self.notes,
        }


class TargetRegistry:
    """Immutable registry of target profiles of one SoC, keyed by ``target_id``.

    A registry holds a single SoC family (``CXD90045`` unless stated), so a runner that
    walks it cannot be handed a body of another SoC.
    """

    def __init__(self, profiles: tuple[TargetProfile, ...], soc: str = SOC_BIONZ_X):
        if not profiles:
            raise ValueError("a target registry needs at least one profile")
        if soc not in SUPPORTED_SOCS:
            raise ValueError(f"unknown SoC {soc!r}; expected one of {SUPPORTED_SOCS}")
        seen: dict[str, TargetProfile] = {}
        for profile in profiles:
            if profile.target_id in seen:
                raise ValueError(f"duplicate target_id {profile.target_id!r}")
            if profile.soc != soc:
                raise ValueError(
                    f"{profile.target_id}: a {soc} registry cannot hold a {profile.soc} body"
                )
            seen[profile.target_id] = profile
        self.soc = soc
        self._profiles = seen

    def get(self, target_id: str) -> TargetProfile:
        try:
            return self._profiles[target_id]
        except KeyError:
            known = ", ".join(self.ids())
            raise KeyError(f"unknown target {target_id!r}; registered targets: {known}") from None

    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._profiles))

    def list(self) -> tuple[TargetProfile, ...]:
        return tuple(self._profiles[target_id] for target_id in self.ids())

    def by_status(self, status: str) -> tuple[TargetProfile, ...]:
        if status not in TARGET_STATUSES:
            raise ValueError(f"unknown status {status!r}; expected one of {TARGET_STATUSES}")
        return tuple(profile for profile in self.list() if profile.status == status)
