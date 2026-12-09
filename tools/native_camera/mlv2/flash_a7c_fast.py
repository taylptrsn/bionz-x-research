"""Backwards-compatible ILCE-7C FW 2.03 wrapper around tools/native_camera/mlv2/flash_ram_fast.py."""
from tools.native_camera.mlv2.flash_ram_fast import (  # noqa: F401
    CHUNK_SZ,
    DEFAULT_MOD,
    PROGRESS_FILE,
    ROOT,
    STAGE_DIR,
    USB_SWITCH_BIN,
    SenserSession,
    enter_senser_child,
    load_progress,
    main,
    parse_launcher_pid,
    prepare_mod_payload,
    push_mod_via_watcher,
    resolve_flash_config,
    save_progress,
    wifi_push_mod,
)

if __name__ == "__main__":
    main(default_target="a7c_203")
