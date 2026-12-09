(() => {
  "use strict";

  const ARG_ORDER = {
    get_initial_state: [],
    set_target_profile: ["target_id"],
    scan_camera: [],
    read_live_tweaks: [],
    import_custom_mod_bytes: ["filename", "base64_data"],
    import_custom_mod_dialog: [],
    remove_custom_mod: ["mod_id"],
    preview_install: ["selection", "known_tweaks", "rescan"],
    start_install: ["selection", "confirmed_permanent", "known_tweaks"],
    cancel_active_job: [],
    list_sd_drives: [],
    preview_sd_sync: ["drive_root", "runtime_selection"],
    start_sd_sync: ["drive_root", "runtime_selection"],
    export_sd_boot_tar: ["drive_root", "runtime_selection"],
    prepare_tools: [],
    usb_driver_status: [],
    restore_windows_drivers: [],
    detect_and_prepare: [],
    check_for_update: [],
    open_release_page: [],
    get_ledger: [],
    start_restore_stock: [],
    start_undo_last: [],
    install_usb_driver: ["pid"],
    set_mlv2_folder: ["folder_path"],
    pick_mlv2_folder: [],
    run_debugger_check_only: [],
    collect_onboarding: [],
    open_folder: ["which"],
    poll_events: ["after_seq"],
    enter_practice_mode: [],
    exit_practice_mode: [],
  };

  const state = {
    catalog: { max_active_runtime_mods: 12, runtime_mods: [], pmca_tweaks: [] },
    toolchain: null,
    camera: null,
    receipts: [],
    runtimeSelection: {},
    tweakSelection: {},
    knownTweaks: {},
    unavailableTweaks: {},
    sdDrives: [],
    selectedDrive: "",
    eventSeq: 0,
    pollTimer: null,
    stepMap: {},
    pendingInstallSelection: null,
    usbDriver: null,
    wizard: { preset: "ram", detectTimer: null, ready: false },
    practice: false,
  };

  const DRIVER_ERROR_PREFIX = "Camera USB driver required";

  function webToken() {
    const meta = document.querySelector('meta[name="mm-token"]');
    return meta ? meta.getAttribute("content") : null;
  }

  function waitForBridge() {
    if (webToken() || (window.pywebview && window.pywebview.api)) {
      return Promise.resolve();
    }
    return new Promise((resolve) => {
      const done = () => resolve();
      window.addEventListener("pywebviewready", done, { once: true });
      setTimeout(done, 400);
    });
  }

  async function apiCall(method, params = {}) {
    if (window.pywebview && window.pywebview.api && typeof window.pywebview.api[method] === "function") {
      const keys = ARG_ORDER[method] || [];
      const args = keys.map((k) => params[k]);
      return await window.pywebview.api[method](...args);
    }
    const token = webToken();
    const resp = await fetch(`/api/${method}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(token ? { "X-ModManager-Token": token } : {}),
      },
      body: JSON.stringify(params),
    });
    const json = await resp.json();
    if (!resp.ok || !json.ok) {
      throw new Error(json.error || `Request failed (${resp.status})`);
    }
    return json.data;
  }

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  const FRIENDLY_ERRORS = [
    [/Administrator approval was declined/i, "Windows asked for permission and it was not given. Click Install again and choose Yes."],
    [/No Sony camera detected/i, "The camera is not connected. Check the cable and that the camera is on, then try again."],
    [/power-cycle reconnect/i, "The camera did not come back after the restart. Turn it on, plug it in, and click Install again. Nothing is half-installed."],
    [/did not finish within|timed out/i, "The camera stopped answering. Unplug it, turn it off and on, plug it back in, and try again."],
    [/Another operation .* is already running|Wait until the current operation/i, "Please wait: the app is still busy with the last step."],
    [/not yet qualified|not supported yet|not qualified/i, "This camera model is not supported yet. Nothing was changed."],
  ];

  function friendly(message) {
    const text = String(message || "Something went wrong.");
    for (const [re, plain] of FRIENDLY_ERRORS) {
      if (re.test(text)) return plain;
    }
    return text;
  }

  function toast(message, kind = "ok") {
    const box = document.getElementById("toast-container");
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = message;
    box.appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  function statusPill(status) {
    const map = {
      verified: ["pill-verified", "Verified"],
      usable: ["pill-usable", "Usable"],
      experimental: ["pill-experimental", "Experimental"],
      custom: ["pill-custom", "Custom"],
    };
    const [cls, label] = map[status] || ["pill-muted", status || "Mod"];
    return `<span class="pill ${cls}">${esc(label)}</span>`;
  }

  function initializeSelections(catalog) {
    const nextRuntime = {};
    for (const mod of catalog.runtime_mods || []) {
      if (mod.id in state.runtimeSelection) {
        nextRuntime[mod.id] = Boolean(state.runtimeSelection[mod.id] && mod.available);
      } else {
        nextRuntime[mod.id] = Boolean(mod.default_enabled && mod.available);
      }
    }
    state.runtimeSelection = nextRuntime;

    for (const tw of catalog.pmca_tweaks || []) {
      if (!(tw.id in state.tweakSelection)) {
        state.tweakSelection[tw.id] = null;
      }
    }
  }

  function renderCameraPill() {
    const cam = state.camera || {};
    const pill = document.getElementById("camera-pill");
    const titleEl = document.getElementById("camera-pill-title");
    const subEl = document.getElementById("camera-pill-sub");

    pill.className = `camera-pill state-${cam.state || "offline"}`;
    if (!cam.connected) {
      titleEl.textContent = state.practice ? "Practice camera" : "No camera";
      subEl.textContent = state.practice ? "Plugging in..." : (cam.detail || "Plug in your camera");
      return;
    }
    if (state.practice) {
      titleEl.textContent = "Practice camera";
      subEl.textContent = "Pretend ILCE-6400 · nothing real";
      return;
    }
    const fw = cam.firmware_version ? ` · FW ${cam.firmware_version}` : "";
    titleEl.textContent = `${cam.model_name || "Sony Camera"}${fw}`;
    if (cam.state === "debugger_ready") {
      const stagedCount = (cam.staged_mods || []).length;
      subEl.textContent = `USB Debugger Ready · MLv2: ${cam.mlv2_hook_state || "unknown"} · ${stagedCount} staged`;
    } else if (cam.state === "msc_verified") {
      subEl.textContent = "Mass Storage Ready · 1-Click will bootstrap debugger";
    } else if (cam.state === "msc_sd_boot") {
      subEl.textContent = "Mass Storage Ready · SD-Boot (MLV2.TAR)";
    } else if (cam.state === "msc_jiritsu_ram") {
      subEl.textContent = "Mass Storage Ready · RAM Launch (Senser/Jiritsu)";
    } else if (cam.state === "msc_blocked") {
      subEl.textContent = `Blocked (${cam.bootstrap_mode})`;
    } else {
      subEl.textContent = "Unsupported model · Use Onboarding Dump";
    }
  }

  function renderTargetSelect() {
    const sel = document.getElementById("target-profile-select");
    if (sel && state.catalog?.target_id) {
      sel.value = state.catalog.target_id;
    }
  }

  // Standalone (frozen) builds ship every tool and never download; point users at a reinstall.
  function isOfflineBuild() {
    return Boolean(state.toolchain?.offline_only);
  }

  function missingToolHint(onlineHint) {
    return isOfflineBuild() ? "Missing or damaged in this install. Reinstall the Mod Manager." : onlineHint;
  }

  function renderMlv2Banner() {
    const banner = document.getElementById("mlv2-banner");
    const mlv2 = state.toolchain?.mlv2;
    if (!mlv2 || mlv2.available) {
      banner.classList.add("hidden");
      return;
    }
    const targetId = state.catalog?.target_id;
    const isCustomTarget = targetId !== "ilce_6400";
    const defaultHint = targetId === "ilce_6400a"
      ? "Build Mod Loader v2 with --target ilce_6400a or select your local ILCE-6400A build folder."
      : targetId === "ilce_6100"
      ? "Build Mod Loader v2 with --target ilce_6100 or select your local ILCE-6100 build folder."
      : targetId === "ilce_7c"
      ? "Build Mod Loader v2 with --target a7c or select your local ILCE-7C (FW 2.00) build folder."
      : targetId === "ilce_7c_203"
      ? "Build Mod Loader v2 with --target a7c_203 or select your local ILCE-7C (FW 2.03) build folder."
      : targetId === "ilce_7m3"
      ? "Build Mod Loader v2 with --target ilce_7m3 or select your local ILCE-7M3 (FW 4.04) build folder."
      : missingToolHint("Download the official mlv2-layout-build-5 release or select a local build folder.");
    banner.innerHTML = `
      <div>
        <strong>Mod Loader v2 build not found:</strong>
        <span>${esc(mlv2.error || defaultHint)}</span>
      </div>
      <div style="display:flex;gap:8px;flex-shrink:0">
        ${isCustomTarget || isOfflineBuild() ? "" : `<button id="btn-banner-download-release" class="btn btn-primary" type="button">Download Official Release</button>`}
        <button id="btn-banner-pick-mlv2" class="btn btn-secondary" type="button">Select MLv2 Folder...</button>
      </div>
    `;
    banner.classList.remove("hidden");
    document.getElementById("btn-banner-download-release")?.addEventListener("click", handlePrepareTools);
    document.getElementById("btn-banner-pick-mlv2")?.addEventListener("click", handlePickMlv2Folder);
  }

  function renderRuntimeMods() {
    const container = document.getElementById("runtime-mods-list");
    const mods = state.catalog.runtime_mods || [];
    const maxMods = state.catalog.max_active_runtime_mods || 12;

    const activeCount = mods.filter((m) => state.runtimeSelection[m.id] && m.available).length;
    document.getElementById("runtime-counter").textContent = `${activeCount} / ${maxMods} active`;

    const orderedMods = [
      ...mods.filter((m) => m.flagship),
      ...mods.filter((m) => !m.flagship),
    ];

    container.innerHTML = orderedMods.map((mod) => {
      const isOn = Boolean(state.runtimeSelection[mod.id] && mod.available);
      const smod = mod.smod || {};
      const hookStr = smod.hook_count !== undefined ? `${smod.hook_count} hook(s)` : "N/A";
      const verStr = smod.version ? `SMOD v${smod.version}` : "Unavailable";
      const shaShort = smod.sha256 ? `${smod.sha256.slice(0, 12)}...` : "N/A";
      const sizeStr = smod.file_size ? `${smod.file_size} B` : "N/A";
      const releasePill = mod.release_version === "v5"
        ? `<span class="pill pill-verified">v5</span>`
        : (mod.update_available ? `<span class="pill pill-flash" title="${esc(mod.update_available)}">Update: v5</span>` : "");
      const flagshipPill = mod.flagship ? `<span class="pill pill-flagship">Flagship</span>` : "";
      const deviceTestedPill = mod.device_tested ? `<span class="pill pill-verified">Device Tested</span>` : "";
      const authorPill = mod.author ? `<span class="pill pill-muted">by ${esc(mod.author)}</span>` : "";
      const removeBtn = mod.builtin
        ? ""
        : `<button class="btn btn-danger-sm" data-remove-mod="${esc(mod.id)}" type="button">Remove</button>`;

      return `
        <article class="mod-card ${isOn ? "is-on" : ""} ${mod.flagship ? "is-flagship" : ""} ${mod.available ? "" : "is-unavailable"}" data-mod-card="${esc(mod.id)}">
          <div class="mod-main">
            <div class="mod-info">
              <div class="mod-title-row">
                <span class="mod-title">${esc(mod.title)}</span>
                ${flagshipPill}
                ${statusPill(mod.status)}
                ${deviceTestedPill}
                ${releasePill}
                ${authorPill}
                <span class="pill pill-muted mono">${esc(mod.filename)}</span>
              </div>
              <div class="mod-summary">${esc(mod.available ? mod.summary : mod.unavailable_reason)}</div>
              ${mod.warning ? `<div class="mod-warning">${esc(mod.warning)}</div>` : ""}
            </div>
            <div class="mod-right">
              ${removeBtn}
              <label class="switch" title="${mod.available ? "Toggle ON/OFF" : esc(mod.unavailable_reason)}">
                <input type="checkbox" data-runtime-toggle="${esc(mod.id)}" ${isOn ? "checked" : ""} ${mod.available ? "" : "disabled"}>
                <span class="switch-track"><span class="switch-thumb"></span></span>
                <span class="switch-label">${isOn ? "ON" : "OFF"}</span>
              </label>
              <button class="mod-expand-btn" data-expand-card="${esc(mod.id)}" type="button" aria-label="Details">&#x25BE;</button>
            </div>
          </div>
          <div class="mod-details">
            <div>${esc(mod.details)}</div>
            <div class="meta-grid">
              <div class="meta-item"><strong>Target</strong><span>${esc(mod.target_note)}</span></div>
              ${mod.author ? `<div class="meta-item"><strong>Author</strong><span>${esc(mod.author)}</span></div>` : ""}
              <div class="meta-item"><strong>Format</strong><span>${esc(verStr)} · ${esc(hookStr)} · ${esc(sizeStr)}</span></div>
              <div class="meta-item"><strong>SHA-256</strong><span class="mono">${esc(shaShort)}</span></div>
              <div class="meta-item"><strong>Persistence</strong><span>RAM-only (cleared on reboot)</span></div>
            </div>
          </div>
        </article>
      `;
    }).join("");
  }

  function isPmcaSupported() {
    const camMode = state.camera?.connected ? state.camera?.bootstrap_mode : null;
    if (camMode && camMode !== "senser_ff01" && camMode !== "senser") return false;
    return state.catalog?.pmca_supported !== false;
  }

  function renderPmcaTweaks() {
    const container = document.getElementById("pmca-tweaks-list");
    const readBtn = document.getElementById("btn-read-tweaks");
    const descEl = document.getElementById("pmca-section-desc");
    const pmcaOk = isPmcaSupported();
    if (readBtn) readBtn.disabled = !pmcaOk;
    if (descEl) {
      descEl.textContent = pmcaOk
        ? "Writes Sony backup settings via PMCA Senser. Only toggled changes are written after confirmation."
        : `PMCA Senser flash tweaks are blocked on ${state.catalog?.target_model || "this target"} (use runtime mods via Mod Loader v2 instead).`;
    }
    const tweaks = state.catalog.pmca_tweaks || [];
    container.innerHTML = tweaks.map((tw) => {
      const isUnavailable = Boolean(state.unavailableTweaks?.[tw.id]);
      const target = isUnavailable ? null : state.tweakSelection[tw.id];
      const known = state.knownTweaks[tw.id];
      const hasKnown = typeof known === "boolean";
      const effectiveOn = pmcaOk && !isUnavailable && (target !== null && target !== undefined ? Boolean(target) : Boolean(known));
      const isDirty = pmcaOk && !isUnavailable && target !== null && target !== undefined && (!hasKnown || target !== known);

      let badgeHtml = `<span class="pill pill-muted">${pmcaOk ? "Unchanged" : "Blocked on Target"}</span>`;
      if (isUnavailable) {
        badgeHtml = `<span class="pill pill-muted">Not on this model</span>`;
      } else if (isDirty) {
        badgeHtml = `<span class="pill pill-flash">Pending: ${target ? "ON" : "OFF"}</span>`;
      } else if (hasKnown && pmcaOk) {
        badgeHtml = `<span class="pill ${known ? "pill-verified" : "pill-muted"}">Camera: ${known ? "ON" : "OFF"}</span>`;
      }

      return `
        <article class="mod-card ${effectiveOn ? "is-on" : ""} ${pmcaOk && !isUnavailable ? "" : "is-unavailable"}">
          <div class="mod-main">
            <div class="mod-info">
              <div class="mod-title-row">
                <span class="mod-title">${esc(tw.title)}</span>
                ${badgeHtml}
              </div>
              <div class="mod-summary">${esc(tw.summary)}</div>
            </div>
            <div class="mod-right">
              ${isDirty ? `<button class="btn btn-ghost" style="padding:4px 8px;font-size:11px" data-tweak-clear="${esc(tw.id)}" type="button">Clear</button>` : ""}
              <label class="switch" title="${isUnavailable ? "Not applicable on this camera model" : (pmcaOk ? "Toggle ON/OFF" : "Blocked on this target")}">
                <input type="checkbox" data-tweak-toggle="${esc(tw.id)}" ${effectiveOn ? "checked" : ""} ${pmcaOk && !isUnavailable ? "" : "disabled"}>
                <span class="switch-track"><span class="switch-thumb"></span></span>
                <span class="switch-label">${effectiveOn ? "ON" : "OFF"}</span>
              </label>
            </div>
          </div>
        </article>
      `;
    }).join("");
  }

  function renderActionBar() {
    const runtimeOn = Object.values(state.runtimeSelection).filter(Boolean).length;
    const tweakChanges = isPmcaSupported()
      ? Object.entries(state.tweakSelection).filter(([id, val]) => {
          if (val === null || val === undefined) return false;
          return !(id in state.knownTweaks) || state.knownTweaks[id] !== val;
        }).length
      : 0;

    const titleEl = document.getElementById("action-summary-title");
    const subEl = document.getElementById("action-summary-sub");
    const parts = [];
    parts.push(`${runtimeOn} runtime mod(s) ON`);
    if (tweakChanges > 0) parts.push(`${tweakChanges} PMCA flash tweak(s) pending`);
    titleEl.textContent = parts.join(" · ");

    if (runtimeOn === 0 && tweakChanges === 0) {
      subEl.textContent = "Toggle mods or tweaks ON/OFF, or click 1-Click Install to remove staged mods.";
    } else if (tweakChanges > 0) {
      subEl.textContent = "PMCA flash tweaks will ask for confirmation before writing.";
    } else {
      subEl.textContent = "RAM-only Mod Loader v2 sync (reboot restores stock).";
    }
  }

  function renderToolsPanel() {
    const tc = state.toolchain;
    if (!tc) return;
    const targetId = state.catalog?.target_id || "ilce_6400";
    const is6400 = targetId === "ilce_6400";
    const onboardBtn = document.getElementById("btn-collect-onboarding");
    if (onboardBtn) {
      onboardBtn.disabled = !is6400;
    }

    const cards = [
      {
        title: "Sony-PMCA-RE",
        ok: tc.pmca?.ready,
        detail: tc.pmca?.ready ? tc.pmca.path : missingToolHint("Not yet cached. Click Download / Prepare Tools."),
      },
      {
        title: "USB / libusb Driver",
        ok: tc.usb?.ready,
        detail: tc.usb?.detail || "Unavailable",
      },
      {
        title: "Camera USB Driver (WinUSB)",
        ok: !state.usbDriver || !state.usbDriver.platform_supported || (state.usbDriver.blocking || []).length === 0,
        detail: !state.usbDriver
          ? "Click 'Camera USB Driver...' to check the service-mode driver (replaces Zadig)."
          : (!state.usbDriver.platform_supported
            ? "Not needed on this OS."
            : ((state.usbDriver.blocking || []).length
              ? `Needs WinUSB: ${(state.usbDriver.blocking || []).map((d) => d.vid_pid).join(", ")}`
              : "No connected Sony device is blocking service mode.")),
      },
      {
        title: "USB Debugger Payloads",
        ok: tc.debugger_payloads?.ready,
        detail: tc.debugger_payloads?.ready
          ? "a6400_usb_debugd.elf & usb_debug_launcher.so verified (SHA-256)."
          : missingToolHint("Missing or unverified. Click Download / Prepare Tools."),
      },
      {
        title: `Mod Loader v2 Build (${state.catalog?.target_model || targetId})`,
        ok: tc.mlv2?.available,
        detail: tc.mlv2?.available
          ? `${tc.mlv2.is_official_release ? `Official ${tc.mlv2.release_tag} (E0633)` : "Local build"} · ${tc.mlv2.path} (${tc.mlv2.reload_capable ? "hot-reload capable" : "standard core"})`
          : tc.mlv2?.error || "Not found.",
      },
      ...(targetId === "ilce_6400" || targetId === "ilce_6400a" ? [{
        title: "Arrivederci v5",
        ok: tc.arrivederci_v5?.ready,
        detail: tc.arrivederci_v5?.ready
          ? `Official ${tc.arrivederci_v5.release_tag} SMOD v2 (SHA-256 ${tc.arrivederci_v5.sha256.slice(0, 12)}...)`
          : missingToolHint("Not cached yet (using local copy). Click Download / Prepare Tools."),
      }] : []),
    ];

    const prepareBtn = document.getElementById("btn-prepare-tools");
    if (prepareBtn) prepareBtn.textContent = isOfflineBuild() ? "Verify Bundled Tools" : "Download / Prepare Tools";

    const needsAttention = cards.some((c) => !c.ok);
    document.getElementById("tools-badge").classList.toggle("hidden", !needsAttention);

    document.getElementById("tools-grid").innerHTML = cards.map((c) => `
      <div class="tool-card">
        <div class="tool-card-top">
          <span>${esc(c.title)}</span>
          <span class="pill ${c.ok ? "pill-verified" : "pill-experimental"}">${c.ok ? "Ready" : "Missing"}</span>
        </div>
        <div class="tool-card-detail">${esc(c.detail)}</div>
      </div>
    `).join("");
  }

  // ---- Camera USB driver (WinUSB via bundled libwdi) ----
  function isDriverError(err, ev) {
    if (ev && ev.error_code === "driver_missing") return true;
    return Boolean(err && String(err.message || "").startsWith(DRIVER_ERROR_PREFIX));
  }

  function renderDriverModal() {
    const st = state.usbDriver;
    const helperEl = document.getElementById("driver-helper");
    const listEl = document.getElementById("driver-devices");
    const preBtn = document.getElementById("btn-driver-preinstall");
    if (!st) {
      helperEl.textContent = "Scanning USB devices...";
      listEl.innerHTML = "";
      return;
    }
    if (!st.platform_supported) {
      helperEl.textContent = "Driver binding is only needed on Windows; macOS and Linux use libusb directly.";
      listEl.innerHTML = "";
      preBtn.disabled = true;
      return;
    }
    const helperOk = Boolean(st.helper && st.helper.verified);
    helperEl.textContent = helperOk
      ? `Driver helper: libwdi wdi-simple.exe verified (SHA-256 ${String(st.helper.sha256 || "").slice(0, 12)}...).`
      : `Driver helper unavailable: ${st.helper?.detail || "not bundled"}. Bind WinUSB with Zadig manually for the devices below.`;
    preBtn.disabled = !helperOk;
    const devices = st.devices || [];
    if (!devices.length) {
      listEl.innerHTML = '<div class="tool-card-detail">No Sony USB device is connected. Connect the camera (USB Connection: Auto) and click Rescan USB.</div>';
      return;
    }
    const roleLabels = { service_mode: "Service mode", mass_storage: "Mass storage", libusb_bound: "WinUSB/libusbK", other: "Other" };
    listEl.innerHTML = devices.map((d) => {
      const roleLabel = roleLabels[d.role] || d.role;
      const pill = d.libusb_ok
        ? '<span class="pill pill-verified">WinUSB ready</span>'
        : (d.needs_driver ? '<span class="pill pill-experimental">Needs WinUSB</span>' : '<span class="pill">Not used</span>');
      const btn = d.needs_driver && d.eligible && helperOk
        ? `<button class="btn btn-primary" type="button" data-install-pid="${esc(d.pid)}">Install WinUSB (admin)</button>`
        : "";
      return `
        <div class="driver-row">
          <div class="driver-row-text">
            <strong>${esc(d.vid_pid)} · ${esc(roleLabel)}</strong>
            <span class="tool-card-detail">${esc(d.description || "")} · driver: ${esc(d.service || "none")}</span>
          </div>
          <div>${pill} ${btn}</div>
        </div>`;
    }).join("");
    listEl.querySelectorAll("[data-install-pid]").forEach((el) => {
      el.addEventListener("click", () => handleInstallDriver(Number(el.getAttribute("data-install-pid"))));
    });
  }

  async function refreshDriverStatus() {
    try {
      state.usbDriver = await apiCall("usb_driver_status");
    } catch (err) {
      state.usbDriver = null;
      toast(err.message, "err");
    }
    renderDriverModal();
    renderToolsPanel();
  }

  async function openDriverModal() {
    openModal("driver-modal");
    state.usbDriver = null;
    renderDriverModal();
    await refreshDriverStatus();
  }

  function driverLog(line) {
    const box = document.getElementById("driver-log");
    box.classList.remove("hidden");
    box.textContent += `${line}\n`;
    box.scrollTop = box.scrollHeight;
  }

  async function handleInstallDriver(pid) {
    const hex = Number(pid).toString(16).toUpperCase().padStart(4, "0");
    document.getElementById("driver-log").textContent = "";
    driverLog(`Installing WinUSB for 054C:${hex}. Approve the Windows administrator prompt...`);
    try {
      await apiCall("install_usb_driver", { pid });
    } catch (err) {
      driverLog(`[ERROR] ${err.message}`);
      return;
    }
    startPolling((err, ev) => {
      if (err) {
        driverLog(`[ERROR] ${err.message}`);
      } else {
        const r = ev.result || {};
        driverLog(`Result: ${r.status} (receipt ${r.receipt_path})`);
        if (ev.usb_driver) state.usbDriver = ev.usb_driver;
        if (ev.receipts) state.receipts = ev.receipts;
        toast(r.status === "bound" || r.status === "preinstalled"
          ? `WinUSB ready for 054C:${hex}. Retry your last action.`
          : `Driver installed for 054C:${hex}; replug the camera if it is not detected.`, "ok");
        renderAll();
      }
      renderDriverModal();
    }, (ev) => driverLog(`[${ev.ts}] ${ev.message}`));
  }

  function handleMaybeDriverError(err, ev) {
    if (!isDriverError(err, ev)) return false;
    toast("Service mode needs the camera USB driver. Opening the driver installer...", "warn");
    openDriverModal();
    return true;
  }

  function renderReceipts() {
    const box = document.getElementById("receipts-list");
    const items = state.receipts || [];
    if (!items.length) {
      box.innerHTML = `<div class="muted-meta">No receipts recorded yet.</div>`;
      return;
    }
    box.innerHTML = items.map((r) => `
      <div class="receipt-row">
        <div>
          <strong class="mono">${esc(r.filename)}</strong>
          <div class="muted-meta">${esc(r.operation)} · ${esc(r.camera_model || "SD / Local")} · ${esc(r.timestamp)}</div>
        </div>
        <span class="pill ${r.status === "success" || r.status === "ok" ? "pill-verified" : "pill-experimental"}">${esc(r.status)}</span>
      </div>
    `).join("");
  }

  function buildSelectionPayload() {
    return {
      runtime_mods: { ...state.runtimeSelection },
      pmca_tweaks: isPmcaSupported() ? { ...state.tweakSelection } : {},
    };
  }

  function joinDriveSubpath(drive, sub) {
    const sep = drive.includes("\\") ? "\\" : "/";
    const clean = drive.endsWith("/") || drive.endsWith("\\") ? drive.slice(0, -1) : drive;
    return `${clean}${sep}${sub}`;
  }

  async function refreshSdDrives() {
    try {
      const res = await apiCall("list_sd_drives");
      state.sdDrives = res.drives || [];
      const select = document.getElementById("sd-drive-select");
      const meta = document.getElementById("sd-drive-meta");

      if (!state.sdDrives.length) {
        select.innerHTML = `<option value="">No removable SD drives detected</option>`;
        state.selectedDrive = "";
        meta.textContent = "Insert a FAT32/exFAT SD card via card reader or MSC.";
        document.getElementById("sd-diff-box").innerHTML = `<div class="muted-meta">No removable drive selected.</div>`;
        document.getElementById("btn-sd-sync").disabled = true;
        const tarBtn = document.getElementById("btn-sd-export-tar");
        if (tarBtn) tarBtn.disabled = true;
        return;
      }

      select.innerHTML = state.sdDrives.map((d) => {
        const tag = d.looks_like_sony_sd ? " · Sony SD" : "";
        return `<option value="${esc(d.root)}">${esc(d.root)} (${esc(d.label)}${tag}, ${d.free_mb} MB free)</option>`;
      }).join("");

      if (!state.sdDrives.some((d) => d.root === state.selectedDrive)) {
        const sonyFirst = state.sdDrives.find((d) => d.looks_like_sony_sd);
        state.selectedDrive = sonyFirst ? sonyFirst.root : state.sdDrives[0].root;
      }
      select.value = state.selectedDrive;
      await refreshSdDiff();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function refreshSdDiff() {
    const drive = state.selectedDrive;
    const diffBox = document.getElementById("sd-diff-box");
    const syncBtn = document.getElementById("btn-sd-sync");
    const tarBtn = document.getElementById("btn-sd-export-tar");
    const meta = document.getElementById("sd-drive-meta");
    if (!drive) {
      syncBtn.disabled = true;
      if (tarBtn) tarBtn.disabled = true;
      return;
    }
    const driveInfo = state.sdDrives.find((d) => d.root === drive);
    meta.textContent = driveInfo
      ? `${driveInfo.fs_type} · Markers: ${driveInfo.sony_markers.join(", ") || "none"}${driveInfo.has_mlv2_tar ? " · MLV2.TAR present" : ""}`
      : "";
    const activeModsCount = (state.catalog?.runtime_mods || []).filter(
      (m) => state.runtimeSelection[m.id] && m.available
    ).length;
    if (tarBtn) {
      tarBtn.disabled = !(activeModsCount > 0 && state.toolchain?.mlv2?.available);
    }
    try {
      const { plan } = await apiCall("preview_sd_sync", {
        drive_root: drive,
        runtime_selection: state.runtimeSelection,
      });
      const rows = [
        ...plan.to_add.map((i) => ({ label: i.filename, tag: "Add", cls: "pill-verified" })),
        ...plan.to_update.map((i) => ({ label: i.filename, tag: "Update", cls: "pill-usable" })),
        ...plan.to_keep.map((i) => ({ label: i.filename, tag: "Up to date", cls: "pill-muted" })),
        ...plan.to_remove.map((i) => ({ label: i.filename, tag: "Remove", cls: "pill-danger" })),
      ];
      const modsPath = joinDriveSubpath(drive, "mods");
      diffBox.innerHTML = rows.length
        ? rows.map((r) => `<div class="diff-row"><span class="mono">${esc(r.label)}</span><span class="pill ${r.cls}">${esc(r.tag)}</span></div>`).join("")
        : `<div class="muted-meta">No runtime mods enabled and nothing to remove on ${esc(modsPath)}.</div>`;
      syncBtn.disabled = !plan.has_changes;
    } catch (err) {
      diffBox.innerHTML = `<div class="muted-meta">${esc(err.message)}</div>`;
      syncBtn.disabled = true;
    }
  }

  function renderAll() {
    renderTargetSelect();
    renderCameraPill();
    renderMlv2Banner();
    renderRuntimeMods();
    renderPmcaTweaks();
    renderActionBar();
    renderToolsPanel();
    renderReceipts();
  }

  // ---- Modals & Live Progress ----
  function openModal(id) {
    document.getElementById(id).classList.remove("hidden");
  }

  function closeModal(id) {
    document.getElementById(id).classList.add("hidden");
  }

  function resetProgressModal(plan) {
    state.stepMap = {};
    const stepNames = [
      ["verify", "Verify local mods and checksums"],
      ...(plan.tweak_changes?.length ? [["tweaks", "Apply permanent PMCA tweaks & verify read-back"]] : []),
      ...(plan.needs_debugger_bootstrap ? [["bootstrap", "Bootstrap native USB debugger (/setting)"]] : []),
      ...(plan.needs_runtime_sync ? [["mlv2_sync", "Install Mod Loader v2 & sync runtime .mod files"]] : []),
      ["receipt", "Save verification receipt"],
    ];
    for (const [id, text] of stepNames) {
      state.stepMap[id] = { status: "pending", text };
    }
    document.getElementById("progress-title").textContent = "Installing... don't unplug the camera";
    document.getElementById("power-cycle-callout").classList.add("hidden");
    document.getElementById("progress-result").classList.add("hidden");
    document.getElementById("progress-log").textContent = "";
    document.getElementById("btn-progress-cancel").classList.remove("hidden");
    document.getElementById("btn-progress-done").classList.add("hidden");
    document.getElementById("btn-progress-close").classList.add("hidden");
    document.getElementById("btn-progress-receipt").classList.add("hidden");
    renderProgressSteps();
    openModal("progress-modal");
  }

  function renderProgressSteps() {
    const box = document.getElementById("progress-steps");
    const glyphs = { pending: "•", running: "↻", waiting_power_cycle: "⚡", done: "✓", error: "✕" };
    box.innerHTML = Object.entries(state.stepMap).map(([_id, s]) => {
      const cls = s.status === "waiting_power_cycle" ? "running" : s.status;
      return `
        <div class="step-row ${esc(cls)}">
          <span class="step-badge">${glyphs[s.status] || "•"}</span>
          <span class="step-text">${esc(s.text)}</span>
        </div>
      `;
    }).join("");
  }

  function appendLog(line) {
    const pre = document.getElementById("progress-log");
    pre.textContent += line + "\n";
    pre.scrollTop = pre.scrollHeight;
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function startPolling(onJobDone, onProgress = null) {
    stopPolling();
    state.pollTimer = setInterval(async () => {
      try {
        const res = await apiCall("poll_events", { after_seq: state.eventSeq });
        state.eventSeq = res.last_seq;
        for (const ev of res.events || []) {
          if (ev.kind === "progress" && onProgress) {
            onProgress(ev);
          } else if (ev.kind === "progress") {
            appendLog(`[${ev.ts}] ${ev.message}`);
            if (ev.step && state.stepMap[ev.step]) {
              state.stepMap[ev.step] = { status: ev.status || "running", text: ev.message };
              renderProgressSteps();
            }
            if (ev.status === "waiting_power_cycle") {
              document.getElementById("power-cycle-callout").classList.remove("hidden");
            } else {
              document.getElementById("power-cycle-callout").classList.add("hidden");
            }
          } else if (ev.kind === "job_done") {
            stopPolling();
            onJobDone(null, ev);
          } else if (ev.kind === "job_error") {
            stopPolling();
            onJobDone(new Error(ev.error || "Operation failed"), ev);
          }
        }
      } catch (err) {
        stopPolling();
        onJobDone(err, null);
      }
    }, 150);
  }

  // ---- Actions ----
  async function handleScanCamera() {
    const btn = document.getElementById("btn-scan-camera");
    btn.disabled = true;
    try {
      const res = await apiCall("scan_camera");
      state.camera = res.camera;
      state.toolchain = res.toolchain;
      renderAll();
      toast(
        res.camera.connected
          ? `Detected ${res.camera.model_name}`
          : (res.camera.detail || "No camera detected"),
        res.camera.connected ? "ok" : "warn"
      );
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  }

  async function handleReadTweaks() {
    const btn = document.getElementById("btn-read-tweaks");
    btn.disabled = true;
    try {
      const res = await apiCall("read_live_tweaks");
      const liveList = res.tweaks || [];
      const returnedIds = new Set(liveList.map((tw) => tw.id));
      state.unavailableTweaks = {};
      for (const tw of liveList) {
        state.knownTweaks[tw.id] = Boolean(tw.enabled);
        state.tweakSelection[tw.id] = Boolean(tw.enabled);
      }
      if (!res.practice && liveList.length > 0) {
        for (const catTw of state.catalog.pmca_tweaks || []) {
          if (!returnedIds.has(catTw.id)) {
            state.unavailableTweaks[catTw.id] = true;
            state.tweakSelection[catTw.id] = null;
            delete state.knownTweaks[catTw.id];
          }
        }
      }
      renderPmcaTweaks();
      renderActionBar();
      toast("Read live PMCA tweak status from camera.", "ok");
    } catch (err) {
      if (!handleMaybeDriverError(err)) toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  }

  async function handleOneClickInstall() {
    const btn = document.getElementById("btn-one-click-install");
    btn.disabled = true;
    try {
      const preview = await apiCall("preview_install", {
        selection: buildSelectionPayload(),
        known_tweaks: state.knownTweaks,
        rescan: true,
      });
      state.camera = preview.camera;
      state.toolchain = preview.toolchain;
      renderAll();

      const plan = preview.plan;
      if (plan.blocking_errors?.length) {
        toast(plan.blocking_errors[0], "err");
        return;
      }
      if (!plan.has_changes) {
        toast("Camera already matches your selected toggles.", "ok");
        return;
      }

      state.pendingInstallSelection = { plan, selection: buildSelectionPayload() };
      if (plan.requires_confirmation) {
        const body = document.getElementById("confirm-body");
        body.innerHTML = plan.confirmation_items.map((item) => {
          const plain = plainConfirmation(item);
          return `
          <div class="confirm-item">
            <div class="confirm-item-title">${esc(plain.title)}</div>
            <div class="confirm-item-msg">${esc(plain.message)}</div>
            ${plain.tech ? `<div class="confirm-item-tech">${esc(plain.tech)}</div>` : ""}
          </div>`;
        }).join("");
        const chk = document.getElementById("confirm-checkbox");
        chk.checked = false;
        document.getElementById("btn-confirm-proceed").disabled = true;
        openModal("confirm-modal");
        return;
      }

      await launchInstallJob(plan, buildSelectionPayload(), false);
    } catch (err) {
      toast(friendly(err.message), "err");
    } finally {
      btn.disabled = false;
    }
  }

  function plainConfirmation(item) {
    if (item.kind === "permanent_flash") {
      const m = /^PMCA Flash Tweak: (.*) -> (ENABLE|DISABLE)$/.exec(item.title || "");
      const name = m ? m[1] : item.title;
      const verb = m && m[2] === "DISABLE" ? "Turn off" : "Turn on";
      return {
        title: `Saved in the camera: ${verb.toLowerCase()} ${name}`,
        message: "This setting stays after the camera turns off. \"Restore camera to stock\" in this app undoes it.",
        tech: `${item.title}. ${item.message}`,
      };
    }
    if (item.kind === "debugger_bootstrap") {
      return {
        title: "First-time camera setup",
        message: "The app puts a small helper on the camera so mods can load, then asks you to restart the camera once. \"Restore camera to stock\" removes it again.",
        tech: `${item.title}. ${item.message}`,
      };
    }
    return { title: item.title, message: item.message, tech: "" };
  }

  async function launchInstallJob(plan, selection, confirmed) {
    document.getElementById("wiz-done")?.classList.add("hidden");
    resetProgressModal(plan);
    await apiCall("start_install", {
      selection,
      confirmed_permanent: confirmed,
      known_tweaks: state.knownTweaks,
    });
    startPolling((err, ev) => {
      document.getElementById("power-cycle-callout").classList.add("hidden");
      document.getElementById("btn-progress-cancel").classList.add("hidden");
      document.getElementById("btn-progress-done").classList.remove("hidden");
      document.getElementById("btn-progress-close").classList.remove("hidden");
      const resBox = document.getElementById("progress-result");
      resBox.classList.remove("hidden", "ok", "err", "warn");

      if (err) {
        for (const key of Object.keys(state.stepMap)) {
          if (state.stepMap[key].status === "running" || state.stepMap[key].status === "waiting_power_cycle") {
            state.stepMap[key].status = "error";
          }
        }
        renderProgressSteps();
        document.getElementById("progress-title").textContent = "Stopped";
        resBox.classList.add("err");
        resBox.textContent = friendly(err.message);
        appendLog(`[ERROR] ${err.message}`);
        if (isDriverError(err, ev)) {
          closeModal("progress-modal");
          handleMaybeDriverError(err, ev);
        }
        return;
      }

      if (ev.camera) state.camera = ev.camera;
      if (ev.receipts) state.receipts = ev.receipts;
      for (const tw of ev.result?.tweaks || []) {
        state.knownTweaks[tw.id] = Boolean(tw.enabled);
        state.tweakSelection[tw.id] = Boolean(tw.enabled);
      }
      renderAll();

      if (ev.result?.status === "onboarding_collected") {
        if (state.stepMap.bootstrap && state.stepMap.bootstrap.status !== "done") {
          state.stepMap.bootstrap.status = "error";
        }
        renderProgressSteps();
        const reason = ev.result.bootstrap?.reason;
        const bundlePath = ev.result.bootstrap?.bundle_path;
        resBox.classList.add("warn");
        resBox.textContent = (reason ? `${reason} ` : "Camera is unverified. ")
          + `Zero files were modified on camera. Onboarding bundle saved: ${bundlePath}`;
        if (reason) appendLog(`[STOPPED] ${reason}`);
        if (bundlePath) appendLog(`[ONBOARDING] Diagnostic bundle: ${bundlePath}`);
      } else {
        for (const key of Object.keys(state.stepMap)) {
          state.stepMap[key].status = "done";
        }
        renderProgressSteps();
        resBox.classList.add("ok");
        resBox.textContent = ev.result?.message || "Done! On the camera, press MENU and open the Mods tab.";
        document.getElementById("progress-title").textContent = "All done!";
        document.getElementById("wiz-done")?.classList.remove("hidden");
        refreshWizardLedger();
        document.getElementById("btn-progress-receipt").classList.toggle("hidden", state.practice);
      }
    });
  }

  async function handlePrepareTools() {
    const btn = document.getElementById("btn-prepare-tools");
    const bannerBtn = document.getElementById("btn-banner-download-release");
    if (btn) btn.disabled = true;
    if (bannerBtn) bannerBtn.disabled = true;
    try {
      await apiCall("prepare_tools");
      startPolling((err, ev) => {
        if (btn) btn.disabled = false;
        if (bannerBtn) bannerBtn.disabled = false;
        if (err) {
          toast(err.message, "err");
          return;
        }
        if (ev.toolchain) state.toolchain = ev.toolchain;
        if (ev.catalog) {
          state.catalog = ev.catalog;
          initializeSelections(state.catalog);
        }
        renderAll();
        if (ev.toolchain?.mlv2?.available) {
          toast("Official MLv2 (mlv2-layout-build-5), Arrivederci v5, PMCA, and debugger binaries ready.", "ok");
        } else {
          toast("PMCA and shared tools ready; select or build Mod Loader v2 for the active target.", "warn");
        }
      });
    } catch (err) {
      if (btn) btn.disabled = false;
      if (bannerBtn) bannerBtn.disabled = false;
      toast(err.message, "err");
    }
  }

  async function handlePickMlv2Folder() {
    try {
      const res = await apiCall("pick_mlv2_folder");
      if (!res.cancelled) {
        state.toolchain = res.toolchain;
        renderAll();
        toast("Mod Loader v2 build directory verified and saved.", "ok");
      }
    } catch (err) {
      const manual = window.prompt(
        "Enter the local Mod Loader v2 build directory path (containing core.bin, mlv2.req, mlv2_guard_arm, build.json):"
      );
      if (manual && manual.trim()) {
        try {
          const res2 = await apiCall("set_mlv2_folder", { folder_path: manual.trim() });
          state.toolchain = res2.toolchain;
          renderAll();
          toast("Mod Loader v2 build directory verified and saved.", "ok");
          return;
        } catch (err2) {
          toast(err2.message, "err");
          return;
        }
      }
      toast(err.message, "err");
    }
  }

  async function handleImportCustomBytes(file) {
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const b64 = String(reader.result).split(",")[1] || "";
        const res = await apiCall("import_custom_mod_bytes", {
          filename: file.name,
          base64_data: b64,
        });
        state.catalog = res.catalog;
        initializeSelections(state.catalog);
        state.runtimeSelection[res.added.id] = true;
        renderAll();
        toast(`Added mod: ${res.added.filename}`, "ok");
      } catch (err) {
        toast(err.message, "err");
      }
    };
    reader.readAsDataURL(file);
  }

  function wireEvents() {
    // Sidebar tabs
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tab = btn.getAttribute("data-tab");
        document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b === btn));
        document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
        if (tab === "sd") refreshSdDrives();
        if (tab === "guided" && !state.wizard.ready) startWizardPolling();
        if (tab !== "guided") stopWizardPolling();
      });
    });

    document.getElementById("target-profile-select")?.addEventListener("change", async (ev) => {
      const nextTarget = ev.target.value;
      try {
        const res = await apiCall("set_target_profile", { target_id: nextTarget });
        state.runtimeSelection = {};
        state.knownTweaks = {};
        state.unavailableTweaks = {};
        state.tweakSelection = {};
        state.catalog = res.catalog;
        state.toolchain = res.toolchain;
        if (res.camera) state.camera = res.camera;
        initializeSelections(state.catalog);
        renderAll();
        if (state.selectedDrive) {
          await refreshSdDiff();
        }
        toast(`Switched target profile to ${res.catalog.target_model} (FW ${res.catalog.firmware_version}).`, "ok");
      } catch (err) {
        renderTargetSelect();
        toast(err.message, "err");
      }
    });

    document.getElementById("btn-scan-camera").addEventListener("click", handleScanCamera);
    document.getElementById("btn-read-tweaks").addEventListener("click", handleReadTweaks);
    document.getElementById("btn-one-click-install").addEventListener("click", handleOneClickInstall);

    document.getElementById("btn-reset-selection").addEventListener("click", () => {
      for (const m of state.catalog.runtime_mods || []) {
        state.runtimeSelection[m.id] = Boolean(m.default_enabled && m.available);
      }
      for (const t of state.catalog.pmca_tweaks || []) {
        state.tweakSelection[t.id] = t.id in state.knownTweaks ? state.knownTweaks[t.id] : null;
      }
      renderAll();
      toast("Toggles reset to defaults.", "ok");
    });

    // Delegated runtime mod events
    document.getElementById("runtime-mods-list").addEventListener("change", (ev) => {
      const modId = ev.target?.getAttribute("data-runtime-toggle");
      if (!modId) return;
      const checked = Boolean(ev.target.checked);
      state.runtimeSelection[modId] = checked;
      if (checked) {
        const mod = state.catalog.runtime_mods.find((m) => m.id === modId);
        if (mod?.exclusive_group) {
          for (const other of state.catalog.runtime_mods) {
            if (other.id !== modId && other.exclusive_group === mod.exclusive_group && state.runtimeSelection[other.id]) {
              state.runtimeSelection[other.id] = false;
              toast(`Turned OFF ${other.title} (mutually exclusive with ${mod.title}).`, "warn");
            }
          }
        }
      }
      renderRuntimeMods();
      renderActionBar();
      if (state.selectedDrive) refreshSdDiff();
    });

    document.getElementById("runtime-mods-list").addEventListener("click", async (ev) => {
      const expandId = ev.target?.closest("[data-expand-card]")?.getAttribute("data-expand-card");
      if (expandId) {
        document.querySelector(`[data-mod-card="${CSS.escape(expandId)}"]`)?.classList.toggle("expanded");
        return;
      }
      const removeId = ev.target?.closest("[data-remove-mod]")?.getAttribute("data-remove-mod");
      if (removeId) {
        try {
          const res = await apiCall("remove_custom_mod", { mod_id: removeId });
          delete state.runtimeSelection[removeId];
          state.catalog = res.catalog;
          initializeSelections(state.catalog);
          renderAll();
          toast("Removed custom mod.", "ok");
        } catch (err) {
          toast(err.message, "err");
        }
      }
    });

    // Delegated PMCA tweak events
    document.getElementById("pmca-tweaks-list").addEventListener("change", (ev) => {
      const tweakId = ev.target?.getAttribute("data-tweak-toggle");
      if (!tweakId) return;
      state.tweakSelection[tweakId] = Boolean(ev.target.checked);
      renderPmcaTweaks();
      renderActionBar();
    });

    document.getElementById("pmca-tweaks-list").addEventListener("click", (ev) => {
      const clearId = ev.target?.getAttribute("data-tweak-clear");
      if (!clearId) return;
      state.tweakSelection[clearId] = clearId in state.knownTweaks ? state.knownTweaks[clearId] : null;
      renderPmcaTweaks();
      renderActionBar();
    });

    // Custom mod dialog & drag/drop (browser <input type="file"> fallback in web mode)
    const fileInput = document.getElementById("custom-mod-file-input");
    fileInput?.addEventListener("change", () => {
      const file = fileInput.files?.[0];
      fileInput.value = "";
      if (file) handleImportCustomBytes(file);
    });

    document.getElementById("btn-add-mod").addEventListener("click", async () => {
      if (webToken() && fileInput) {
        fileInput.click();
        return;
      }
      try {
        const res = await apiCall("import_custom_mod_dialog");
        if (!res.cancelled) {
          state.catalog = res.catalog;
          initializeSelections(state.catalog);
          state.runtimeSelection[res.added.id] = true;
          renderAll();
          toast(`Added mod: ${res.added.filename}`, "ok");
        }
      } catch (err) {
        if (fileInput) {
          fileInput.click();
          return;
        }
        toast(err.message, "err");
      }
    });

    const overlay = document.getElementById("drop-overlay");
    let dragDepth = 0;
    window.addEventListener("dragenter", (e) => {
      e.preventDefault();
      dragDepth += 1;
      overlay.classList.remove("hidden");
    });
    window.addEventListener("dragleave", () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) overlay.classList.add("hidden");
    });
    window.addEventListener("dragover", (e) => e.preventDefault());
    window.addEventListener("drop", (e) => {
      e.preventDefault();
      dragDepth = 0;
      overlay.classList.add("hidden");
      const files = Array.from(e.dataTransfer?.files || []);
      for (const file of files) {
        if (!file.name.toLowerCase().endsWith(".mod")) {
          toast(`Ignored ${file.name}: only .mod binaries are supported.`, "warn");
          continue;
        }
        handleImportCustomBytes(file);
      }
    });

    // SD Card Sync & SD-Boot MLV2.TAR
    document.getElementById("btn-refresh-sd").addEventListener("click", refreshSdDrives);
    document.getElementById("sd-drive-select").addEventListener("change", (ev) => {
      state.selectedDrive = ev.target.value;
      refreshSdDiff();
    });
    document.getElementById("btn-sd-sync").addEventListener("click", async () => {
      if (!state.selectedDrive) return;
      const btn = document.getElementById("btn-sd-sync");
      btn.disabled = true;
      try {
        const res = await apiCall("start_sd_sync", {
          drive_root: state.selectedDrive,
          runtime_selection: state.runtimeSelection,
        });
        state.sdDrives = res.drives || [];
        state.receipts = res.receipts || [];
        renderReceipts();
        await refreshSdDiff();
        toast(`Synced ${res.receipt.copied.length} mod(s) to ${res.receipt.mods_dir}`, "ok");
      } catch (err) {
        toast(err.message, "err");
        btn.disabled = false;
      }
    });
    document.getElementById("btn-sd-export-tar")?.addEventListener("click", async () => {
      if (!state.selectedDrive) return;
      const btn = document.getElementById("btn-sd-export-tar");
      btn.disabled = true;
      try {
        const res = await apiCall("export_sd_boot_tar", {
          drive_root: state.selectedDrive,
          runtime_selection: state.runtimeSelection,
        });
        state.sdDrives = res.drives || [];
        state.receipts = res.receipts || [];
        renderReceipts();
        await refreshSdDiff();
        toast(
          `Wrote MLV2.TAR (SHA-256 ${res.receipt.tar_sha256.slice(0, 12)}...) & mlv2_sd_boot.sh. Ensure /setting/mlv2_sd_boot.sh matches this digest.`,
          "ok"
        );
      } catch (err) {
        toast(err.message, "err");
        await refreshSdDiff();
      }
    });

    // Tools & Setup
    document.getElementById("btn-prepare-tools").addEventListener("click", handlePrepareTools);

    document.getElementById("btn-pick-mlv2").addEventListener("click", handlePickMlv2Folder);
    document.getElementById("btn-usb-driver").addEventListener("click", openDriverModal);
    document.getElementById("btn-driver-refresh").addEventListener("click", refreshDriverStatus);
    document.getElementById("btn-driver-preinstall").addEventListener("click", () => handleInstallDriver(0x0336));
    document.getElementById("btn-open-receipts").addEventListener("click", () => apiCall("open_folder", { which: "receipts" }));
    document.getElementById("btn-progress-receipt").addEventListener("click", () => apiCall("open_folder", { which: "receipts" }));

    document.getElementById("btn-check-debugger").addEventListener("click", async () => {
      const out = document.getElementById("diag-output");
      out.classList.remove("hidden");
      out.textContent = "Running read-only debugger compatibility check...";
      try {
        const res = await apiCall("run_debugger_check_only");
        out.textContent = JSON.stringify(res, null, 2);
      } catch (err) {
        out.textContent = `Error: ${err.message}`;
        handleMaybeDriverError(err);
      }
    });

    document.getElementById("btn-collect-onboarding").addEventListener("click", async () => {
      const out = document.getElementById("diag-output");
      out.classList.remove("hidden");
      out.textContent = "Collecting read-only onboarding bundle via Senser...";
      try {
        const res = await apiCall("collect_onboarding");
        out.textContent = JSON.stringify(res, null, 2);
        toast("Read-only onboarding bundle exported.", "ok");
      } catch (err) {
        out.textContent = `Error: ${err.message}`;
        handleMaybeDriverError(err);
      }
    });

    // Confirmation & Progress modal controls
    document.getElementById("confirm-checkbox").addEventListener("change", (ev) => {
      document.getElementById("btn-confirm-proceed").disabled = !ev.target.checked;
    });
    document.getElementById("btn-confirm-proceed").addEventListener("click", async () => {
      closeModal("confirm-modal");
      if (!state.pendingInstallSelection) return;
      const { plan, selection } = state.pendingInstallSelection;
      state.pendingInstallSelection = null;
      try {
        await launchInstallJob(plan, selection, true);
      } catch (err) {
        closeModal("progress-modal");
        toast(err.message, "err");
      }
    });
    document.getElementById("btn-progress-cancel").addEventListener("click", async () => {
      await apiCall("cancel_active_job");
      toast("Cancellation requested...", "warn");
    });
    document.querySelectorAll("[data-close]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.getAttribute("data-close")));
    });
  }

  // ---- Guided Setup wizard ----
  function flagshipMods(catalog) {
    return (catalog.runtime_mods || []).filter((m) => m.flagship && m.available);
  }

  const PRESETS = {
    ram: {
      title: "Recommended",
      badge: "Gone after restart",
      describe: (c) => `${presetMods(c).map((m) => m.title).join(", ") || "Verified runtime mods"}. Runs in camera memory only; turning the camera off restores stock.`,
      tweaks: {},
    },
    fuji_flagship: {
      title: "Flagship: Fujifilm Film Simulations",
      badge: (c) => (flagshipMods(c).some((m) => m.device_tested) ? "Device tested · by taylptrsn" : "Flagship · by taylptrsn"),
      describe: (c) => `${flagshipMods(c).map((m) => m.title).join(" + ") || "Fujifilm Film Simulations"}. Runs in camera memory only; turning the camera off restores stock.`,
      selectMods: (c) => flagshipMods(c),
      available: (c) => flagshipMods(c).length > 0,
      tweaks: {},
    },
    ram_rec: {
      title: "Recommended + unlimited recording",
      badge: "Permanent, undoable",
      describe: (c) => `Everything in Recommended, plus removing the video recording time limit. Saved in the camera; "Restore camera to stock" undoes it.`,
      tweaks: { recLimit: true },
    },
  };

  function presetMods(catalog) {
    return (catalog.runtime_mods || []).filter((m) => m.status === "verified" && m.default_enabled && m.available);
  }

  function applyPreset(key) {
    const preset = PRESETS[key] || PRESETS.ram;
    const selected = new Set((preset.selectMods ? preset.selectMods(state.catalog) : presetMods(state.catalog)).map((m) => m.id));
    for (const mod of state.catalog.runtime_mods || []) {
      state.runtimeSelection[mod.id] = selected.has(mod.id);
    }
    for (const tw of state.catalog.pmca_tweaks || []) {
      state.tweakSelection[tw.id] = tw.id in preset.tweaks ? preset.tweaks[tw.id] : null;
    }
  }

  function renderWizard() {
    const box = document.getElementById("wiz-presets");
    if (!box) return;
    const entries = Object.entries(PRESETS).filter(([, p]) => !p.available || p.available(state.catalog));
    if (!entries.some(([key]) => key === state.wizard.preset)) {
      state.wizard.preset = "ram";
    }
    box.innerHTML = entries.map(([key, p]) => {
      const badgeText = typeof p.badge === "function" ? p.badge(state.catalog) : p.badge;
      const badgeCls = key === "ram" ? "pill-verified" : (key === "fuji_flagship" ? "pill-flagship" : "pill-experimental");
      return `
      <button class="preset-card ${state.wizard.preset === key ? "selected" : ""}" type="button" data-preset="${key}">
        <div class="preset-card-title">${esc(p.title)} <span class="pill ${badgeCls}">${esc(badgeText)}</span></div>
        <div class="tool-card-detail">${esc(p.describe(state.catalog))}</div>
      </button>`;
    }).join("");
    box.querySelectorAll("[data-preset]").forEach((el) => el.addEventListener("click", () => {
      state.wizard.preset = el.getAttribute("data-preset");
      renderWizard();
    }));
    document.getElementById("btn-wiz-install").disabled = !state.wizard.ready;
    document.getElementById("wiz-arri-warning").classList.toggle("hidden", !state.runtimeSelection.arrivederci);
    document.getElementById("wiz-step-connect").classList.toggle("done", state.wizard.ready);
    for (const id of ["wiz-step-choose", "wiz-step-install"]) {
      document.getElementById(id).classList.toggle("locked", !state.wizard.ready);
    }
    document.getElementById("practice-banner").classList.toggle("hidden", !state.practice);
    document.getElementById("btn-wiz-practice").classList.toggle("hidden", state.practice || state.wizard.ready);
  }

  function setConnectStatus(text, searching) {
    const box = document.getElementById("wiz-connect-status");
    box.innerHTML = `${searching ? '<span class="spinner" aria-hidden="true"></span>' : ""}${esc(text)}`;
    box.classList.toggle("ok", !searching && state.wizard.ready);
  }

  function describeCamera(cam, switched) {
    const st = cam?.state || "offline";
    if (st === "msc_verified" || st === "msc_sd_boot" || st === "msc_jiritsu_ram" || st === "debugger_ready") {
      const who = cam.practice ? "the practice camera" : (cam.model_name || "your Sony camera");
      return { ready: true, text: `\u2714 Found ${who}${cam.firmware_version && !cam.practice ? ` (firmware ${cam.firmware_version})` : ""}. Go to step 2.` };
    }
    if (cam.practice) {
      return { ready: false, searching: true, text: "Plugging in the practice camera..." };
    }
    if (st === "msc_unsupported") {
      return { ready: false, unsupported: true, text: `${cam.model_name || "This camera"} is not supported yet. Nothing was changed. You can send a read-only diagnostics file to help add it.` };
    }
    if (st === "msc_blocked") {
      return { ready: false, text: cam.detail || "This camera/firmware combination is blocked for automatic install." };
    }
    if (switched && switched.length) {
      if (switched.some((s) => s.sent)) {
        return { ready: false, searching: true, text: "Found the camera in a different USB mode and asked it to switch. If nothing happens in a few seconds, set USB Connection to Auto and replug." };
      }
      const errEntry = switched.find((s) => s.error);
      if (errEntry) {
        return { ready: false, searching: true, text: `Found the camera in a different USB mode, but switching failed (${errEntry.error}). Set USB Connection to Mass Storage or Auto and replug.` };
      }
    }
    if (cam?.detail && !/^No Sony camera detected\./i.test(cam.detail) && !/^Click 'Scan Camera'/i.test(cam.detail)) {
      return { ready: false, searching: true, text: `Looking for your camera... (${cam.detail})` };
    }
    return { ready: false, searching: true, text: "Looking for your camera... (this keeps checking by itself)" };
  }

  async function wizardDetect() {
    try {
      const res = await apiCall("detect_and_prepare");
      state.camera = res.camera;
      state.toolchain = res.toolchain;
      if (res.usb_driver) state.usbDriver = res.usb_driver;
      const d = describeCamera(res.camera, res.switched);
      state.wizard.ready = d.ready;
      setConnectStatus(d.text, Boolean(d.searching));
      state.wizard.misses = d.ready ? 0 : (state.wizard.misses || 0) + 1;
      if (state.wizard.misses === 4) document.getElementById("wiz-help").open = true;
      document.getElementById("btn-wiz-diagnostics").classList.toggle("hidden", !d.unsupported);
      renderCameraPill();
      renderDriverRestoreBanner();
      renderWizard();
      if (d.ready) {
        stopWizardPolling();
        refreshWizardLedger();
      }
    } catch (err) {
      setConnectStatus(`Could not check the camera: ${friendly(err.message)}`, false);
    }
  }

  function startWizardPolling() {
    stopWizardPolling();
    wizardDetect();
    state.wizard.detectTimer = setInterval(() => { if (!state.pollTimer) wizardDetect(); }, 4000);
  }

  function stopWizardPolling() {
    if (state.wizard.detectTimer) {
      clearInterval(state.wizard.detectTimer);
      state.wizard.detectTimer = null;
    }
  }

  async function refreshWizardLedger() {
    const box = document.getElementById("wiz-ledger");
    try {
      const led = await apiCall("get_ledger");
      const active = led.active || [];
      box.innerHTML = active.length
        ? `<div>Saved changes this app made on ${esc(led.camera?.model_name || "this camera")}:</div><ul>${active.map((e) => `<li>${esc(e.label)} <span class="tool-card-detail">(${esc(e.at)})</span></li>`).join("")}</ul>`
        : "No saved (permanent) changes from this app on this camera. Memory-only mods disappear when the camera turns off.";
      document.getElementById("btn-wiz-undo-last").disabled = !active.length;
      document.getElementById("btn-wiz-restore-stock").disabled = !active.length;
    } catch (err) {
      box.textContent = "Connect the camera to see what this app changed on it.";
    }
  }

  function wizardLog(line) {
    const box = document.getElementById("wiz-log");
    box.classList.remove("hidden");
    box.textContent += `${line}\n`;
    box.scrollTop = box.scrollHeight;
  }

  async function handleWizardInstall() {
    applyPreset(state.wizard.preset);
    renderAll();
    await handleOneClickInstall();
  }

  async function handleWizardRestore(lastOnly) {
    const question = lastOnly
      ? "Undo the saved changes from the most recent install? The camera enters service mode for a moment."
      : "Restore every saved change this app made on this camera (firmware tweaks and the USB debugger)? The camera enters service mode for a moment.";
    if (!window.confirm(question)) return;
    document.getElementById("wiz-log").textContent = "";
    wizardLog(lastOnly ? "Undoing last install..." : "Restoring camera to stock...");
    try {
      await apiCall(lastOnly ? "start_undo_last" : "start_restore_stock");
    } catch (err) {
      wizardLog(`[ERROR] ${friendly(err.message)}`);
      return;
    }
    startPolling((err, ev) => {
      if (err) {
        wizardLog(`[ERROR] ${friendly(err.message)}`);
        handleMaybeDriverError(err, ev);
        return;
      }
      const r = ev.result || {};
      wizardLog(r.status === "nothing_to_restore" ? "Nothing to restore." : `Done: ${r.status}. Receipt: ${r.receipt_path}`);
      if (ev.receipts) state.receipts = ev.receipts;
      toast(r.status === "restored" ? "Camera restored. Power-cycle it to finish." : "Nothing to restore.", "ok");
      refreshWizardLedger();
      renderReceipts();
    }, (ev) => wizardLog(`[${ev.ts}] ${ev.message}`));
  }

  function renderDriverRestoreBanner() {
    const banner = document.getElementById("driver-restore-banner");
    const pending = state.usbDriver?.needs_restore || [];
    if (!pending.length) {
      banner.classList.add("hidden");
      return;
    }
    banner.classList.remove("hidden");
    banner.innerHTML = `Windows is still using this app's WinUSB driver for ${pending.map((d) => esc(d.vid_pid)).join(", ")}, so the camera does not show up as a drive. <button id="btn-restore-win-driver" class="btn btn-secondary" type="button">Restore Windows driver</button>`;
    document.getElementById("btn-restore-win-driver").addEventListener("click", async () => {
      try {
        await apiCall("restore_windows_drivers");
      } catch (err) {
        toast(err.message, "err");
        return;
      }
      startPolling((err, ev) => {
        if (err) {
          toast(err.message, "err");
          return;
        }
        if (ev.usb_driver) state.usbDriver = ev.usb_driver;
        toast("Windows driver restored.", "ok");
        renderDriverRestoreBanner();
      }, () => {});
    });
  }

  function applyInitialState(initData) {
    state.catalog = initData.catalog;
    state.toolchain = initData.toolchain;
    state.camera = initData.camera;
    state.receipts = initData.receipts || [];
    state.practice = Boolean(initData.practice);
    state.wizard.ready = false;
    state.wizard.misses = 0;
    state.knownTweaks = {};
    state.unavailableTweaks = {};
    document.getElementById("wiz-done").classList.add("hidden");
    initializeSelections(state.catalog);
    renderAll();
    renderWizard();
    refreshWizardLedger();
  }

  async function setPractice(on) {
    try {
      applyInitialState(await apiCall(on ? "enter_practice_mode" : "exit_practice_mode"));
    } catch (err) {
      toast(friendly(err.message), "err");
      return;
    }
    toast(on ? "Practice mode: a pretend camera is being plugged in." : "Back to your real camera.", "ok");
    startWizardPolling();
  }

  function readPref(key) {
    try { return window.localStorage.getItem(key); } catch (_e) { return null; }
  }

  function writePref(key, value) {
    try { window.localStorage.setItem(key, value); } catch (_e) { /* storage unavailable: keep default */ }
  }

  function setAdvanced(on) {
    document.body.classList.toggle("show-advanced", on);
    document.getElementById("chk-advanced").checked = on;
    writePref("bionzx-advanced", on ? "1" : "0");
    const active = document.querySelector(".nav-item.active");
    if (!on && active && active.classList.contains("advanced-only")) {
      document.querySelector('.nav-item[data-tab="guided"]').click();
    }
  }

  function wireWizard() {
    setAdvanced(readPref("bionzx-advanced") === "1");
    document.getElementById("chk-advanced").addEventListener("change", (ev) => setAdvanced(ev.target.checked));
    document.getElementById("btn-wiz-practice").addEventListener("click", () => setPractice(true));
    document.getElementById("btn-leave-practice").addEventListener("click", () => setPractice(false));
    window.addEventListener("beforeunload", (ev) => {
      if (!state.pollTimer) return;
      ev.preventDefault();
      ev.returnValue = "The camera is still being set up. Closing now could leave it half-installed.";
    });
    document.getElementById("btn-wiz-detect").addEventListener("click", startWizardPolling);
    document.getElementById("btn-wiz-install").addEventListener("click", handleWizardInstall);
    document.getElementById("btn-wiz-undo-last").addEventListener("click", () => handleWizardRestore(true));
    document.getElementById("btn-wiz-restore-stock").addEventListener("click", () => handleWizardRestore(false));
    document.getElementById("btn-wiz-diagnostics").addEventListener("click", () => document.getElementById("btn-collect-onboarding").click());
  }

  async function init() {
    await waitForBridge();
    wireEvents();
    wireWizard();
    try {
      const initData = await apiCall("get_initial_state");
      applyInitialState(initData);
      startWizardPolling();
      apiCall("check_for_update").then((upd) => {
        if (!upd || !upd.update_available) return;
        const banner = document.getElementById("driver-restore-banner").cloneNode(false);
        banner.id = "update-banner";
        banner.classList.remove("hidden");
        banner.innerHTML = `A newer Mod Manager (${esc(upd.latest)}) is available; you have ${esc(upd.current)}. <button id="btn-open-release" class="btn btn-secondary" type="button">Open download page</button>`;
        document.getElementById("tab-guided").prepend(banner);
        document.getElementById("btn-open-release").addEventListener("click", () => apiCall("open_release_page"));
      }).catch(() => {});
    } catch (err) {
      toast(`Failed to initialize UI: ${err.message}`, "err");
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
