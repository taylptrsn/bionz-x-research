/* Mod Loader v2 core: position-independent, loaded by the shim into mmap memory.
 *
 * - Builds the 7th "Mods" tab (same fake-node technique as v1).
 * - Rescans the mod folders every time the menu root is set; enabled mods keep their state.
 * - Loads SMOD v1 (fixed address) and SMOD v2 (relocatable, core-allocated memory) mods.
 * - Lifecycle: v2 on()/off() offsets; v1 flag bit 1 (Thumb entry at code_addr).
 * - Survives core upgrades: the context is versioned and adopted by the next core.
 * - Takes over a running v1 loader: imports its enabled mods, leaves its state and code intact.
 * - Reload request (MLV2_RELOAD_REQ): replaces an enabled mod with its new file in one UI-thread
 *   step (load + verify new code, OFF + verify old, ON new). Details at process_reload().
 *
 * - Layout: firmware addresses are ILCE-6400 reference addresses. core_init stores the shim's
 *   viewUnified2.so difference and the relocated shim slot in two words of this image; SMOD v2
 *   mods with a relocation table are moved by library (see SMOD_V2_FLAG_RELOC in mlv2.h).
 *
 * Rules for position independence: no writable globals outside .text.zdata (this image is
 * mapped RWX and written only by core_init), no static pointer tables; function and string
 * addresses are only taken at run time (PC-relative). build_wsl.sh rejects absolute relocations.
 */
#include "mlv2.h"
#include "mlv2_sys.h"
#include "../mods_tab_look_layout.h"

#define CTX_MAGIC    0x58544332u  /* "2CTX" */
#define CTX_VERSION  8u
#define MAX_MODS     32u
#define MAX_PAGES    6u
#define MAX_FOLDERS  4u
#define KIND_V1      1u
#define KIND_V2      2u

typedef struct Node {
    void   **vtable;
    void   **children;
    int32_t  child_count;
    void    *props;
    void    *parent;
    uint32_t layer_depth;
    int32_t  selected_idx;
    uint32_t s1c, s20, s24;
} Node;

typedef struct {
    uint32_t target;
    uint8_t  size, fixup, pad[2];
    uint8_t  orig[SMOD_MAX_PATCH];
    uint8_t  patch[SMOD_MAX_PATCH];   /* v1: final bytes; v2: template (fixup applied at ON) */
} Hook;

typedef struct {
    char     name[32];
    char     path[112];
    char     folder[24];
    uint32_t fnv;
    uint8_t  kind, enabled, invalid, flags;
    uint8_t  hook_count, present, stale, off_called;
    uint32_t code_size;
    uint32_t extra_size;   /* v1: state_size; v2: bss_size */
    uint32_t addr;         /* v1: fixed code_addr; v2: mmap base (0 until first ON) */
    uint32_t map_size;     /* v2: size of the mapping at addr */
    uint32_t state_addr;   /* v1 only */
    uint32_t on_off, off_off;
    uint32_t data_off;     /* file offset of the code bytes */
    Hook     hooks[SMOD_MAX_HOOKS];
    uint8_t  sub_count, sub_bss_off, sub_flags, sub_radio_count;
    uint8_t  sub_vals[SMOD_SUBMENU_MAX_ITEMS];
    uint32_t sub_cfg_off;
    SmodSubmenuItem sub_items[SMOD_SUBMENU_MAX_ITEMS];
    uint8_t  has_target, tgt_idx, excl_group, flags_hi;
    uint32_t tgt_off, tgt_bss_off;
} Mod;

typedef struct {
    uint32_t magic, version;
    uint32_t mod_count, page_count;
    uint32_t vtable_ready;
    int32_t  sub_mod;      /* -1 = top-level Mods tab; >= 0 = active nested submenu mod index */
    Node    *orig_root;
    Node    *orig_tab5;
    uint32_t last_menu;
    void    *vtable[72];
    void    *root_children[8];
    Node     tab_node;
    Node     pages[MAX_PAGES];
    Node     items[MAX_MODS];
    Node     opts[2];
    void    *page_ptrs[MAX_PAGES];
    void    *item_ptrs[MAX_MODS];
    void    *opt_ptrs[2];
    Mod      mods[MAX_MODS];
    Mod      scan[MAX_MODS];   /* scratch for rescans */
    Mod      keep[MAX_MODS];   /* merge output (kept off the UI thread stack) */
    Mod      tmp;
    uint32_t scan_count;
    uint8_t  scan_buf[512];
    uint32_t folder_count, view_count;
    char     folder_names[MAX_FOLDERS][24];
    int16_t  view_map[MAX_MODS];
    uint8_t  in_folder;
    void **original_children;
    int32_t original_child_count;
    uint8_t  oril_checked, oril_ok, fsys_synced, fsys_drv;
    uint32_t oril_b8, oril_bc;
    uint32_t oril_aux48;   /* ORIL header word at +0x48 (TGT1 aux disambiguator, E9106) */
} Ctx;

#define CTX_BYTES ((sizeof(Ctx) + 0xfffu) & ~0xfffu)

/* ---- CTX_VERSION 7 layout (frozen for target-universal v7 -> v8 handover) ---- */
#define V7_MAX_MODS  16u
#define V7_MAX_PAGES 3u
typedef struct {
    uint32_t magic, version;
    uint32_t mod_count, page_count;
    uint32_t vtable_ready;
    int32_t  sub_mod;
    Node    *orig_root;
    Node    *orig_tab5;
    uint32_t last_menu;
    void    *vtable[72];
    void    *root_children[8];
    Node     tab_node;
    Node     pages[V7_MAX_PAGES];
    Node     items[V7_MAX_MODS];
    Node     opts[2];
    void    *page_ptrs[V7_MAX_PAGES];
    void    *item_ptrs[V7_MAX_MODS];
    void    *opt_ptrs[2];
    Mod      mods[V7_MAX_MODS];
    Mod      scan[V7_MAX_MODS];
    Mod      keep[V7_MAX_MODS];
    Mod      tmp;
    uint32_t scan_count;
    uint8_t  scan_buf[512];
    uint32_t folder_count, view_count;
    char     folder_names[MAX_FOLDERS][24];
    int16_t  view_map[V7_MAX_MODS];
    uint8_t  in_folder;
    void **original_children;
    int32_t original_child_count;
    uint8_t  oril_checked, oril_ok, fsys_synced, fsys_drv;
    uint32_t oril_b8, oril_bc;
    uint32_t oril_aux48;
} V7Ctx;

#if !defined(MLV2_TARGET_ILCE6400A) && !defined(MLV2_TARGET_A6100) && !defined(MLV2_TARGET_A7C) && \
    !defined(MLV2_TARGET_A7C_203) && !defined(MLV2_TARGET_ILCE7M3) && !defined(MLV2_TARGET_ILCE7RM3A) && \
    !defined(MLV2_TARGET_ZVE10) && !defined(MLV2_TARGET_ILCE7RM4A)
/* ---- CTX_VERSION 2 layout (mlv2-layout-build-4 on ILCE-6400, for live upgrade) ---- */
#define V2_MAX_MODS  12u
#define V2_MAX_PAGES 2u
typedef struct {
    char     name[32];
    char     path[64];
    uint32_t fnv;
    uint8_t  kind, enabled, invalid, flags;
    uint8_t  hook_count, present, stale, off_called;
    uint32_t code_size;
    uint32_t extra_size;
    uint32_t addr;
    uint32_t map_size;
    uint32_t state_addr;
    uint32_t on_off, off_off;
    uint32_t data_off;
    Hook     hooks[SMOD_MAX_HOOKS];
} V2Mod;
_Static_assert(sizeof(V2Mod) == 460u, "V2Mod layout");

typedef struct {
    uint32_t magic, version;
    uint32_t mod_count, page_count;
    uint32_t vtable_ready;
    Node    *orig_root;
    Node    *orig_tab5;
    uint32_t last_menu;
    void    *vtable[72];
    void    *root_children[8];
    Node     tab_node;
    Node     pages[V2_MAX_PAGES];
    Node     items[V2_MAX_MODS];
    Node     opts[2];
    void    *page_ptrs[V2_MAX_PAGES];
    void    *item_ptrs[V2_MAX_MODS];
    void    *opt_ptrs[2];
    V2Mod    mods[V2_MAX_MODS];
    V2Mod    scan[V2_MAX_MODS];
    V2Mod    keep[V2_MAX_MODS];
    V2Mod    tmp;
    uint32_t scan_count;
    void   **original_children;
    int32_t  original_child_count;
} V2Ctx;
_Static_assert(sizeof(V2Ctx) == 0x46d0u, "V2Ctx layout");
/* ---- CTX_VERSION 4 layout (mlv2-layout-build-5 on ILCE-6400, for live upgrade) ---- */
typedef struct {
    char     name[32];
    char     path[80];
    char     folder[24];
    uint32_t fnv;
    uint8_t  kind, enabled, invalid, flags;
    uint8_t  hook_count, present, stale, off_called;
    uint32_t code_size;
    uint32_t extra_size;
    uint32_t addr;
    uint32_t map_size;
    uint32_t state_addr;
    uint32_t on_off, off_off;
    uint32_t data_off;
    Hook     hooks[SMOD_MAX_HOOKS];
    uint8_t  sub_count, sub_bss_off, sub_pad[2];
    uint8_t  sub_vals[SMOD_SUBMENU_MAX_ITEMS];
    uint32_t sub_cfg_off;
    SmodSubmenuItem sub_items[SMOD_SUBMENU_MAX_ITEMS];
} V4Mod;

typedef struct {
    uint32_t magic, version;
    uint32_t mod_count, page_count;
    uint32_t vtable_ready;
    int32_t  sub_mod;
    Node    *orig_root;
    Node    *orig_tab5;
    uint32_t last_menu;
    void    *vtable[72];
    void    *root_children[8];
    Node     tab_node;
    Node     pages[MAX_PAGES];
    Node     items[MAX_MODS];
    Node     opts[2];
    void    *page_ptrs[MAX_PAGES];
    void    *item_ptrs[MAX_MODS];
    void    *opt_ptrs[2];
    V4Mod    mods[MAX_MODS];
    V4Mod    scan[MAX_MODS];
    V4Mod    keep[MAX_MODS];
    V4Mod    tmp;
    uint32_t scan_count;
    uint8_t  scan_buf[512];
    uint32_t folder_count, view_count;
    char     folder_names[MAX_FOLDERS][24];
    int16_t  view_map[MAX_MODS];
    uint8_t  in_folder;
    void   **original_children;
    int32_t  original_child_count;
} V4Ctx;
#endif

/* ---- v1 state layout (read-only, for takeover). Mirrors tools/native_camera/mod_loader.c. ---- */
typedef struct {
    char     name[32];
    char     path[64];
    uint8_t  enabled, hook_count, invalid, pad;
    uint32_t code_addr, code_size, state_addr, state_size, fnv1a_32;
    SmodV1Hook hooks[SMOD_MAX_HOOKS];
} V1Mod;
typedef struct {
    uint32_t magic, mod_count, page_count;
    uint8_t  scanned, vtable_copied, pad[2];
    void    *orig_root, *orig_tab5, **orig_children;
    uint32_t last_menu;
    void    *vtable[72];
    void    *root_children[8];
    Node     fake_root, mods_tab_node, page_nodes[2], item_nodes[12];
    void    *page_ptrs[2], *item_ptrs[12];
    V1Mod    mods[12];
} V1State;
_Static_assert(sizeof(V1Mod) == 440, "v1 ModEntry layout");

/* Written once by core_init (before any hook can reach this core), read PC-relative. */
__attribute__((section(".text.zdata"), used)) static volatile uint32_t core_view_bias = 0;
__attribute__((section(".text.zdata"), used)) static volatile uint32_t core_slot = 0;
__attribute__((section(".text.zdata"), used)) static volatile uint32_t core_libobj_bias = 0;
__attribute__((section(".text.zdata"), used)) static volatile uint32_t core_libobj_ok = 0;
#define VIEW(a) ((uint32_t)(a) + core_view_bias)
#ifdef MLV2_TARGET_ILCE6400A
#define REF_LIBOBJ_BASE 0x05fc2000u
#else
#define REF_LIBOBJ_BASE 0x05d18000u
#endif

static Ctx *ctx_get(void) {
    if (!core_slot) return 0;
    ShimState *s = *(ShimState *volatile *)core_slot;
    if (!s || s->magic != MLV2_SHIM_MAGIC) return 0;
    Ctx *c = (Ctx *)s->ctx;
    return (c && c->magic == CTX_MAGIC) ? c : 0;
}

static MlUiApi *ui_api_get(void) {
    if (!core_slot) return 0;
    ShimState *s = *(ShimState *volatile *)core_slot;
    if (!s || s->magic != MLV2_SHIM_MAGIC || s->ui_api_magic != MLV2_UI_API_MAGIC) return 0;
    MlUiApi *api = (MlUiApi *)s->ui_api;
    return (api && api->magic == MLV2_UI_API_MAGIC) ? api : 0;
}

static void ui_api_sync(const Ctx *c) {
    MlUiApi *api = ui_api_get();
    if (!api || !c) return;
    api->mod_count = c->mod_count;
    api->folder_count = c->folder_count;
    for (uint32_t i = 0; i < MAX_FOLDERS; i++)
        ml_memcpy(api->folder_names[i], c->folder_names[i], 24u);
}

/* ---------------- fake menu node vtable entries ---------------- */
static int node_ret0(void) { return 0; }
static int node_ret1(void) { return 1; }
static int node_child_count(Node *n, int32_t *out) { *out = n->child_count; return 1; }
static int node_child(Node *n, int32_t idx1, void **out) {
    if (idx1 >= 1 && idx1 <= n->child_count) { *out = n->children[idx1 - 1]; return 1; }
    *out = 0;
    return 0;
}
static int node_cur_child(Node *n, void **out) {
    if (n->child_count > 0) { *out = n->children[0]; return 1; }
    *out = 0;
    return 0;
}
static int node_cur_idx(Node *n, int32_t *out) { (void)n; *out = 1; return 1; }

static int node_int_prop(Node *n, int32_t prop, int32_t *out) {
    if (prop == 11) { *out = 0; return 1; }
    Ctx *c = ctx_get();
    if (!c) return 0;
    if (prop == 12 && (uint32_t)n >= (uint32_t)&c->items[0] && (uint32_t)n < (uint32_t)&c->items[MAX_MODS]) {
        *out = 0;   /* option item type 0: OK maps to Action1 (E0523) */
        return 1;
    }
    if (n == &c->tab_node && c->orig_tab5) {
        typedef int (*fn_t)(void *, int32_t, int32_t *);
        return ((fn_t)c->orig_tab5->vtable[23])(c->orig_tab5, prop, out);
    }
    return 0;
}

/* The Mods tab artwork resources 0x020cc012/19/1a are served only by the ModsTabLook hook in the
 * alcor index lookup (libObj.so + 0x79d4b6, E0522), which the v1 loader installs. Without that hook
 * (a fresh v2 install, QEMU) those resources are empty and the tab has no icon, so the tab then
 * uses the sixth tab's icon instead. The hook is looked up at the live libObj.so base; on the
 * ILCE-6400 2.00 public updater build 8.2.5.7 the lookup sits 0x70 later (MTL_HOOK_ADDR_FW200). */
static int mtl_present(void) {
#if defined(MLV2_TARGET_A6100) || defined(MLV2_TARGET_A7C) || \
    defined(MLV2_TARGET_ILCE7RM3A) || defined(MLV2_TARGET_ZVE10)
    return 0;   /* a6100/a7c have no v1 ModsTabLook hook; always use the sixth tab's icon */
#elif defined(MLV2_TARGET_A7C_203)   /* ModsTabLook */
    /* ILCE-7C 2.03: alcor index lookup at libObj.so + 0x0085321e (REF_LIBOBJ_BASE 0x05d18000 -> 0x0656b21e).
     * The SMOD v2 hook writes ldr.w pc, [pc] (0xf000f8df) at +2. */
    if (!core_libobj_ok) return 0;
    return *(volatile uint32_t *)(REF_LIBOBJ_BASE + 0x0085321eu + 2u + core_libobj_bias) == 0xf000f8dfu;
#elif defined(MLV2_TARGET_ILCE7RM4A)   /* ModsTabLook */
    /* ILCE-7RM4A 1.13: the 8.2.5.7 lookup at libObj.so + 0x85fbde (ModsTabLook --target ilce_7rm4a, E0829).
     * The SMOD v2 hook writes ldr.w pc, [pc] there. */
    if (!core_libobj_ok) return 0;
    return *(volatile uint32_t *)(REF_LIBOBJ_BASE + 0x85fbdeu + 2u + core_libobj_bias) == 0xf000f8dfu;
#else
    if (!core_libobj_ok) return 0;
    if (*(volatile uint32_t *)(MTL_HOOK_ADDR + 2u + core_libobj_bias) == 0xf000f8dfu) return 1;
#ifdef MTL_HOOK_ADDR_FW200
    if (*(volatile uint32_t *)(MTL_HOOK_ADDR_FW200 + 2u + core_libobj_bias) == 0xf000f8dfu) return 1;
#endif
    return 0;
#endif
}

static int node_resid_prop(Node *n, int32_t prop, uint32_t *out) {
    Ctx *c = ctx_get();
    if (c && n == &c->tab_node && (prop == 29 || prop == 30 || prop == 31) && mtl_present()) {
        /* E0522 built-in tab artwork: 29 inactive, 30 current, 31 tab-bar focus. */
        *out = prop == 29 ? 0x020cc012u : 0x020cc000u + (uint32_t)prop - 5u;
        return 1;
    }
    if (c && n == &c->tab_node && (prop == 2 || prop == 29 || prop == 30 || prop == 31) && c->orig_tab5) {
        typedef int (*fn_t)(void *, int32_t, uint32_t *);
        return ((fn_t)c->orig_tab5->vtable[32])(c->orig_tab5, prop, out);
    }
    *out = 0;
    return 0;
}

static int node_is_disabled(Node *n, uint8_t *out) { (void)n; if (out) *out = 0; return 0; }

/* Point the core-owned vtable entries at this core's functions (also after an upgrade). */
static void vtable_bind(Ctx *c) {
    if (!c->vtable_ready) {
        for (uint32_t i = 0; i < 72u; i++) c->vtable[i] = (void *)node_ret0;
        c->vtable[4] = (void *)node_child_count;
        c->vtable[9] = (void *)node_child;
        c->vtable[10] = (void *)node_cur_child;
        c->vtable[12] = (void *)node_cur_idx;
    } else {
        for (uint32_t i = 65u; i < 72u; i++) c->vtable[i] = (void *)node_ret0;
        c->vtable[35] = (void *)node_ret1;
    }
    c->vtable[23] = (void *)node_int_prop;
    c->vtable[32] = (void *)node_resid_prop;
    c->vtable[40] = (void *)node_is_disabled;
}

/* ---------------- scanning ---------------- */
struct dirent64 { uint64_t ino; int64_t off; uint16_t reclen; uint8_t type; char name[1]; };

static int ends_with_mod(const char *s) {
    int n = 0;
    while (s[n]) n++;
    return n > 4 && s[n - 4] == '.' &&
           (s[n - 3] == 'm' || s[n - 3] == 'M') &&
           (s[n - 2] == 'o' || s[n - 2] == 'O') &&
           (s[n - 1] == 'd' || s[n - 1] == 'D');
}

static int eq_ci(const char *a, const char *b) {
    while (*a && *b) {
        char ca = *a++, cb = *b++;
        if (ca >= 'A' && ca <= 'Z') ca = (char)(ca + ('a' - 'A'));
        if (cb >= 'A' && cb <= 'Z') cb = (char)(cb + ('a' - 'A'));
        if (ca != cb) return 0;
    }
    return *a == *b;
}

static void join(char *out, uint32_t cap, const char *dir, const char *file) {
    uint32_t i = 0;
    while (*dir && i + 2 < cap) out[i++] = *dir++;
    out[i++] = '/';
    while (*file && i + 1 < cap) out[i++] = *file++;
    out[i] = 0;
}

static const char *base_name(const char *p) {
    const char *b = p;
    for (; *p; p++) if (*p == '/') b = p + 1;
    return b;
}

static int eq_ci(const char *a, const char *b);
static int already_listed(Ctx *c, const char *path) {
    for (uint32_t i = 0; i < c->scan_count; i++)
        if (eq_ci(base_name(c->scan[i].path), base_name(path))) return 1;
    return 0;
}

/* Return 1 if [addr, addr + len) is covered by at least one VMA in /proc/self/maps. */
static int maps_vma_present(uint32_t addr, uint32_t len) {
    if (!addr || !len) return 0;
    uint32_t end = addr + len;
    if (end < addr) return 0;
    int fd = ml_open("/proc/self/maps", ML_O_RDONLY);
    if (fd < 0) return 0;
    char buf[512], line[200];
    uint32_t llen = 0;
    int got, found = 0;
    while (!found && (got = ml_read(fd, buf, sizeof(buf))) > 0) {
        for (int k = 0; k < got; k++) {
            char ch = buf[k];
            if (ch != '\n') { if (llen + 1u < sizeof(line)) line[llen++] = ch; continue; }
            line[llen] = 0;
            uint32_t lo = 0, hi = 0, i = 0;
            while (line[i] && line[i] != '-') {
                char ch2 = line[i++];
                lo = lo * 16u + (uint32_t)(ch2 <= '9' ? ch2 - '0' : (ch2 | 0x20) - 'a' + 10);
            }
            if (line[i] == '-') i++;
            while (line[i] && line[i] != ' ') {
                char ch2 = line[i++];
                hi = hi * 16u + (uint32_t)(ch2 <= '9' ? ch2 - '0' : (ch2 | 0x20) - 'a' + 10);
            }
            if (lo <= addr && end <= hi) { found = 1; break; }
            llen = 0;
        }
    }
    ml_close(fd);
    return found;
}


/* ---------------- SMOD v2 relocation (SMOD_V2_FLAG_RELOC) ---------------- */
/* Runtime base of each named library: start of its first mapping at file offset 0. */
static int maps_bases(const SmodRelocLib *libs, uint32_t n, uint32_t *base) {
    for (uint32_t i = 0; i < n; i++) base[i] = 0;
    int fd = ml_open("/proc/self/maps", ML_O_RDONLY);
    if (fd < 0) return 0;
    char buf[512], line[200];
    uint32_t len = 0;
    int got;
    while ((got = ml_read(fd, buf, sizeof(buf))) > 0) {
        for (int k = 0; k < got; k++) {
            char ch = buf[k];
            if (ch != '\n') { if (len + 1u < sizeof(line)) line[len++] = ch; continue; }
            line[len] = 0;
            /* "lo-hi perms offset dev inode path" */
            uint32_t lo = 0, off = 0, i = 0;
            while (line[i] && line[i] != '-') { char c = line[i++]; lo = lo * 16u + (uint32_t)(c <= '9' ? c - '0' : (c | 0x20) - 'a' + 10); }
            while (line[i] && line[i] != ' ') i++;
            while (line[i] == ' ') i++;
            while (line[i] && line[i] != ' ') i++;          /* perms */
            while (line[i] == ' ') i++;
            while (line[i] && line[i] != ' ') { char c = line[i++]; off = off * 16u + (uint32_t)(c <= '9' ? c - '0' : (c | 0x20) - 'a' + 10); }
            const char *path = 0;
            for (uint32_t j = i; line[j]; j++) if (line[j] == '/') { path = line + j; break; }
            if (path && !off) {
                const char *leaf = base_name(path);
                for (uint32_t li = 0; li < n; li++)
                    if (!base[li] && !ml_strcmp(leaf, libs[li].name)) base[li] = lo;
            }
            len = 0;
        }
    }
    ml_close(fd);
    for (uint32_t i = 0; i < n; i++) if (!base[i]) return 0;
    return 1;
}

#ifdef MLV2_TARGET_A7C_203
/* Sony libInfraFsys.so bindings pinned to ILCE-7C FW 2.03 (ilce7c-fw203-8276.json).
 * Fsys_Seek (0x0001988c, FNV-1a 0xbc89de27) verified via Thumb-2 disassembly:
 *   r0=handle, (r2,r3)=int64_t offset, [sp+0]=whence (<=2), [sp+4]=int64_t *new_pos (nullable). */
typedef int (*fsys_open_t)(const char *path, uint32_t *handle, int flags);
typedef int (*fsys_read_t)(int handle, void *buf, int32_t len);
typedef int (*fsys_seek_t)(int handle, int64_t offset, int whence, int64_t *new_pos);
typedef int (*fsys_close_t)(int handle);
typedef int (*fsys_findfirst_t)(const char *pattern, uint32_t attr_mask, void *fi);
typedef int (*fsys_findnext_t)(void *fi);

typedef struct {
    fsys_open_t      f_open;
    fsys_read_t      f_read;
    fsys_seek_t      f_seek;
    fsys_close_t     f_close;
    fsys_findfirst_t f_first;
    fsys_findnext_t  f_next;
} FsysApi;

static int fsys_resolve_api(FsysApi *out) {
    SmodRelocLib lib;
    ml_memset(&lib, 0, sizeof(lib));
    const char *ln = "libInfraFsys.so";
    for (uint32_t i = 0; ln[i]; i++) lib.name[i] = ln[i];
    uint32_t base = 0u;
    if (!maps_bases(&lib, 1u, &base) || !base) return 0;
    if (ml_fnv1a((const uint8_t *)(base + 0x0001e57cu), 6u) != 0xff2623ddu) return 0;
    if (ml_fnv1a((const uint8_t *)(base + 0x00019088u), 6u) != 0x99be8b36u) return 0;
    if (ml_fnv1a((const uint8_t *)(base + 0x0001988cu), 6u) != 0xbc89de27u) return 0;
    if (ml_fnv1a((const uint8_t *)(base + 0x00018fc0u), 8u) != 0xa0fd0e8cu) return 0;
    if (ml_fnv1a((const uint8_t *)(base + 0x00019e88u), 6u) != 0xebef8eccu) return 0;
    if (ml_fnv1a((const uint8_t *)(base + 0x0001a074u), 6u) != 0x44f97f31u) return 0;
    out->f_open  = (fsys_open_t)((base + 0x0001e57cu) | 1u);
    out->f_read  = (fsys_read_t)((base + 0x00019088u) | 1u);
    out->f_seek  = (fsys_seek_t)((base + 0x0001988cu) | 1u);
    out->f_close = (fsys_close_t)((base + 0x00018fc0u) | 1u);
    out->f_first = (fsys_findfirst_t)((base + 0x00019e88u) | 1u);
    out->f_next  = (fsys_findnext_t)((base + 0x0001a074u) | 1u);
    return 1;
}

/* Optional write-path bindings (kept separate so read-only scanning never regresses). */
typedef int (*fsys_write_t)(int handle, const void *buf, int32_t len);
typedef int (*fsys_remove_t)(const char *path);
typedef int (*fsys_rename_t)(const char *old_p, const char *new_p);

typedef struct {
    fsys_open_t   f_open;
    fsys_write_t  f_write_flush;
    fsys_close_t  f_close;
    fsys_remove_t f_remove;
    fsys_rename_t f_rename;
} FsysWriteApi;

static int fsys_resolve_write_api(FsysWriteApi *out) {
    SmodRelocLib lib;
    ml_memset(&lib, 0, sizeof(lib));
    const char *ln = "libInfraFsys.so";
    for (uint32_t i = 0; ln[i]; i++) lib.name[i] = ln[i];
    uint32_t base = 0u;
    if (!maps_bases(&lib, 1u, &base) || !base) return 0;
    if (ml_fnv1a((const uint8_t *)(base + 0x0001e57cu), 6u) != 0xff2623ddu) return 0; /* Fsys_Open */
    if (ml_fnv1a((const uint8_t *)(base + 0x0001939cu), 6u) != 0x487c5b98u) return 0; /* Fsys_WriteAndFlush */
    if (ml_fnv1a((const uint8_t *)(base + 0x00018fc0u), 8u) != 0xa0fd0e8cu) return 0; /* Fsys_Close */
    if (ml_fnv1a((const uint8_t *)(base + 0x0001a1dcu), 6u) != 0xee864f85u) return 0; /* Fsys_Remove */
    if (ml_fnv1a((const uint8_t *)(base + 0x0001a6c4u), 8u) != 0x7fa70338u) return 0; /* Fsys_Rename */
    out->f_open        = (fsys_open_t)((base + 0x0001e57cu) | 1u);
    out->f_write_flush = (fsys_write_t)((base + 0x0001939cu) | 1u);
    out->f_close       = (fsys_close_t)((base + 0x00018fc0u) | 1u);
    out->f_remove      = (fsys_remove_t)((base + 0x0001a1dcu) | 1u);
    out->f_rename      = (fsys_rename_t)((base + 0x0001a6c4u) | 1u);
    return 1;
}

typedef struct {
    int          is_fsys;
    int          fd;
    uint32_t     fsys_h;
    fsys_read_t  f_read;
    fsys_seek_t  f_seek;
    fsys_close_t f_close;
} MlFile;
#else
typedef struct {
    int is_fsys;
    int fd;
} MlFile;
#endif

static int mlf_open(MlFile *f, const char *path) {
    ml_memset(f, 0, sizeof(*f));
    f->fd = -1;
#ifdef MLV2_TARGET_A7C_203
    if (path && path[0] && path[1] == ':') {
        FsysApi api;
        if (!fsys_resolve_api(&api) || !api.f_seek) return 0;
        uint32_t h = 0u;
        if (api.f_open(path, &h, 1) != 0) return 0;
        f->is_fsys = 1;
        f->fsys_h  = h;
        f->f_read  = api.f_read;
        f->f_seek  = api.f_seek;
        f->f_close = api.f_close;
        return 1;
    }
#endif
    int fd = ml_open(path, ML_O_RDONLY);
    if (fd < 0) return 0;
    f->fd = fd;
    return 1;
}

static int mlf_read(MlFile *f, void *buf, uint32_t len) {
#ifdef MLV2_TARGET_A7C_203
    if (f->is_fsys) {
        uint8_t *dst = (uint8_t *)buf;
        uint32_t got = 0u;
        while (got < len) {
            int nr = f->f_read((int)f->fsys_h, dst + got, (int32_t)(len - got));
            if (nr <= 0) break;
            got += (uint32_t)nr;
        }
        return (int)got;
    }
#endif
    return ml_read(f->fd, buf, len);
}

static int mlf_seek(MlFile *f, uint32_t off) {
#ifdef MLV2_TARGET_A7C_203
    if (f->is_fsys) return f->f_seek((int)f->fsys_h, (int64_t)off, 0, 0);
#endif
    return ml_lseek(f->fd, off);
}

static void mlf_close(MlFile *f) {
#ifdef MLV2_TARGET_A7C_203
    if (f->is_fsys) {
        if (f->f_close) f->f_close((int)f->fsys_h);
        f->is_fsys = 0;
        return;
    }
#endif
    if (f->fd >= 0) {
        ml_close(f->fd);
        f->fd = -1;
    }
}

/* Read and check the table at the current file position; fills libs and bias. Returns nrel or -1.
 * With code != 0 the listed words of the loaded code are relocated. */
static int reloc_apply(MlFile *f, uint32_t code_size, uint8_t *code, SmodRelocLib *libs, uint32_t *bias,
                       uint32_t *nlib_out) {
    uint32_t hdr[2], base[SMOD_RELOC_MAX_LIBS];
    if (mlf_read(f, hdr, 8) != 8 || hdr[0] != SMOD_RELOC_MAGIC) return -1;
    uint32_t nlib = hdr[1] & 0xffffu, nrel = hdr[1] >> 16;
    if (!nlib || nlib > SMOD_RELOC_MAX_LIBS || nrel > SMOD_RELOC_MAX) return -1;
    *nlib_out = nlib;
    uint32_t h = ml_fnv1a((const uint8_t *)hdr, 8);
    if (mlf_read(f, libs, nlib * sizeof(SmodRelocLib)) != (int)(nlib * sizeof(SmodRelocLib))) return -1;
    h = ml_fnv1a_more(h, (const uint8_t *)libs, nlib * sizeof(SmodRelocLib));
    for (uint32_t i = 0; i < nlib; i++) {
        libs[i].name[23] = 0;
        if (libs[i].ref_hi <= libs[i].ref_lo) return -1;
    }
    int have_bases = maps_bases(libs, nlib, base);
    if (have_bases) {
        for (uint32_t i = 0; i < nlib; i++) bias[i] = base[i] - libs[i].ref_lo;
    }
    uint32_t words[64];
    for (uint32_t done = 0; done < nrel;) {
        uint32_t chunk = nrel - done > 64u ? 64u : nrel - done;
        if (mlf_read(f, words, chunk * 4u) != (int)(chunk * 4u)) return -1;
        h = ml_fnv1a_more(h, (const uint8_t *)words, chunk * 4u);
        for (uint32_t k = 0; k < chunk; k++) {
            uint32_t off = words[k] & 0xffffffu, lib = words[k] >> 24;
            if (lib >= nlib || (off & 3u) || off + 4u > code_size) return -1;
            if (code && have_bases) {
                uint32_t w;
                ml_memcpy(&w, code + off, 4);
                w += bias[lib];
                ml_memcpy(code + off, &w, 4);
            }
        }
        done += chunk;
    }
    uint32_t want;
    if (mlf_read(f, &want, 4) != 4 || want != h) return -1;
    if (!have_bases) return -2;
    return (int)nrel;
}

/* Parse SMOD_V2_FLAG_SUBMENU ("SMNU") trailer at the current file position. */
static int submenu_parse(MlFile *f, Mod *m) {
    SmodSubmenuHeader sh;
    if (mlf_read(f, &sh, sizeof(sh)) != (int)sizeof(sh) || sh.magic != SMOD_SUBMENU_MAGIC) return 0;
    if (!sh.item_count || sh.item_count > SMOD_SUBMENU_MAX_ITEMS) return 0;
    if (sh.flags & (uint16_t)~(SMOD_SUBMENU_FLAG_RADIO | SMOD_SUBMENU_FLAG_AUTO_CLOSE)) return 0;
    if (sh.cfg_call_off && (!(sh.cfg_call_off & 1u) || sh.cfg_call_off >= m->code_size)) return 0;
    uint32_t bytes = (uint32_t)sh.item_count * (uint32_t)sizeof(SmodSubmenuItem);
    if (mlf_read(f, m->sub_items, bytes) != (int)bytes) return 0;
    uint32_t h = ml_fnv1a((const uint8_t *)&sh, sizeof(sh));
    h = ml_fnv1a_more(h, (const uint8_t *)m->sub_items, bytes);
    uint32_t want = 0;
    if (mlf_read(f, &want, 4) != 4 || want != h) return 0;

    if (sh.flags & SMOD_SUBMENU_FLAG_RADIO) {
        uint32_t radio_count = 0u, toggle_count = 0u;
        int seen_toggle = 0;
        for (uint32_t i = 0; i < sh.item_count; i++) {
            SmodSubmenuItem *it = &m->sub_items[i];
            it->label[23] = 0;
            for (uint32_t k = 0; k < SMOD_SUBMENU_MAX_OPTS; k++) it->opts[k][17] = 0;
            if (it->reserved[0] == SMOD_SUBMENU_ITEM_TOGGLE) {
                seen_toggle = 1;
                if (it->opt_count < 2u || it->opt_count > SMOD_SUBMENU_MAX_OPTS || it->default_val >= it->opt_count)
                    return 0;
                toggle_count++;
            } else if (it->reserved[0] == 0u) {
                if (seen_toggle || it->opt_count < 1u || it->opt_count > SMOD_SUBMENU_MAX_OPTS)
                    return 0;
                radio_count += it->opt_count;
            } else {
                return 0;
            }
        }
        if (radio_count < 2u || 1u + radio_count + toggle_count > MAX_MODS) return 0;
        if (1u + toggle_count > SMOD_SUBMENU_MAX_ITEMS) return 0;
        if ((uint32_t)sh.bss_cfg_off + 1u + toggle_count > m->extra_size) return 0;
        m->sub_vals[0] = m->sub_items[0].default_val < radio_count ? m->sub_items[0].default_val : 0u;
        uint32_t ti = 0u;
        for (uint32_t i = 0; i < sh.item_count; i++) {
            if (m->sub_items[i].reserved[0] == SMOD_SUBMENU_ITEM_TOGGLE)
                m->sub_vals[1u + ti++] = m->sub_items[i].default_val;
        }
        m->sub_count = sh.item_count;
        m->sub_bss_off = sh.bss_cfg_off;
        m->sub_flags = (uint8_t)sh.flags;
        m->sub_radio_count = (uint8_t)radio_count;
        m->sub_cfg_off = sh.cfg_call_off;
        return 1;
    }

    if ((uint32_t)sh.bss_cfg_off + (uint32_t)sh.item_count > m->extra_size) return 0;
    for (uint32_t i = 0; i < sh.item_count; i++) {
        SmodSubmenuItem *it = &m->sub_items[i];
        if (it->opt_count < 2u || it->opt_count > SMOD_SUBMENU_MAX_OPTS || it->default_val >= it->opt_count)
            return 0;
        it->label[23] = 0;
        for (uint32_t k = 0; k < SMOD_SUBMENU_MAX_OPTS; k++) it->opts[k][17] = 0;
        m->sub_vals[i] = it->default_val;
    }
    m->sub_count = sh.item_count;
    m->sub_bss_off = sh.bss_cfg_off;
    m->sub_flags = 0u;
    m->sub_radio_count = 0u;
    m->sub_cfg_off = sh.cfg_call_off;
    return 1;
}

static uint32_t maps_lib_base(const char *name) {
    SmodRelocLib lib;
    uint32_t base = 0;
    ml_memset(&lib, 0, sizeof(lib));
    for (uint32_t i = 0; i < 23u && name[i]; i++) lib.name[i] = name[i];
    return maps_bases(&lib, 1u, &base) ? base : 0u;
}

static int read_oril_id(Ctx *c) {
    if (c->oril_checked) return c->oril_ok;
    c->oril_checked = 1u;
    c->oril_ok = 0u;
    int fd = ml_open("/dev/mem", ML_O_RDONLY | ML_O_SYNC);
    if (fd < 0) { ml_log("oril_err", 1u); return 0; }
    uint32_t pg = ml_mmap_ro_page(fd, 0x035C6000u >> 12);
    if (!pg) { ml_close(fd); ml_log("oril_err", 2u); return 0; }
    const volatile uint32_t *w = (const volatile uint32_t *)pg;
    if (w[0] == 0xEA00000Au && w[1] == 0x4C49524Fu && w[2] == 4u) {
        c->oril_b8 = w[0xB8u / 4u];
        c->oril_bc = w[0xBCu / 4u];
        c->oril_aux48 = w[0x48u / 4u];
        c->oril_ok = 1u;
        ml_log("oril_id", c->oril_b8);
    } else {
        ml_log("oril_err", 3u);
    }
    ml_munmap(pg, 4096u);
    ml_close(fd);
    return c->oril_ok;
}

/* Parse SMOD_V2_FLAG_TARGETS ("TGT1") trailer at file_off. Returns 1 if well-formed
 * (setting m->invalid=1 if no target matches or a library is unmapped), 0 if corrupt. */
static int targets_parse(MlFile *f, Ctx *c, Mod *m, uint32_t file_off, uint32_t *next_off) {
    if (m->hook_count != 0u) return 0;
    SmodTargetHeader th;
    if (mlf_read(f, &th, sizeof(th)) != (int)sizeof(th) || th.magic != SMOD_TARGET_MAGIC) return 0;
    if (!th.target_count || th.target_count > SMOD_MAX_TARGETS) return 0;
    if (th.bss_idx_off != SMOD_TARGET_NO_BSS &&
        ((th.bss_idx_off & 3u) || m->extra_size < 4u || th.bss_idx_off > m->extra_size - 4u))
        return 0;
    uint32_t off = file_off + (uint32_t)sizeof(th);
    uint32_t h = ml_fnv1a((const uint8_t *)&th, sizeof(th));
    int matched_idx = -1;
    uint8_t matched_hooks = 0u;
    SmodTargetHook sel_hooks[SMOD_MAX_HOOKS];
    int have_oril = read_oril_id(c);
    int aux_mismatch = 0;
    /* Optional aux appendix (th.aux_off): per-entry expected ORIL +0x48 word, 0 = don't care.
     * Read it up front (the entry loop below needs it), then rewind to the entries. Its exact
     * placement right after the table checksum is verified after the entry loop. */
    uint32_t aux_words[SMOD_MAX_TARGETS];
    uint32_t aux_len = 0u;
    for (uint32_t ai = 0; ai < SMOD_MAX_TARGETS; ai++) aux_words[ai] = 0u;
    if (th.aux_off) {
        uint32_t acount = 0u, afnv = 0u;
        if (th.aux_off < (uint32_t)sizeof(th) + 4u) return 0;
        mlf_seek(f, file_off + th.aux_off);
        if (mlf_read(f, &acount, 4u) != 4 || acount != th.target_count) return 0;
        uint32_t ah = ml_fnv1a((const uint8_t *)&acount, 4u);
        for (uint32_t ai = 0; ai < acount; ai++) {
            if (mlf_read(f, &aux_words[ai], 4u) != 4) return 0;
            ah = ml_fnv1a_more(ah, (const uint8_t *)&aux_words[ai], 4u);
        }
        if (mlf_read(f, &afnv, 4u) != 4 || afnv != ah) return 0;
        aux_len = 4u + acount * 4u + 4u;
        mlf_seek(f, file_off + (uint32_t)sizeof(th));
    }
    for (uint32_t ti = 0; ti < th.target_count; ti++) {
        SmodTargetEntry te;
        if (mlf_read(f, &te, sizeof(te)) != (int)sizeof(te)) return 0;
        off += (uint32_t)sizeof(te);
        h = ml_fnv1a_more(h, (const uint8_t *)&te, sizeof(te));
        if ((!te.oril_b8 && !te.oril_bc) || te.hook_count > SMOD_MAX_HOOKS ||
            te.patch_count > SMOD_MAX_TARGET_PATCHES)
            return 0;
        int is_match = have_oril && matched_idx < 0 &&
                       te.oril_b8 == c->oril_b8 && te.oril_bc == c->oril_bc &&
                       (!aux_words[ti] || aux_words[ti] == c->oril_aux48);
        if (have_oril && te.oril_b8 == c->oril_b8 && te.oril_bc == c->oril_bc &&
            aux_words[ti] && aux_words[ti] != c->oril_aux48)
            aux_mismatch = 1;
        for (uint32_t hi = 0; hi < te.hook_count; hi++) {
            SmodTargetHook hk;
            if (mlf_read(f, &hk, sizeof(hk)) != (int)sizeof(hk)) return 0;
            off += (uint32_t)sizeof(hk);
            h = ml_fnv1a_more(h, (const uint8_t *)&hk, sizeof(hk));
            if (!hk.patch_size || hk.patch_size > SMOD_MAX_PATCH ||
                (hk.fixup_off != SMOD_V2_NO_FIXUP && (uint32_t)hk.fixup_off + 4u > hk.patch_size))
                return 0;
            hk.lib_name[23] = 0;
            if (is_match) ml_memcpy(&sel_hooks[hi], &hk, sizeof(hk));
        }
        for (uint32_t pi = 0; pi < te.patch_count; pi++) {
            SmodTargetWord wp;
            if (mlf_read(f, &wp, sizeof(wp)) != (int)sizeof(wp)) return 0;
            off += (uint32_t)sizeof(wp);
            h = ml_fnv1a_more(h, (const uint8_t *)&wp, sizeof(wp));
            if ((wp.code_off & 3u) || m->code_size < 4u || wp.code_off > m->code_size - 4u) return 0;
        }
        if (is_match) {
            matched_idx = (int)ti;
            matched_hooks = te.hook_count;
        }
    }
    uint32_t want = 0;
    if (mlf_read(f, &want, 4u) != 4 || want != h) return 0;
    off += 4u;
    if (th.aux_off && th.aux_off != off - file_off) return 0;
    off += aux_len;
    if (next_off) *next_off = off;
    if (matched_idx < 0) {
        m->invalid = 1u;
        ml_log("tgt_nomatch", have_oril ? c->oril_b8 : 0u);
        /* Marker string: host tools detect aux-capable cores by b"tgt_aux_nomatch". */
        if (aux_mismatch) ml_log("tgt_aux_nomatch", c->oril_aux48);
        return 1;
    }
    for (uint32_t hi = 0; hi < matched_hooks; hi++) {
        uint32_t base = maps_lib_base(sel_hooks[hi].lib_name);
        if (!base) {
            m->invalid = 1u;
            ml_log("tgt_nolib", hi);
            return 1;
        }
        if (sel_hooks[hi].lib_off > 0xffffffffu - base) return 0;
        uint32_t target = base + sel_hooks[hi].lib_off;
        if (target < 0x00100000u || sel_hooks[hi].patch_size > 0xffffffffu - target) return 0;
        m->hooks[hi].target = target;
        m->hooks[hi].size = sel_hooks[hi].patch_size;
        m->hooks[hi].fixup = sel_hooks[hi].fixup_off;
        ml_memcpy(m->hooks[hi].orig, sel_hooks[hi].orig_bytes, SMOD_MAX_PATCH);
        ml_memcpy(m->hooks[hi].patch, sel_hooks[hi].tmpl, SMOD_MAX_PATCH);
    }
    m->hook_count = matched_hooks;
    m->has_target = 1u;
    m->tgt_idx = (uint8_t)matched_idx;
    m->tgt_off = file_off;
    m->tgt_bss_off = th.bss_idx_off;
    return 1;
}

static int excl_parse(MlFile *f, Mod *m) {
    SmodExclTrailer ex;
    if (mlf_read(f, &ex, sizeof(ex)) != (int)sizeof(ex)) return 0;
    if (ex.magic != SMOD_EXCL_MAGIC || !ex.group) return 0;
    if (ml_fnv1a((const uint8_t *)&ex, 8u) != ex.fnv1a_32) return 0;
    m->excl_group = ex.group;
    return 1;
}

static int targets_apply_words(const Mod *m, uint8_t *dst) {
    MlFile mf;
    if (!mlf_open(&mf, m->path)) return 3;
    mlf_seek(&mf, m->tgt_off);
    SmodTargetHeader th;
    if (mlf_read(&mf, &th, sizeof(th)) != (int)sizeof(th) || th.magic != SMOD_TARGET_MAGIC ||
        m->tgt_idx >= th.target_count) {
        mlf_close(&mf);
        return 9;
    }
    uint32_t h = ml_fnv1a((const uint8_t *)&th, sizeof(th));
    SmodTargetWord sel_words[SMOD_MAX_TARGET_PATCHES];
    uint8_t sel_nwords = 0u;
    for (uint32_t ti = 0; ti < th.target_count; ti++) {
        SmodTargetEntry te;
        if (mlf_read(&mf, &te, sizeof(te)) != (int)sizeof(te)) { mlf_close(&mf); return 9; }
        h = ml_fnv1a_more(h, (const uint8_t *)&te, sizeof(te));
        if (te.hook_count > SMOD_MAX_HOOKS || te.patch_count > SMOD_MAX_TARGET_PATCHES) {
            mlf_close(&mf);
            return 9;
        }
        for (uint32_t hi = 0; hi < te.hook_count; hi++) {
            SmodTargetHook hk;
            if (mlf_read(&mf, &hk, sizeof(hk)) != (int)sizeof(hk)) { mlf_close(&mf); return 9; }
            h = ml_fnv1a_more(h, (const uint8_t *)&hk, sizeof(hk));
        }
        for (uint32_t pi = 0; pi < te.patch_count; pi++) {
            SmodTargetWord wp;
            if (mlf_read(&mf, &wp, sizeof(wp)) != (int)sizeof(wp)) { mlf_close(&mf); return 9; }
            h = ml_fnv1a_more(h, (const uint8_t *)&wp, sizeof(wp));
            if (ti == m->tgt_idx) {
                if ((wp.code_off & 3u) || m->code_size < 4u || wp.code_off > m->code_size - 4u) {
                    mlf_close(&mf);
                    return 9;
                }
                wp.lib_name[23] = 0;
                ml_memcpy(&sel_words[sel_nwords++], &wp, sizeof(wp));
            }
        }
    }
    uint32_t want = 0;
    if (mlf_read(&mf, &want, 4u) != 4 || want != h) { mlf_close(&mf); return 9; }
    mlf_close(&mf);
    for (uint32_t pi = 0; pi < sel_nwords; pi++) {
        uint32_t val = sel_words[pi].value;
        if (sel_words[pi].lib_name[0]) {
            uint32_t base = maps_lib_base(sel_words[pi].lib_name);
            if (!base) return 10;
            val += base;
        }
        ml_memcpy(dst + sel_words[pi].code_off, &val, 4u);
    }
    return 0;
}

/* Parse one .mod header into m; returns 1 if valid. */
static int parse_mod(Ctx *c, const char *path, Mod *m) {
    MlFile mf;
    if (!mlf_open(&mf, path)) return 0;
    uint8_t hdr[68];
    int ok = mlf_read(&mf, hdr, sizeof(hdr)) == (int)sizeof(hdr);
    const SmodV1Header *h1 = (const SmodV1Header *)hdr;
    const SmodV2Header *h2 = (const SmodV2Header *)hdr;
    ml_memset(m, 0, sizeof(*m));
    if (ok && h1->magic == SMOD_MAGIC && h1->version == 1u && h1->hook_count <= SMOD_MAX_HOOKS &&
        h1->code_size && !(h1->code_size & 3u) && h1->code_size <= 1024u * 1024u &&
        h1->code_addr >= 0x00100000u && h1->code_addr <= 0xffffffffu - h1->code_size &&
        (!h1->state_size || (h1->state_addr >= 0x00100000u && h1->state_size <= 1024u * 1024u &&
                             h1->state_addr <= 0xffffffffu - h1->state_size))) {
        m->kind = KIND_V1;
        m->flags = (uint8_t)h1->flags;
        m->hook_count = (uint8_t)h1->hook_count;
        m->code_size = h1->code_size;
        m->extra_size = h1->state_size;
        m->addr = h1->code_addr;
        m->state_addr = h1->state_addr;
        m->fnv = h1->fnv1a_32;
        ml_memcpy(m->name, h1->name, 31);
        for (uint32_t i = 0; i < m->hook_count && ok; i++) {
            SmodV1Hook hk;
            ok = mlf_read(&mf, &hk, sizeof(hk)) == (int)sizeof(hk) && hk.patch_size >= 1u &&
                 hk.patch_size <= SMOD_MAX_PATCH && hk.target_addr >= 0x00100000u;
            if (!ok) break;
            m->hooks[i].target = hk.target_addr;
            m->hooks[i].size = (uint8_t)hk.patch_size;
            m->hooks[i].fixup = SMOD_V2_NO_FIXUP;
            ml_memcpy(m->hooks[i].orig, hk.orig_bytes, SMOD_MAX_PATCH);
            ml_memcpy(m->hooks[i].patch, hk.hook_bytes, SMOD_MAX_PATCH);
        }
        m->data_off = 68u + m->hook_count * 40u;
    } else if (ok && h2->magic == SMOD_MAGIC && h2->version == 2u && h2->hook_count <= SMOD_MAX_HOOKS &&
               h2->code_size && !(h2->code_size & 3u) &&
               h2->code_size <= 1024u * 1024u && h2->bss_size <= 1024u * 1024u - h2->code_size &&
               (!h2->on_off || ((h2->on_off & 1u) && h2->on_off < h2->code_size)) &&
               (!h2->off_off || ((h2->off_off & 1u) && h2->off_off < h2->code_size))) {
        m->kind = KIND_V2;
        m->flags = (uint8_t)h2->flags;
        m->flags_hi = (uint8_t)(h2->flags >> 8);
        m->hook_count = (uint8_t)h2->hook_count;
        m->code_size = h2->code_size;
        m->extra_size = h2->bss_size;
        m->on_off = h2->on_off;
        m->off_off = h2->off_off;
        m->fnv = h2->fnv1a_32;
        ml_memcpy(m->name, h2->name, 31);
        for (uint32_t i = 0; i < m->hook_count && ok; i++) {
            SmodV2Hook hk;
            ok = mlf_read(&mf, &hk, sizeof(hk)) == (int)sizeof(hk) && hk.patch_size >= 1u &&
                 hk.patch_size <= SMOD_MAX_PATCH && hk.target_addr >= 0x00100000u &&
                 (hk.fixup_off == SMOD_V2_NO_FIXUP || hk.fixup_off + 4u <= hk.patch_size);
            if (!ok) break;
            m->hooks[i].target = hk.target_addr;
            m->hooks[i].size = hk.patch_size;
            m->hooks[i].fixup = hk.fixup_off;
            ml_memcpy(m->hooks[i].orig, hk.orig_bytes, SMOD_MAX_PATCH);
            ml_memcpy(m->hooks[i].patch, hk.tmpl, SMOD_MAX_PATCH);
        }
        m->data_off = 68u + m->hook_count * 40u;
        uint32_t trailer_off = m->data_off + m->code_size;
        if (ok && (m->flags & SMOD_V2_FLAG_RELOC)) {
            SmodRelocLib libs[SMOD_RELOC_MAX_LIBS];
            uint32_t bias[SMOD_RELOC_MAX_LIBS];
            mlf_seek(&mf, trailer_off);
            uint32_t nlib = 0;
            int nrel = reloc_apply(&mf, m->code_size, 0, libs, bias, &nlib);
            if (nrel == -2) {
                m->invalid = 1;               /* a listed library is not mapped: shown as ERR */
                ml_log("reloc_nolib", 0);
                trailer_off = 0u;
            } else if (nrel < 0) {
                ok = 0;
            } else {
                trailer_off += 8u + nlib * (uint32_t)sizeof(SmodRelocLib) + (uint32_t)nrel * 4u + 4u;
                for (uint32_t i = 0; i < m->hook_count; i++)
                    for (uint32_t li = 0; li < nlib; li++)
                        if (m->hooks[i].target >= libs[li].ref_lo && m->hooks[i].target < libs[li].ref_hi) {
                            m->hooks[i].target += bias[li];
                            break;
                        }
            }
        }
        if (ok && (m->flags & SMOD_V2_FLAG_SUBMENU)) {
            if (m->flags & SMOD_V2_FLAG_ACTION) {
                ok = 0;
            } else if (trailer_off) {
                mlf_seek(&mf, trailer_off);
                if (!submenu_parse(&mf, m)) ok = 0;
                else trailer_off += (uint32_t)sizeof(SmodSubmenuHeader) +
                                    (uint32_t)m->sub_count * (uint32_t)sizeof(SmodSubmenuItem) + 4u;
            }
        }
        if (ok && (m->flags & SMOD_V2_FLAG_TARGETS) && trailer_off) {
            mlf_seek(&mf, trailer_off);
            if (!targets_parse(&mf, c, m, trailer_off, &trailer_off)) ok = 0;
        }
        if (ok && (m->flags & SMOD_V2_FLAG_EXCL) && trailer_off) {
            mlf_seek(&mf, trailer_off);
            if (!excl_parse(&mf, m)) ok = 0;
        }
    } else {
        ok = 0;
    }
    mlf_close(&mf);
    if (!ok) { ml_log("scan_bad", h1->magic); return 0; }
    ml_memset(m->path, 0, sizeof(m->path));
    for (uint32_t k = 0; k < sizeof(m->path) - 1u && path[k]; k++) m->path[k] = path[k];
    m->name[31] = 0;
    m->present = 1;
    return 1;
}

static void scan_mods_in(Ctx *c, const char *dir, const char *folder) {
    int dfd = ml_open(dir, ML_O_RDONLY | ML_O_DIRECTORY);
    if (dfd < 0) return;
    char sub_paths[MAX_FOLDERS][112];
    char sub_names[MAX_FOLDERS][24];
    uint32_t nsub = 0;
    int n;
    while ((n = ml_getdents64(dfd, c->scan_buf, sizeof(c->scan_buf))) > 0 && c->scan_count < MAX_MODS) {
        for (int pos = 0; pos + 20 <= n && c->scan_count < MAX_MODS;) {
            struct dirent64 *d = (struct dirent64 *)(c->scan_buf + pos);
            if (d->reclen < 20u || pos + (int)d->reclen > n) break;
            d->name[d->reclen - 20u] = 0;
            pos += d->reclen;
            if (!d->name[0] || d->name[0] == '.') continue;
            char path[112];
            join(path, sizeof(path), dir, d->name);
            if (!folder && d->type == 4u && !ends_with_mod(d->name)) {
                if (nsub < MAX_FOLDERS) {
                    ml_memcpy(sub_paths[nsub], path, sizeof(sub_paths[nsub]));
                    ml_memset(sub_names[nsub], 0, sizeof(sub_names[nsub]));
                    for (uint32_t k = 0; k < 23u && d->name[k]; k++) sub_names[nsub][k] = d->name[k];
                    nsub++;
                }
                continue;
            }
            if (!ends_with_mod(d->name)) continue;
            if (already_listed(c, path)) continue;   /* first folder wins for a given file name */
            Mod *m = &c->scan[c->scan_count];
            if (parse_mod(c, path, m)) {
                ml_memset(m->folder, 0, sizeof(m->folder));
                if (folder) {
                    if (eq_ci(folder, "Dev")) {
                        m->folder[0] = 'D'; m->folder[1] = 'e'; m->folder[2] = 'v';
                    } else {
                        for (uint32_t k = 0; k < 23u && folder[k]; k++) m->folder[k] = folder[k];
                    }
                }
                c->scan_count++;
            }
        }
    }
    ml_close(dfd);
    for (uint32_t s = 0; s < nsub && c->scan_count < MAX_MODS; s++)
        scan_mods_in(c, sub_paths[s], sub_names[s]);
}

static void scan_dir(Ctx *c, const char *dir) { scan_mods_in(c, dir, 0); }

/* Rescan every folder and merge: enabled mods always stay; disabled ones follow the files. */
static void preserve_sub_vals(const Mod *old, Mod *nm);

#ifdef MLV2_TARGET_A7C_203
/* Zero-copy SD scan via Sony libInfraFsys.so: lists <drv>:/MODS/ mod files across Family-B drives
 * ('B'..'Z', skipping A: PMHOME) and calls parse_mod() directly on "<drv>:/MODS/<name>".
 * Zero files are written into /tmp_bt/mods/. Volatile /tmp_bt/mods/ entries already scanned
 * win via case-insensitive already_listed(). */
static void scan_fsys_dir(Ctx *c, const FsysApi *api, uint8_t *fsys_fb,
                          const char *sd_dir, const char *folder, uint32_t *listed_io) {
    for (uint32_t step = 0u; step < 64u && c->scan_count < MAX_MODS; step++) {
        const char *name = *(const char * const *)fsys_fb;
        if (name && name[0]) {
            uint32_t nlen = 0u;
            int bad = 0;
            while (name[nlen] && nlen < 44u) {
                if (name[nlen] == '/' || name[nlen] == '\\') bad = 1;
                if (name[nlen] == '.' && name[nlen + 1u] == '.') bad = 1;
                nlen++;
            }
            if (!bad && nlen >= 5u && nlen < 40u &&
                name[nlen - 4u] == '.' &&
                (name[nlen - 3u] == 'm' || name[nlen - 3u] == 'M') &&
                (name[nlen - 2u] == 'o' || name[nlen - 2u] == 'O') &&
                (name[nlen - 1u] == 'd' || name[nlen - 1u] == 'D')) {
                char src_p[64];
                uint32_t i = 0u;
                while (sd_dir[i]) { src_p[i] = sd_dir[i]; i++; }
                for (uint32_t k = 0u; k < nlen; k++) src_p[i++] = name[k];
                src_p[i] = 0;
                if (!already_listed(c, src_p)) {
                    Mod *m = &c->scan[c->scan_count];
                    if (parse_mod(c, src_p, m)) {
                        ml_memset(m->folder, 0, sizeof(m->folder));
                        if (folder) {
                            for (uint32_t k = 0u; k < 23u && folder[k]; k++) m->folder[k] = folder[k];
                        }
                        c->scan_count++;
                        if (listed_io) (*listed_io)++;
                    }
                }
            }
        }
        if (api->f_next(fsys_fb) != 0) break;
    }
}

static int scan_sd_mods_via_fsys_buf(Ctx *c, uint8_t *fsys_fb) {
    FsysApi api;
    if (!fsys_resolve_api(&api)) return 0;

    char sd_dir[16];
    char pat[20];
    char off_p[16];
    int found_drv = 0;
    for (char drv = 'A'; drv <= 'Z'; drv++) {
        off_p[0] = drv; off_p[1] = ':'; off_p[2] = '/';
        off_p[3] = 'M'; off_p[4] = 'L'; off_p[5] = 'V'; off_p[6] = '2';
        off_p[7] = '.'; off_p[8] = 'O'; off_p[9] = 'F'; off_p[10] = 'F'; off_p[11] = 0;
        uint32_t oh = 0u;
        if (api.f_open(off_p, &oh, 1) == 0) {
            api.f_close((int)oh);
            c->fsys_drv = (uint8_t)drv;
            c->fsys_synced = 1u;
            ml_log("fsys_mlv2_off", (uint32_t)(uint8_t)drv);
            return 1;
        }
        pat[0] = drv; pat[1] = ':'; pat[2] = '/';
        pat[3] = 'M'; pat[4] = 'O'; pat[5] = 'D'; pat[6] = 'S';
        pat[7] = '/'; pat[8] = '*'; pat[9] = 0;
        int rc = api.f_first(pat, 0x80u, fsys_fb);
        if (rc == 2) {
            pat[9] = '.'; pat[10] = '*'; pat[11] = 0;
            rc = api.f_first(pat, 0x80u, fsys_fb);
        }
        if (rc == 0) {
            sd_dir[0] = drv; sd_dir[1] = ':'; sd_dir[2] = '/';
            sd_dir[3] = 'M'; sd_dir[4] = 'O'; sd_dir[5] = 'D'; sd_dir[6] = 'S';
            sd_dir[7] = '/'; sd_dir[8] = 0;
            found_drv = (int)(uint8_t)drv;
            c->fsys_drv = (uint8_t)drv;
            ml_log("fsys_drv", (uint32_t)found_drv);
            break;
        }
    }
    if (!found_drv) {
        uint32_t mask = 0u;
        for (char drv = 'A'; drv <= 'Z'; drv++) {
            pat[0] = drv; pat[1] = ':'; pat[2] = '/'; pat[3] = '*'; pat[4] = 0;
            if (api.f_first(pat, 0x80u, fsys_fb) == 0) mask |= (1u << (uint32_t)(drv - 'A'));
        }
        ml_log("fsys_drvmask", mask);
        for (char drv = 'A'; drv <= 'B'; drv++) {
            pat[0] = drv; pat[1] = ':'; pat[2] = '/';
            pat[3] = 'M'; pat[4] = 'O'; pat[5] = 'D'; pat[6] = 'S';
            pat[7] = '/'; pat[8] = '*'; pat[9] = 0;
            int rcd = api.f_first(pat, 0x80u, fsys_fb);
            ml_log(drv == 'A' ? "fsys_rc_a" : "fsys_rc_b", (uint32_t)rcd);
        }
        return 0;
    }

    uint32_t listed = 0u;
    scan_fsys_dir(c, &api, fsys_fb, sd_dir, 0, &listed);

    /* Also scan optional <drv>:/MODS/DEV/ and <drv>:/MODS/VIDEO/ into non-exclusive submenus. */
    char sub_dir[24];
    const char *sub_names[2];
    sub_names[0] = "DEV";
    sub_names[1] = "VIDEO";
    const char *sub_labels[2];
    sub_labels[0] = "Dev";
    sub_labels[1] = "Video";
    for (uint32_t s = 0u; s < 2u; s++) {
        sub_dir[0] = (char)found_drv; sub_dir[1] = ':'; sub_dir[2] = '/';
        sub_dir[3] = 'M'; sub_dir[4] = 'O'; sub_dir[5] = 'D'; sub_dir[6] = 'S';
        sub_dir[7] = '/';
        uint32_t pos = 8u;
        for (uint32_t k = 0u; sub_names[s][k]; k++) sub_dir[pos++] = sub_names[s][k];
        sub_dir[pos++] = '/'; sub_dir[pos] = 0;
        for (uint32_t k = 0u; k < pos; k++) pat[k] = sub_dir[k];
        pat[pos] = '*'; pat[pos + 1u] = 0;
        int drc = api.f_first(pat, 0x80u, fsys_fb);
        if (drc == 2) {
            pat[pos + 1u] = '.'; pat[pos + 2u] = '*'; pat[pos + 3u] = 0;
            drc = api.f_first(pat, 0x80u, fsys_fb);
        }
        if (drc == 0) {
            scan_fsys_dir(c, &api, fsys_fb, sub_dir, sub_labels[s], &listed);
        }
    }

    c->fsys_synced = 1u;
    ml_log("fsys_zc_scan", listed);
    return 1;
}

static int scan_sd_mods_via_fsys(Ctx *c) {
    uint32_t scratch = ml_mmap_rwx(4096u);
    if (!scratch) return 0;
    ml_memset((void *)scratch, 0, 2112u);
    int ok = scan_sd_mods_via_fsys_buf(c, (uint8_t *)scratch);
    ml_munmap(scratch, 4096u);
    return ok;
}
#endif

static int is_action(const Mod *m);
static int has_submenu(const Mod *m);
static int is_radio_submenu(const Mod *m);
static uint32_t sub_cfg_len(const Mod *m);
static const SmodSubmenuItem *radio_toggle_item(const Mod *m, uint32_t t);
static int sd_disabled(Ctx *c);

/* Read optional /tmp_bt/mlv2/mods.cfg (or <drv>:/MODS/MODS.CFG fallback, <=2047 B).
 * Supports both legacy `NAME=1` / `NAME=0` and extended `NAME=1:v0,v1,...`.
 * Bounds-checks submenu values against option counts before applying to nm->sub_vals[].
 * Returns 1 if Name=1, 0 if Name=0, -1 if absent. */
static int mods_cfg_apply(Ctx *c, Mod *nm) {
    const char *mod_name = base_name(nm->path);
    MlFile mf;
    int opened = mlf_open(&mf, "/tmp_bt/mlv2/mods.cfg");
#ifdef MLV2_TARGET_A7C_203
    if (!opened && c->fsys_drv) {
        char sd_cfg[24];
        sd_cfg[0] = (char)c->fsys_drv;
        const char *rest = ":/MODS/MODS.CFG";
        uint32_t k = 0u;
        while (rest[k]) { sd_cfg[1u + k] = rest[k]; k++; }
        sd_cfg[1u + k] = 0;
        opened = mlf_open(&mf, sd_cfg);
    }
#endif
    (void)c;
    if (!opened) return -1;
    char buf[2048];
    int n = mlf_read(&mf, buf, sizeof(buf) - 1u);
    mlf_close(&mf);
    if (n <= 0) return -1;
    buf[n] = 0;
    int pos = 0;
    while (pos < n) {
        while (pos < n && (buf[pos] == '\n' || buf[pos] == '\r' || buf[pos] == ' ' || buf[pos] == '\t')) pos++;
        if (pos >= n) break;
        if (buf[pos] == '#') { while (pos < n && buf[pos] != '\n') pos++; continue; }
        int kstart = pos;
        while (pos < n && buf[pos] != '=' && buf[pos] != '\n' && buf[pos] != '\r') pos++;
        if (pos >= n || buf[pos] != '=') { while (pos < n && buf[pos] != '\n') pos++; continue; }
        int kend = pos;
        while (kend > kstart && (buf[kend - 1] == ' ' || buf[kend - 1] == '\t')) kend--;
        pos++; /* skip '=' */
        while (pos < n && (buf[pos] == ' ' || buf[pos] == '\t')) pos++;
        char val = (pos < n) ? buf[pos] : 0;
        if (pos < n && (val == '0' || val == '1')) pos++;
        int vstart = pos;
        while (pos < n && buf[pos] != '\n' && buf[pos] != '\r') pos++;
        int vend = pos;
        char key[48];
        int klen = kend - kstart;
        if (klen > 0 && klen < (int)sizeof(key)) {
            ml_memcpy(key, buf + kstart, (uint32_t)klen);
            key[klen] = 0;
            if (eq_ci(key, mod_name)) {
                if (has_submenu(nm) && vstart < vend && buf[vstart] == ':') {
                    uint32_t slen = sub_cfg_len(nm);
                    uint32_t si = 0u;
                    int p = vstart + 1;
                    while (p < vend && si < slen && si < sizeof(nm->sub_vals)) {
                        while (p < vend && (buf[p] == ' ' || buf[p] == '\t')) p++;
                        uint32_t acc = 0u;
                        int digits = 0;
                        while (p < vend && buf[p] >= '0' && buf[p] <= '9') {
                            acc = acc * 10u + (uint32_t)(buf[p] - '0');
                            if (acc > 255u) acc = 256u;
                            digits++;
                            p++;
                        }
                        if (digits > 0 && acc <= 255u) {
                            uint32_t limit = 0u;
                            if (is_radio_submenu(nm)) {
                                if (si == 0u) limit = (uint32_t)nm->sub_radio_count + 1u;
                                else {
                                    const SmodSubmenuItem *it = radio_toggle_item(nm, si - 1u);
                                    if (it) limit = (uint32_t)it->opt_count;
                                }
                            } else if (si < nm->sub_count) {
                                limit = (uint32_t)nm->sub_items[si].opt_count;
                            }
                            if (acc < limit) nm->sub_vals[si] = (uint8_t)acc;
                        }
                        si++;
                        while (p < vend && buf[p] != ',') p++;
                        if (p < vend && buf[p] == ',') p++;
                    }
                }
                if (val == '1') return 1;
                if (val == '0') return 0;
            }
        }
    }
    return -1;
}

static char *cfg_put_u8(char *p, char *end, uint8_t v) {
    uint32_t u = (uint32_t)v;
    uint32_t h = 0u, t = 0u;
    while (u >= 100u) { u -= 100u; h++; }
    while (u >= 10u) { u -= 10u; t++; }
    if (h && p < end) *p++ = (char)('0' + h);
    if ((h || t) && p < end) *p++ = (char)('0' + t);
    if (p < end) *p++ = (char)('0' + u);
    return p;
}

/* Persist all non-action, non-invalid mods' ON/OFF + SMNU values to RAM (/tmp_bt/mlv2/mods.cfg)
 * and, on ILCE-7C FW 2.03 when A: (SD card, never B: internal flash) is active, atomically to
 * A:/MODS/MODS.CFG via Sony libInfraFsys.so (MODS.TMP -> WriteAndFlush -> Close -> Rename).
 * MUST ONLY be called from Sony's UI thread (never from background worker threads). */
static void mods_cfg_save(Ctx *c) {
    if (!c) return;
    char buf[2048];
    char *p = buf;
    char *end = buf + sizeof(buf) - 1u;
    for (uint32_t i = 0u; i < c->mod_count; i++) {
        const Mod *m = &c->mods[i];
        if (m->invalid || is_action(m)) continue;
        const char *bn = base_name(m->path);
        if (!bn || !bn[0]) continue;
        uint32_t blen = 0u;
        while (bn[blen]) blen++;
        uint32_t need = blen + 4u + (has_submenu(m) ? sub_cfg_len(m) * 4u + 1u : 0u);
        if ((uint32_t)(end - p) < need) break;
        for (uint32_t k = 0u; k < blen; k++) *p++ = bn[k];
        *p++ = '=';
        *p++ = m->enabled ? '1' : '0';
        if (has_submenu(m)) {
            uint32_t slen = sub_cfg_len(m);
            *p++ = ':';
            for (uint32_t s = 0u; s < slen; s++) {
                if (s > 0u) *p++ = ',';
                p = cfg_put_u8(p, end, m->sub_vals[s]);
            }
        }
        *p++ = '\n';
    }
    uint32_t len = (uint32_t)(p - buf);
    if (!len) return;

    int fd = ml_open("/tmp_bt/mlv2/mods.cfg", ML_O_WR_CREAT_TRUNC);
    if (fd >= 0) {
        (void)ml_write(fd, buf, len);
        ml_close(fd);
    }

#ifdef MLV2_TARGET_A7C_203
    if (!sd_disabled(c) && c->fsys_drv >= (uint8_t)'A' && c->fsys_drv <= (uint8_t)'Z') {
        FsysWriteApi wapi;
        if (!fsys_resolve_write_api(&wapi)) {
            ml_log("cfg_save_sd", 0xEEEE0001u);
            return;
        }
        char tmp_p[20];
        char dst_p[20];
        const char *rest_t = ":/MODS/MODS.TMP";
        const char *rest_d = ":/MODS/MODS.CFG";
        tmp_p[0] = (char)c->fsys_drv;
        dst_p[0] = (char)c->fsys_drv;
        uint32_t k = 0u;
        while (rest_t[k]) { tmp_p[1u + k] = rest_t[k]; k++; }
        tmp_p[1u + k] = 0;
        k = 0u;
        while (rest_d[k]) { dst_p[1u + k] = rest_d[k]; k++; }
        dst_p[1u + k] = 0;
        (void)wapi.f_remove(tmp_p);
        uint32_t h = 0u;
        int rc = wapi.f_open(tmp_p, &h, 6); /* FSYS_O_WRONLY | FSYS_O_CREAT (E0220/E0235) */
        if (rc != 0) {
            ml_log("cfg_open", (uint32_t)rc);
        } else if (h != 0u) {
            int wrc = wapi.f_write_flush((int)h, buf, (int32_t)len);
            (void)wapi.f_close((int)h);
            if (wrc >= 0) {
                (void)wapi.f_remove(dst_p);
                rc = wapi.f_rename(tmp_p, "MODS.CFG");
                if (rc != 0) {
                    ml_log("cfg_ren", (uint32_t)rc);
                    uint32_t h2 = 0u;
                    rc = wapi.f_open(dst_p, &h2, 6);
                    if (rc == 0 && h2 != 0u) {
                        int wrc2 = wapi.f_write_flush((int)h2, buf, (int32_t)len);
                        (void)wapi.f_close((int)h2);
                        rc = (wrc2 >= 0) ? 0 : wrc2;
                    } else if (rc == 0) {
                        rc = -1;
                    }
                    (void)wapi.f_remove(tmp_p);
                }
            } else {
                ml_log("cfg_write", (uint32_t)wrc);
                rc = wrc;
            }
        } else {
            rc = -1;
        }
        ml_log("cfg_save_sd", (uint32_t)rc);
    }
#endif
}

static void rescan(Ctx *c) {
    /* Folders in priority order, NUL-separated (built at run time; no pointer table).
     * /tmp_bt/mods is scanned FIRST so volatile PrismLink push builds always override SD. */
    const char *dirs = "/tmp_bt/mods\0/mnt/mmca1/mods\0/media/mmca1/mods\0/mnt/sd/mods\0";
    int is_managed = 0;
    int managed = ml_open(MLV2_SD_MANAGED, ML_O_RDONLY);
    if (managed >= 0) {
        ml_close(managed);
        dirs = "/tmp_bt/mods\0";
        is_managed = 1;
    }
    c->scan_count = 0;
    for (const char *d = dirs; *d; ) {
        scan_dir(c, d);
        while (*d) d++;
        d++;
    }
    int fsys_ok = 1;
#ifdef MLV2_TARGET_A7C_203
    if (!is_managed) fsys_ok = scan_sd_mods_via_fsys(c);
#endif
    (void)is_managed;
    Mod *out = c->scan;
    Mod *keep = c->keep;
    uint32_t keep_n = 0;
    /* Pass 1: enabled mods stay, refreshed with presence / staleness.
     * Preserve presence on SD mods during transient InfraFsys unavailability so they
     * do not flip to ERR when the card is temporarily busy. */
    for (uint32_t i = 0; i < c->mod_count; i++) {
        Mod *m = &c->mods[i];
        if (!m->enabled) continue;
        int is_sd_mod = (m->path[0] && m->path[1] == ':');
        m->present = (!fsys_ok && is_sd_mod) ? 1u : 0u;
        m->stale = 0;
        for (uint32_t j = 0; j < c->scan_count; j++) {
            int exact = !ml_strcmp(out[j].path, m->path);
            int same_bn = eq_ci(base_name(out[j].path), base_name(m->path));
            int same_id = (m->kind == KIND_V2 && out[j].kind == KIND_V2 &&
                           m->fnv && m->fnv == out[j].fnv && !ml_strcmp(m->name, out[j].name));
            if (exact || same_bn || same_id) {
                m->present = 1;
                m->stale = out[j].fnv != m->fnv;
                if (!exact && same_bn && is_sd_mod && out[j].path[0] && out[j].path[1] == ':') {
                    /* Mod moved (e.g. A:/MODS/ -> A:/MODS/DEV/ or B: -> A:): adopt new path/folder. */
                    ml_memcpy(m->path, out[j].path, sizeof(m->path));
                    ml_memcpy(m->folder, out[j].folder, sizeof(m->folder));
                }
                out[j].present = 2;
            }
        }
        int dup_keep = 0;
        for (uint32_t k = 0; k < keep_n; k++)
            if (eq_ci(base_name(keep[k].path), base_name(m->path))) { dup_keep = 1; break; }
        if (!dup_keep) ml_memcpy(&keep[keep_n++], m, sizeof(Mod));
    }
    /* Pass 2: disabled entries are replaced by the current files (keeping any v2 mapping). */
    for (uint32_t j = 0; j < c->scan_count && keep_n < MAX_MODS; j++) {
        if (out[j].present == 2) continue;
        Mod *nm = &out[j];
        int dup_keep = 0;
        for (uint32_t k = 0; k < keep_n; k++)
            if (eq_ci(base_name(keep[k].path), base_name(nm->path))) { dup_keep = 1; break; }
        if (dup_keep) continue;
        int known = 0;
        for (uint32_t i = 0; i < c->mod_count; i++)
            if (!ml_strcmp(c->mods[i].path, nm->path)) known = 1;
        if (!known && nm->kind == KIND_V2 && !nm->invalid) {
            int cfg = mods_cfg_apply(c, nm);
            if (cfg == 1) {
                nm->present = 3;          /* explicitly enabled via mods.cfg */
            } else if (cfg != 0 && (nm->flags & SMOD_V2_FLAG_AUTO_ON) &&
                       !(nm->flags_hi & (uint8_t)(SMOD_V2_FLAG_REQUIRES_ACK >> 8))) {
                nm->present = 3;          /* first appearance of auto-on mod (not REQUIRES_ACK) */
            }
        }
        for (uint32_t i = 0; i < c->mod_count; i++) {
            Mod *old = &c->mods[i];
            if (old->enabled || ml_strcmp(old->path, nm->path)) continue;
            if (old->fnv == nm->fnv) {
                preserve_sub_vals(old, nm);
            }
            if (old->kind == KIND_V2 && nm->kind == KIND_V2 && old->addr &&
                old->map_size >= nm->code_size + nm->extra_size) {
                nm->addr = old->addr;
                nm->map_size = old->map_size;
            }
        }
        ml_memcpy(&keep[keep_n++], nm, sizeof(Mod));
    }
    if (!fsys_ok) {
        /* Preserve already-known disabled SD mods during transient InfraFsys busy windows. */
        for (uint32_t i = 0; i < c->mod_count && keep_n < MAX_MODS; i++) {
            Mod *old = &c->mods[i];
            if (old->enabled || !(old->path[0] && old->path[1] == ':')) continue;
            int seen = 0;
            for (uint32_t k = 0; k < keep_n; k++)
                if (!ml_strcmp(keep[k].path, old->path)) { seen = 1; break; }
            if (!seen) ml_memcpy(&keep[keep_n++], old, sizeof(Mod));
        }
    }
    /* Sort by display name for a stable menu order. */
    for (uint32_t i = 1; i < keep_n; i++)
        for (uint32_t k = i; k > 0 && ml_strcmp(keep[k - 1].name, keep[k].name) > 0; k--) {
            ml_memcpy(&c->tmp, &keep[k], sizeof(Mod));
            ml_memcpy(&keep[k], &keep[k - 1], sizeof(Mod));
            ml_memcpy(&keep[k - 1], &c->tmp, sizeof(Mod));
        }
    for (uint32_t i = 0; i < keep_n; i++) ml_memcpy(&c->mods[i], &keep[i], sizeof(Mod));
    c->mod_count = keep_n;
}

static int is_action(const Mod *m) { return m->kind == KIND_V2 && (m->flags & SMOD_V2_FLAG_ACTION); }
static int has_submenu(const Mod *m) {
    return m->kind == KIND_V2 && (m->flags & SMOD_V2_FLAG_SUBMENU) && m->sub_count > 0u;
}
static int is_radio_submenu(const Mod *m) {
    return has_submenu(m) && (m->sub_flags & SMOD_SUBMENU_FLAG_RADIO) && m->sub_radio_count >= 2u;
}
static uint32_t radio_toggle_count(const Mod *m) {
    uint32_t n = 0u;
    for (uint32_t i = 0; i < m->sub_count; i++)
        if (m->sub_items[i].reserved[0] == SMOD_SUBMENU_ITEM_TOGGLE) n++;
    return n;
}
static uint32_t sub_cfg_len(const Mod *m) {
    return is_radio_submenu(m) ? (1u + radio_toggle_count(m)) : (uint32_t)m->sub_count;
}
static const char *radio_opt_name(const Mod *m, uint32_t r) {
    for (uint32_t i = 0; i < m->sub_count; i++) {
        const SmodSubmenuItem *it = &m->sub_items[i];
        if (it->reserved[0] != 0u) continue;
        if (r < it->opt_count) return it->opts[r];
        r -= it->opt_count;
    }
    return "";
}
static const SmodSubmenuItem *radio_toggle_item(const Mod *m, uint32_t t) {
    uint32_t seen = 0u;
    for (uint32_t i = 0; i < m->sub_count; i++) {
        if (m->sub_items[i].reserved[0] != SMOD_SUBMENU_ITEM_TOGGLE) continue;
        if (seen == t) return &m->sub_items[i];
        seen++;
    }
    return 0;
}
static void preserve_sub_vals(const Mod *old, Mod *nm) {
    if (!nm->sub_count) return;
    if (is_radio_submenu(nm)) {
        if (!is_radio_submenu(old)) return;
        if (old->sub_vals[0] < nm->sub_radio_count) nm->sub_vals[0] = old->sub_vals[0];
        uint32_t tc = radio_toggle_count(nm);
        if (tc == radio_toggle_count(old)) {
            for (uint32_t t = 0; t < tc; t++) {
                const SmodSubmenuItem *it = radio_toggle_item(nm, t);
                if (it && old->sub_vals[1u + t] < it->opt_count) nm->sub_vals[1u + t] = old->sub_vals[1u + t];
            }
        }
        return;
    }
    if (!is_radio_submenu(old) && old->sub_count == nm->sub_count) {
        for (uint32_t k = 0; k < nm->sub_count; k++)
            if (old->sub_vals[k] < nm->sub_items[k].opt_count) nm->sub_vals[k] = old->sub_vals[k];
    }
}

/* ---------------- menu tree ---------------- */
static void rebuild_view(Ctx *c) {
    c->folder_count = 0;
    for (uint32_t i = 0; i < c->mod_count; i++) {
        const char *f = c->mods[i].folder;
        if (!f[0]) continue;
        int seen = 0;
        for (uint32_t k = 0; k < c->folder_count; k++)
            if (!ml_strcmp(c->folder_names[k], f)) seen = 1;
        if (!seen && c->folder_count < MAX_FOLDERS)
            ml_memcpy(c->folder_names[c->folder_count++], f, 24u);
    }
    if (c->in_folder > c->folder_count) c->in_folder = 0;
    uint32_t n = 0;
    if (!c->in_folder) {
        for (uint32_t i = 0; i < c->mod_count && n < MAX_MODS; i++)
            if (!c->mods[i].folder[0]) c->view_map[n++] = (int16_t)i;
        for (uint32_t f = 0; f < c->folder_count && n < MAX_MODS; f++)
            if (!eq_ci(c->folder_names[f], "Dev")) c->view_map[n++] = (int16_t)(-(int16_t)(f + 2u));
        for (uint32_t f = 0; f < c->folder_count && n < MAX_MODS; f++)
            if (eq_ci(c->folder_names[f], "Dev")) c->view_map[n++] = (int16_t)(-(int16_t)(f + 2u));
    } else {
        const char *fname = c->folder_names[c->in_folder - 1u];
        c->view_map[n++] = -1;   /* < Back */
        for (uint32_t i = 0; i < c->mod_count && n < MAX_MODS; i++)
            if (!ml_strcmp(c->mods[i].folder, fname)) c->view_map[n++] = (int16_t)i;
    }
    c->view_count = n;
}

static void build_tree(Ctx *c) {
    uint32_t n_items;
    if (c->sub_mod >= 0 && (uint32_t)c->sub_mod < c->mod_count && has_submenu(&c->mods[c->sub_mod])) {
        const Mod *sm = &c->mods[c->sub_mod];
        n_items = is_radio_submenu(sm)
            ? (1u + (uint32_t)sm->sub_radio_count + radio_toggle_count(sm))
            : (2u + (uint32_t)sm->sub_count);
    } else {
        c->sub_mod = -1;
        n_items = c->view_count ? c->view_count : 1u;
    }
    uint32_t n_pages = (n_items + 5u) / 6u;
    if (!n_pages) n_pages = 1u;
    if (n_pages > MAX_PAGES) n_pages = MAX_PAGES;
    c->page_count = n_pages;
    for (uint32_t i = 0; i < n_items && i < MAX_MODS; i++) {
        uint32_t pg_idx = i / 6u;
        if (pg_idx >= MAX_PAGES) break;
        uint32_t pos1 = i - pg_idx * 6u + 1u;
        Node *it = &c->items[i];
        it->vtable = c->vtable;
        it->children = c->opt_ptrs;
        it->child_count = 2;
        it->parent = &c->pages[pg_idx];
        it->layer_depth = 4;
        it->selected_idx = 1;
        it->s1c = it->s20 = pos1;
        it->s24 = 1;
        c->item_ptrs[i] = it;
    }
    for (uint32_t o = 0; o < 2u; o++) {
        Node *op = &c->opts[o];
        op->vtable = c->vtable;
        op->children = 0;
        op->child_count = 0;
        op->parent = &c->items[0];
        op->selected_idx = -1;
        op->s1c = op->s20 = o + 1u;
        op->s24 = o ? 1u : 2u;
        c->opt_ptrs[o] = op;
    }
    for (uint32_t p = 0; p < n_pages; p++) {
        uint32_t start = p * 6u, rem = n_items - start;
        Node *pg = &c->pages[p];
        pg->vtable = c->vtable;
        pg->children = &c->item_ptrs[start];
        pg->child_count = (int32_t)(rem > 6u ? 6u : rem);
        pg->parent = &c->tab_node;
        pg->layer_depth = 3;
        pg->selected_idx = 1;
        pg->s1c = pg->s20 = p + 1u;
        pg->s24 = 1;
        c->page_ptrs[p] = pg;
    }
    c->tab_node.vtable = c->vtable;
    c->tab_node.children = c->page_ptrs;
    c->tab_node.child_count = (int32_t)n_pages;
    c->tab_node.layer_depth = 2;
    c->tab_node.selected_idx = 1;
    c->tab_node.s1c = c->tab_node.s20 = 7;
    c->tab_node.s24 = 1;
}

static void toggle(Mod *m);
static void toggle_arg(Mod *m, int on_arg);
static int process_reload(Ctx *c);
static uint32_t bus_cleanup_owner(uint32_t owner);
static void bus_ui_drain_run(void);

static int sd_disabled(Ctx *c) {
    int fd = ml_open(MLV2_SD_DISABLED, ML_O_RDONLY);
    if (fd < 0) return 0;
    ml_close(fd);
    for (uint32_t i = 0; i < c->mod_count; i++) {
        Mod *m = &c->mods[i];
        if (m->enabled) toggle(m);
    }
    return 1;
}

static void sd_acknowledge_stop(const Ctx *c) {
    for (uint32_t i = 0; i < c->mod_count; i++)
        if (c->mods[i].enabled) return;
    int fd = ml_open(MLV2_SD_STOPPED, ML_O_WR_CREAT_APP);
    if (fd >= 0) ml_close(fd);
}

static uint32_t core_before_set_root(uint32_t menu, uint32_t root_addr) {
    if (!menu && !root_addr) {
        Ctx *c = ctx_get();
        if (!c || sd_disabled(c)) return 0;
        rescan(c);
        for (uint32_t i = 0; i < c->mod_count; i++) {
            Mod *m = &c->mods[i];
            if (m->present != 3) continue;
            m->present = 1;
            if (!m->enabled && !m->invalid) {
                toggle_arg(m, is_action(m) ? 2 : 1);
                ml_log("auto_on", m->enabled ? m->addr : 0u);
            }
        }
        return 0;
    }
    Node *root = (Node *)root_addr;
    if (!root || root_addr < 0x00100000u || (root->child_count != 6 && root->child_count != 7)) return root_addr;
    if (!root->vtable || (uint32_t)root->vtable < 0x00100000u || !root->children ||
        (uint32_t)root->children < 0x00100000u) return root_addr;
    Ctx *c = ctx_get();
    if (!c) return root_addr;
    if (sd_disabled(c)) {
        if (root == c->orig_root && root->children == c->root_children && c->original_children) {
            root->children = c->original_children;
            root->child_count = c->original_child_count;
        }
        if (root->children != c->root_children) sd_acknowledge_stop(c);
        return root_addr;
    }
    if (!c->vtable_ready) {
        for (uint32_t i = 0; i < 65u; i++) c->vtable[i] = root->vtable[i];
        c->vtable_ready = 1;
        vtable_bind(c);
    }
    process_reload(c);
    c->in_folder = 0;
    rescan(c);
    rebuild_view(c);
    for (uint32_t i = 0; i < c->mod_count; i++) {
        Mod *m = &c->mods[i];
        if (m->present != 3) continue;
        m->present = 1;
        if (!m->enabled && !m->invalid) {
            toggle_arg(m, is_action(m) ? 2 : 1);
            ml_log("auto_on", m->enabled ? m->addr : 0u);
        }
    }
    c->sub_mod = -1;
    build_tree(c);
    if (root->children != c->root_children) {
        c->orig_root = root;
        c->original_children = root->children;
        c->original_child_count = root->child_count;
        for (uint32_t i = 0; i < 6u; i++) c->root_children[i] = root->children[i];
        c->orig_tab5 = (Node *)root->children[5];
        root->children = c->root_children;
    }
    c->tab_node.parent = root;
    c->root_children[6] = &c->tab_node;
    root->child_count = 7;
    bus_ui_drain_run();
    return root_addr;
}

static const char *state_text(const Mod *m) {
    if (m->invalid || (m->enabled && !m->present)) return "ERR";
    if (is_action(m)) {
        if (m->enabled && !m->off_off && m->addr && m->extra_size >= 20u) {
            const volatile uint32_t *st = (const volatile uint32_t *)(m->addr + m->code_size);
            if (st[0] == 0x46534c31u && ((const volatile char *)(st + 1))[0])
                return (const char *)(m->addr + m->code_size + 4u);
        }
        return (m->enabled && m->off_off) ? (m->stale ? "Active*" : "Active") : "";
    }
    if (m->enabled) return m->stale ? "ON*" : "ON";
    return "OFF";
}

static const char *state_text_top(const Mod *m) {
    if (is_radio_submenu(m) && !m->invalid && (!m->enabled || m->present)) {
        if (m->enabled) {
            const char *cur = radio_opt_name(m, m->sub_vals[0]);
            if (cur[0]) return cur;
            return m->stale ? "ON* >" : "ON >";
        }
        return "OFF >";
    }
    if (has_submenu(m) && !m->invalid && (!m->enabled || m->present)) {
        if (m->enabled) return m->stale ? "ON* >" : "ON >";
        return "OFF >";
    }
    return state_text(m);
}

/* Post the MENU key to the firmware event manager, as MenuTouchFull does for KEY_MENU (E0520):
 * operator new(16), event constructor (id, type 4, 1), push. ILCE-6400 reference addresses in
 * libObj.so, moved by the live libObj.so base. Returns 1 when the event was queued. */
#ifdef MLV2_TARGET_ILCE6400A
#define REF_EVMGR_SLOT   0x07319874u
#define REF_OP_NEW       0x060bd48cu
#define REF_EV_CTOR      0x060bc938u
#define REF_EVMGR_PUSH   0x067f8c49u
#elif defined(MLV2_TARGET_A6100)
#define REF_EVMGR_DIRECT (REF_LIBOBJ_BASE + 0x1425c70u)
#define REF_OP_NEW       (REF_LIBOBJ_BASE + 0x000fd974u)
#define REF_EV_CTOR      (REF_LIBOBJ_BASE + 0x00840f7du)
#define REF_EVMGR_PUSH   (REF_LIBOBJ_BASE + 0x00842529u)
#elif defined(MLV2_TARGET_A7C)
#define REF_EVMGR_DIRECT (REF_LIBOBJ_BASE + 0x1488ea0u)
#define REF_OP_NEW       (REF_LIBOBJ_BASE + 0x001084d0u)
#define REF_EV_CTOR      (REF_LIBOBJ_BASE + 0x00898b11u)
#define REF_EVMGR_PUSH   (REF_LIBOBJ_BASE + 0x0089a0bdu)
#elif defined(MLV2_TARGET_A7C_203)
/* libObj.so a05b335e... (FW 2.03, E0828, a7c_layout.py FW203_LIBOBJ_EVENTS): g_pEvtMgr .bss,
 * _Znwj ARM PLT entry, Event::Event Thumb, EventManager::push Thumb. */
#define REF_EVMGR_DIRECT (REF_LIBOBJ_BASE + 0x148d210u)
#define REF_OP_NEW       (REF_LIBOBJ_BASE + 0x00108c40u)
#define REF_EV_CTOR      (REF_LIBOBJ_BASE + 0x008a02e9u)
#define REF_EVMGR_PUSH   (REF_LIBOBJ_BASE + 0x008a1895u)
#elif defined(MLV2_TARGET_ILCE7M3)
/* libObj.so 1117453a... (4.04): g_pEvtMgr .bss, _Znwj ARM PLT entry, Event::Event, EventManager::push. */
#define REF_EVMGR_DIRECT (REF_LIBOBJ_BASE + 0x13288b8u)
#define REF_OP_NEW       (REF_LIBOBJ_BASE + 0x00100a54u)
#define REF_EV_CTOR      (REF_LIBOBJ_BASE + 0x008629ddu)
#define REF_EVMGR_PUSH   (REF_LIBOBJ_BASE + 0x00863f89u)
#elif defined(MLV2_TARGET_ILCE7RM3A)
/* libObj.so f1351204... (ILCE-7RM3A, E2768): g_pEvtMgr .bss, _Znwj ARM PLT entry, Event::Event, EventManager::push. */
#define REF_EVMGR_DIRECT (REF_LIBOBJ_BASE + 0x12d4be0u)
#define REF_OP_NEW       (REF_LIBOBJ_BASE + 0x000fd25cu)
#define REF_EV_CTOR      (REF_LIBOBJ_BASE + 0x0082d09du)
#define REF_EVMGR_PUSH   (REF_LIBOBJ_BASE + 0x0082e649u)
#elif defined(MLV2_TARGET_ZVE10)
/* libObj.so bc0deb2f... (ZV-E10 2.02, E2770): g_pEvtMgr .bss, _Znwj ARM PLT entry, Event::Event, EventManager::push. */
#define REF_EVMGR_DIRECT (REF_LIBOBJ_BASE + 0x1492098u)
#define REF_OP_NEW       (REF_LIBOBJ_BASE + 0x00108e0cu)
#define REF_EV_CTOR      (REF_LIBOBJ_BASE + 0x008a01e9u)
#define REF_EVMGR_PUSH   (REF_LIBOBJ_BASE + 0x008a1795u)
#elif defined(MLV2_TARGET_ILCE7RM4A)
/* libObj.so a73444c6... (ILCE-7RM4A 1.13, E0828): g_pEvtMgr .bss, _Znwj ARM PLT entry, Event::Event, EventManager::push. */
#define REF_EVMGR_DIRECT (REF_LIBOBJ_BASE + 0x1471148u)
#define REF_OP_NEW       (REF_LIBOBJ_BASE + 0x00109cb0u)
#define REF_EV_CTOR      (REF_LIBOBJ_BASE + 0x008acc2du)
#define REF_EVMGR_PUSH   (REF_LIBOBJ_BASE + 0x008ae1d9u)
#else
#define REF_EVMGR_SLOT       0x07089984u
#define REF_OP_NEW           0x05e15974u
#define REF_EV_CTOR          0x05e14e20u
#define REF_EVMGR_PUSH       0x05e18d5du
/* ILCE-6400 2.00 retail 8.2.5.7 (oril_b8 == 0x644d3380, libObj.so 60ffd2b0...):
 * g_pEvtMgr .bss, _Znwj ARM PLT, Event::Event Thumb, EventManager::push Thumb. */
#define REF_EVMGR_DIRECT_8257 (REF_LIBOBJ_BASE + 0x1424d70u)
#define REF_OP_NEW_8257       (REF_LIBOBJ_BASE + 0x000fd974u)
#define REF_EV_CTOR_8257      (REF_LIBOBJ_BASE + 0x00840fedu)
#define REF_EVMGR_PUSH_8257   (REF_LIBOBJ_BASE + 0x00842599u)
#define ORIL_B8_A6400_8260    0x644f1000u
#define ORIL_B8_A6400_8257    0x644d3380u
#endif
#if defined(MLV2_TARGET_ILCE7M3)
#define KEY_MENU_EVENT   0x15010112u  /* KEY_TACT_MENU 0x1ab -> base 0x15010110 + 2 (0x15010102 is KEY_TACT_DELETE) */
#elif defined(MLV2_TARGET_A7C_203)
#define KEY_MENU_EVENT   0x150100f2u  /* KEY_TACT_MENU 0x1ab -> base 0x150100f0 + 2 */
#else
#define KEY_MENU_EVENT   0x15010102u
#endif
static int push_event_raw(Ctx *c, uint32_t event_id, uint8_t type, uint8_t flag) {
    if (!core_libobj_ok) return 0;
    uint32_t b = core_libobj_bias;
    uint32_t op_new = REF_OP_NEW;
    uint32_t ev_ctor = REF_EV_CTOR;
    uint32_t evmgr_push = REF_EVMGR_PUSH;
#if defined(MLV2_TARGET_A6100) || defined(MLV2_TARGET_A7C) || defined(MLV2_TARGET_A7C_203) || \
    defined(MLV2_TARGET_ILCE7M3) || defined(MLV2_TARGET_ILCE7RM3A) || defined(MLV2_TARGET_ZVE10) || \
    defined(MLV2_TARGET_ILCE7RM4A)
    (void)c;
    uint32_t mgr = *(volatile uint32_t *)(REF_EVMGR_DIRECT + b);
#elif defined(MLV2_TARGET_ILCE6400A)
    (void)c;
    uint32_t slot = *(volatile uint32_t *)(REF_EVMGR_SLOT + b);
    uint32_t mgr = slot ? *(volatile uint32_t *)slot : 0u;
#else
    uint32_t mgr = 0u;
    if (read_oril_id(c)) {
        if (c->oril_b8 == ORIL_B8_A6400_8257) {
            mgr = *(volatile uint32_t *)(REF_EVMGR_DIRECT_8257 + b);
            op_new = REF_OP_NEW_8257;
            ev_ctor = REF_EV_CTOR_8257;
            evmgr_push = REF_EVMGR_PUSH_8257;
        } else if (c->oril_b8 == ORIL_B8_A6400_8260) {
            uint32_t slot = *(volatile uint32_t *)(REF_EVMGR_SLOT + b);
            mgr = slot ? *(volatile uint32_t *)slot : 0u;
        } else {
            return 0;
        }
    } else {
        uint32_t slot = *(volatile uint32_t *)(REF_EVMGR_SLOT + b);
        mgr = slot ? *(volatile uint32_t *)slot : 0u;
    }
#endif
    if (!mgr) return 0;
    void *ev = ((void *(*)(uint32_t))(op_new + b))(16u);
    if (!ev) return 0;
    ((void (*)(void *, uint32_t, uint8_t, uint8_t))(ev_ctor + b))(ev, event_id, type, flag);
    ((void (*)(uint32_t, void *, uint32_t))(evmgr_push + b))(mgr, ev, 1u);
    return 1;
}

static int post_menu_key(Ctx *c) {
    return push_event_raw(c, KEY_MENU_EVENT, 4u, 1u);
}

static int is_excl_folder(const char *f);

static void refresh_rows(Ctx *c, uint32_t menu, int clear_unused) {
    if (!menu || *(volatile uint32_t *)(menu + MLV2_MENU_TAB) != 7u) return;
    typedef void (*set_text_t)(void *, const char *);
    set_text_t set_text = (set_text_t)VIEW(MLV2_SET_TEXT);
    uint32_t page = *(volatile uint32_t *)(menu + MLV2_MENU_PAGE);
    if (!page) page = 1;
    uint32_t base = (page - 1u) * 6u;
    if (c->sub_mod >= 0 && (uint32_t)c->sub_mod < c->mod_count && has_submenu(&c->mods[c->sub_mod])) {
        const Mod *m = &c->mods[c->sub_mod];
        if (is_radio_submenu(m)) {
            uint32_t tc = radio_toggle_count(m);
            uint32_t total = 1u + (uint32_t)m->sub_radio_count + tc;
            set_text((void *)(menu + MLV2_MENU_TITLE), m->name);
            for (uint32_t r = 0; r < 6u; r++) {
                uint32_t btn = menu + MLV2_MENU_ROWS + r * MLV2_MENU_ROW_STRIDE, idx = base + r;
                if (idx < total) {
                    if (idx == 0u) {
                        set_text((void *)(btn + MLV2_ROW_LABEL), "< Back");
                        set_text((void *)(btn + MLV2_ROW_VALUE), "");
                    } else if (idx <= (uint32_t)m->sub_radio_count) {
                        uint32_t ri = idx - 1u;
                        const char *val = (ri == 0u)
                            ? (!m->enabled ? "ON" : "")
                            : ((m->enabled && m->sub_vals[0] == ri) ? (m->stale ? "ON*" : "ON") : "");
                        set_text((void *)(btn + MLV2_ROW_LABEL), radio_opt_name(m, ri));
                        set_text((void *)(btn + MLV2_ROW_VALUE), val);
                    } else {
                        uint32_t t = idx - 1u - (uint32_t)m->sub_radio_count;
                        const SmodSubmenuItem *it = radio_toggle_item(m, t);
                        if (it) {
                            uint8_t v = m->sub_vals[1u + t] < it->opt_count ? m->sub_vals[1u + t] : 0u;
                            set_text((void *)(btn + MLV2_ROW_LABEL), it->label);
                            set_text((void *)(btn + MLV2_ROW_VALUE), it->opts[v]);
                        }
                    }
                } else if (clear_unused) {
                    set_text((void *)(btn + MLV2_ROW_LABEL), "");
                    set_text((void *)(btn + MLV2_ROW_VALUE), "");
                }
            }
            return;
        }
        uint32_t total = 2u + (uint32_t)m->sub_count;
        set_text((void *)(menu + MLV2_MENU_TITLE), m->name);
        for (uint32_t r = 0; r < 6u; r++) {
            uint32_t btn = menu + MLV2_MENU_ROWS + r * MLV2_MENU_ROW_STRIDE, idx = base + r;
            if (idx < total) {
                if (idx == 0u) {
                    set_text((void *)(btn + MLV2_ROW_LABEL), "< Back");
                    set_text((void *)(btn + MLV2_ROW_VALUE), "");
                } else if (idx == 1u) {
                    set_text((void *)(btn + MLV2_ROW_LABEL), "Mod Status");
                    set_text((void *)(btn + MLV2_ROW_VALUE), state_text(m));
                } else {
                    uint32_t s = idx - 2u;
                    uint8_t v = m->sub_vals[s] < m->sub_items[s].opt_count ? m->sub_vals[s] : 0u;
                    set_text((void *)(btn + MLV2_ROW_LABEL), m->sub_items[s].label);
                    set_text((void *)(btn + MLV2_ROW_VALUE), m->sub_items[s].opts[v]);
                }
            } else if (clear_unused) {
                set_text((void *)(btn + MLV2_ROW_LABEL), "");
                set_text((void *)(btn + MLV2_ROW_VALUE), "");
            }
        }
        return;
    }
    set_text((void *)(menu + MLV2_MENU_TITLE), c->in_folder ? c->folder_names[c->in_folder - 1u] : "Mods");
    for (uint32_t r = 0; r < 6u; r++) {
        uint32_t btn = menu + MLV2_MENU_ROWS + r * MLV2_MENU_ROW_STRIDE, idx = base + r;
        if (idx < c->view_count) {
            int16_t v = c->view_map[idx];
            if (v == -1) {
                set_text((void *)(btn + MLV2_ROW_LABEL), "< Back");
                set_text((void *)(btn + MLV2_ROW_VALUE), "");
            } else if (v <= -2) {
                const char *fname = c->folder_names[(uint32_t)(-v - 2)];
                const char *val = ">";
                if (is_excl_folder(fname)) {
                    for (uint32_t i = 0; i < c->mod_count; i++)
                        if (c->mods[i].enabled && !ml_strcmp(c->mods[i].folder, fname)) { val = c->mods[i].name; break; }
                }
                set_text((void *)(btn + MLV2_ROW_LABEL), fname);
                set_text((void *)(btn + MLV2_ROW_VALUE), val);
            } else {
                set_text((void *)(btn + MLV2_ROW_LABEL), c->mods[v].name);
                set_text((void *)(btn + MLV2_ROW_VALUE), state_text_top(&c->mods[v]));
            }
        } else if (!r && !c->view_count) {
            set_text((void *)(btn + MLV2_ROW_LABEL), "No mods found");
            set_text((void *)(btn + MLV2_ROW_VALUE), "");
        } else if (clear_unused) {
            set_text((void *)(btn + MLV2_ROW_LABEL), "");
            set_text((void *)(btn + MLV2_ROW_VALUE), "");
        }
    }
}

static void core_after_refresh(uint32_t menu) {
    Ctx *c = ctx_get();
    if (!c) return;
    if (sd_disabled(c)) return;
    process_reload(c);   /* in place: a new file name waits for the next root setup */
    bus_ui_drain_run();
    c->last_menu = menu;
    if (c->orig_root && c->orig_root->children == c->root_children) {
        c->root_children[6] = &c->tab_node;
        c->orig_root->child_count = 7;
    }
    if (!menu || *(volatile uint32_t *)(menu + MLV2_MENU_TAB) != 7u) {
        MlUiApi *api = ui_api_get();
        if (api) {
            api->on_mods_tab = 0u;
            api->menu_ptr = menu;
            ui_api_sync(c);
        }
        if (c->sub_mod >= 0) {
            c->sub_mod = -1;
            build_tree(c);
        }
        return;
    }
    refresh_rows(c, menu, 0);
    {
        MlUiApi *api = ui_api_get();
        if (api) {
            api->menu_ptr = menu;
            ui_api_sync(c);
            api->on_mods_tab = 1u;
            api->enter_seq++;
        }
    }
}

/* ---------------- loading and toggling ---------------- */
static void hook_bytes(const Mod *m, const Hook *hk, uint8_t *bytes) {
    ml_memcpy(bytes, hk->patch, SMOD_MAX_PATCH);
    if (m->kind == KIND_V2 && hk->fixup != SMOD_V2_NO_FIXUP) {
        uint32_t entry;
        ml_memcpy(&entry, bytes + hk->fixup, 4);
        entry += m->addr;
        ml_memcpy(bytes + hk->fixup, &entry, 4);
    }
}

/* Write executable hook bytes in reverse order using aligned 32-bit/16-bit stores so
 * the jump-target literal word lands before the leading branch instruction. */
static void patch_code_words(uint32_t addr, const uint8_t *src, uint32_t len) {
    if (!len) return;
    if ((addr & 1u) || (len & 1u)) {
        ml_memcpy((void *)addr, src, len);
        ml_flush_all(addr, addr + len);
        return;
    }
    uint32_t off = len;
    if ((addr + off) & 2u) {
        off -= 2u;
        uint16_t hw;
        ml_memcpy(&hw, src + off, 2u);
        *(volatile uint16_t *)(addr + off) = hw;
    }
    uint32_t head_end = (addr & 2u) ? 2u : 4u;
    if (head_end > off) head_end = off;
    while (off > head_end) {
        off -= 4u;
        uint32_t w;
        ml_memcpy(&w, src + off, 4u);
        *(volatile uint32_t *)(addr + off) = w;
    }
    __asm__ volatile("dsb" ::: "memory");
    if (head_end == 2u) {
        uint16_t hw;
        ml_memcpy(&hw, src, 2u);
        *(volatile uint16_t *)addr = hw;
    } else if (head_end == 4u) {
        uint32_t w;
        ml_memcpy(&w, src, 4u);
        *(volatile uint32_t *)addr = w;
    }
    __asm__ volatile("dsb" ::: "memory");
    ml_flush_all(addr, addr + len);
}

static int hooks_revert(Mod *m, uint32_t upto) {
    int failed = 0;
    for (uint32_t h = upto; h-- > 0; ) {
        Hook *hk = &m->hooks[h];
        if (!maps_vma_present(hk->target, hk->size)) {
            failed = 1;
            continue;
        }
        void *target = (void *)hk->target;
        if (!ml_memcmp(target, hk->orig, hk->size)) continue;
        uint8_t bytes[SMOD_MAX_PATCH];
        hook_bytes(m, hk, bytes);
        if (ml_memcmp(target, bytes, hk->size) || ml_make_rwx(hk->target, hk->size) < 0) {
            failed = 1;
            continue;
        }
        patch_code_words(hk->target, hk->orig, hk->size);
        if (ml_memcmp(target, hk->orig, hk->size)) failed = 1;
    }
    return failed;
}

static void call_entry(uint32_t addr, int arg) { ((void (*)(int))(addr | 1u))(arg); }

static int load_code(Mod *m) {
    uint32_t dst = m->addr, need = m->code_size + m->extra_size;
    int freshly_mapped = 0;
    if (m->kind == KIND_V2 && (!dst || m->map_size < need)) {
        dst = ml_mmap_rwx(need);
        if (!dst) return 4;
        m->addr = dst;
        m->map_size = (need + 0xfffu) & ~0xfffu;   /* old mappings are never unmapped */
        freshly_mapped = 1;
    } else if (m->kind == KIND_V1 && ml_make_rwx(dst, m->code_size) < 0) {
        return 4;
    }
    int rc = 0;
    MlFile mf;
    if (!mlf_open(&mf, m->path)) { rc = 3; goto fail; }
    mlf_seek(&mf, m->data_off);
    int n = mlf_read(&mf, (void *)dst, m->code_size);
    if (m->kind == KIND_V1 && (m->flags & SMOD_V1_FLAG_STATE_INIT)) {
        if (mlf_read(&mf, (void *)m->state_addr, m->extra_size) != (int)m->extra_size) n = -1;
    } else if (m->kind == KIND_V1 && m->state_addr && m->extra_size) {
        ml_memset((void *)m->state_addr, 0, m->extra_size);
    } else if (m->kind == KIND_V2 && m->extra_size) {
        ml_memset((void *)(dst + m->code_size), 0, m->extra_size);
    }
    mlf_close(&mf);
    if (n != (int)m->code_size) { rc = 5; goto fail; }
    if (ml_fnv1a((const uint8_t *)dst, m->code_size) != m->fnv) { rc = 6; goto fail; }
    if (m->kind == KIND_V2 && (m->flags & SMOD_V2_FLAG_RELOC)) {
        SmodRelocLib libs[SMOD_RELOC_MAX_LIBS];
        uint32_t bias[SMOD_RELOC_MAX_LIBS];
        if (!mlf_open(&mf, m->path)) { rc = 3; goto fail; }
        mlf_seek(&mf, m->data_off + m->code_size);
        uint32_t nlib = 0;
        int nrel = reloc_apply(&mf, m->code_size, (uint8_t *)dst, libs, bias, &nlib);
        mlf_close(&mf);
        if (nrel < 0) { rc = 8; goto fail; }
    }
    if (m->kind == KIND_V2 && m->has_target) {
        int trc = targets_apply_words(m, (uint8_t *)dst);
        if (trc) { rc = trc; goto fail; }
    }
    ml_flush_all(dst, dst + m->code_size);
    return 0;
fail:
    if (freshly_mapped) {
        ml_munmap(m->addr, m->map_size);
        m->addr = 0;
        m->map_size = 0;
    }
    return rc;
}

static void sync_sub_config(const Mod *m) {
    uint32_t n = sub_cfg_len(m);
    if (m->kind != KIND_V2 || !n || !m->addr) return;
    uint8_t *dst = (uint8_t *)(m->addr + m->code_size + m->sub_bss_off);
    for (uint32_t i = 0; i < n; i++) dst[i] = m->sub_vals[i];
    ml_flush_all((uint32_t)dst, (uint32_t)dst + n);
}

/* Opt-in thread-frozen hook installer (activated only when MLV2_FREEZE_HOOKS_FLAG exists).
 * Uses raw SYS_clone(SIGCHLD) + raw ptrace syscalls (zero libc, zero malloc locks), skipping
 * at most one kernel-resident psm_dig_level_m thread with utime <= 256 (E0828 / E0902). */
static inline int ml_sc4(int n, int a, int b, int c, int d) {
    register int r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c, r3 __asm__("r3") = d;
    register int r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r7) : "memory");
    return r0;
}
static inline int ml_sc5(int n, int a, int b, int c, int d, int e) {
    register int r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c, r3 __asm__("r3") = d, r4 __asm__("r4") = e;
    register int r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r7) : "memory");
    return r0;
}
static void ml_append_u32(char *dst, uint32_t *pos, uint32_t cap, uint32_t v) {
    char tmp[12];
    uint32_t n = 0;
    if (!v) { tmp[n++] = '0'; }
    while (v && n < sizeof(tmp)) {
        uint32_t q = 0;
        while (v >= 10u) { v -= 10u; q++; __asm__("" : "+r"(v), "+r"(q)); }
        tmp[n++] = (char)('0' + v);
        v = q;
    }
    while (n && *pos + 1u < cap) dst[(*pos)++] = tmp[--n];
    if (*pos < cap) dst[*pos] = 0;
}
static void ml_append_str(char *dst, uint32_t *pos, uint32_t cap, const char *s) {
    while (*s && *pos + 1u < cap) dst[(*pos)++] = *s++;
    if (*pos < cap) dst[*pos] = 0;
}
static int ml_is_skip_thread(const char *proc_dir, const char *tid_str) {
    char path[96], buf[256];
    uint32_t p = 0;
    ml_append_str(path, &p, sizeof(path), proc_dir);
    ml_append_str(path, &p, sizeof(path), "/task/");
    ml_append_str(path, &p, sizeof(path), tid_str);
    ml_append_str(path, &p, sizeof(path), "/comm");
    int fd = ml_open(path, ML_O_RDONLY);
    if (fd < 0) return 0;
    int n = ml_read(fd, buf, 63u);
    ml_close(fd);
    if (n <= 0) return 0;
    while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r')) n--;
    buf[n] = 0;
    if (ml_strcmp(buf, "psm_dig_level_m") != 0) return 0;
    p = 0;
    ml_append_str(path, &p, sizeof(path), proc_dir);
    ml_append_str(path, &p, sizeof(path), "/task/");
    ml_append_str(path, &p, sizeof(path), tid_str);
    ml_append_str(path, &p, sizeof(path), "/stat");
    fd = ml_open(path, ML_O_RDONLY);
    if (fd < 0) return -1;
    n = ml_read(fd, buf, sizeof(buf) - 1u);
    ml_close(fd);
    if (n <= 0) return -1;
    buf[n] = 0;
    int rp = -1;
    for (int i = 0; i < n; i++) if (buf[i] == ')') rp = i;
    if (rp < 0) return -1;
    const char *q = buf + rp;
    for (int field = 2; field < 14; field++) {
        while (*++q == ' ') {}
        if (!*q) return -1;
        if (field < 13) while (q[1] && q[1] != ' ') q++;
    }
    uint32_t utime = 0;
    int digits = 0;
    while (*q >= '0' && *q <= '9') {
        utime = (utime << 3) + (utime << 1) + (uint32_t)(*q++ - '0');
        digits = 1;
    }
    if (!digits || (*q && *q != ' ')) return -1;
    return utime <= 256u ? 1 : -1;
}
static int ml_enum_tids(const char *proc_dir, int *out, uint32_t max_n, uint32_t *count_out) {
    char tdir[64];
    uint32_t p = 0, n = 0, skipped = 0;
    uint8_t dbuf[512];
    ml_append_str(tdir, &p, sizeof(tdir), proc_dir);
    ml_append_str(tdir, &p, sizeof(tdir), "/task");
    int dfd = ml_open(tdir, ML_O_RDONLY | ML_O_DIRECTORY);
    if (dfd < 0) return -90;
    int rd;
    while ((rd = ml_getdents64(dfd, dbuf, sizeof(dbuf))) > 0) {
        for (int pos = 0; pos + 20 <= rd; ) {
            struct dirent64 *d = (struct dirent64 *)(dbuf + pos);
            if (d->reclen < 20u || pos + (int)d->reclen > rd) break;
            d->name[d->reclen - 20u] = 0;
            pos += d->reclen;
            if (d->name[0] < '1' || d->name[0] > '9') continue;
            int tid = 0, ok = 1;
            for (const char *s = d->name; *s; s++) {
                if (*s < '0' || *s > '9') { ok = 0; break; }
                tid = (tid << 3) + (tid << 1) + (int)(*s - '0');
            }
            if (!ok || tid <= 0) continue;
            int kr = ml_is_skip_thread(proc_dir, d->name);
            if (kr < 0 || (kr > 0 && skipped)) { ml_close(dfd); return -96; }
            if (kr > 0) { skipped++; continue; }
            if (n >= max_n) { ml_close(dfd); return -91; }
            out[n++] = tid;
        }
    }
    ml_close(dfd);
    *count_out = n;
    return 0;
}
static int ml_ptrace_poke(int tid, uint32_t addr, const uint8_t *src, uint32_t len) {
    uint32_t a = addr & ~3u;
    uint32_t end = (addr + len + 3u) & ~3u;
    for (uint32_t cur = a; cur < end; cur += 4u) {
        uint32_t w = 0;
        int rc = ml_sc4(26 /* ptrace */, 1 /* PTRACE_PEEKTEXT */, tid, (int)cur, (int)&w);
        if (rc < 0) return -1;
        uint8_t *wb = (uint8_t *)&w;
        for (uint32_t i = 0; i < 4u; i++) {
            uint32_t ba = cur + i;
            if (ba >= addr && ba < addr + len) wb[i] = src[ba - addr];
        }
        if (ml_sc4(26 /* ptrace */, 4 /* PTRACE_POKETEXT */, tid, (int)cur, (int)w) < 0) return -1;
    }
    return 0;
}
static int ml_ptrace_peek(int tid, uint32_t addr, uint8_t *dst, uint32_t len) {
    uint32_t a = addr & ~3u;
    uint32_t end = (addr + len + 3u) & ~3u;
    for (uint32_t cur = a; cur < end; cur += 4u) {
        uint32_t w = 0;
        if (ml_sc4(26 /* ptrace */, 1 /* PTRACE_PEEKTEXT */, tid, (int)cur, (int)&w) < 0) return -1;
        uint8_t *wb = (uint8_t *)&w;
        for (uint32_t i = 0; i < 4u; i++) {
            uint32_t ba = cur + i;
            if (ba >= addr && ba < addr + len) dst[ba - addr] = wb[i];
        }
    }
    return 0;
}
static int ml_wait4_retry(int pid, int *st, int opts) {
    int w;
    do {
        w = ml_sc4(114 /* wait4 */, pid, (int)st, opts, 0);
    } while (w == -4 /* -EINTR */);
    return w;
}
static int ml_freeze_child(const Mod *m, int ppid) {
    char pdir[32];
    uint32_t pp = 0;
    ml_append_str(pdir, &pp, sizeof(pdir), "/proc/");
    ml_append_u32(pdir, &pp, sizeof(pdir), (uint32_t)ppid);
    int tids[256], after[256], stop_sig[256];
    uint8_t owned[256];
    uint32_t nt = 0, attached = 0, na = 0;
    ml_memset(owned, 0, sizeof(owned));
    ml_memset(stop_sig, 0, sizeof(stop_sig));
    int rc = ml_enum_tids(pdir, tids, 256u, &nt);
    if (rc < 0 || !nt) return rc < 0 ? -rc : 90;
    for (uint32_t i = 0; i < nt; i++) {
        if (ml_sc4(26, 16 /* PTRACE_ATTACH */, tids[i], 0, 0) < 0) { rc = 93; goto detach; }
        owned[i] = 1u;
        attached = i + 1u;
        int st = 0, got = 0;
        for (int tries = 0; tries < 16; tries++) {
            if (ml_wait4_retry(tids[i], &st, 0x40000000 /* __WALL */) != tids[i] ||
                (st & 0xff) != 0x7f) { rc = 94; goto detach; }
            int sig = (st >> 8) & 0xff;
            if (sig == 19 /* SIGSTOP */) { got = 1; break; }
            if (!stop_sig[i]) stop_sig[i] = sig;
            if (ml_sc4(26, 7 /* PTRACE_CONT */, tids[i], 0, 0) < 0) { rc = 94; goto detach; }
        }
        if (!got) { rc = 94; goto detach; }
    }
    if (ml_enum_tids(pdir, after, 256u, &na) < 0 || na != nt) { rc = 95; goto detach; }
    for (uint32_t i = 0; i < nt; i++) if (after[i] != tids[i]) { rc = 95; goto detach; }
    for (uint32_t i = 0; i < nt; i++) {
        uint32_t regs[18];
        if (ml_sc4(26, 12 /* PTRACE_GETREGS */, tids[i], 0, (int)regs) < 0) { rc = 17; goto detach; }
        uint32_t pc = regs[15] & ~1u;
        for (uint32_t h = 0; h < m->hook_count; h++) {
            if (pc > m->hooks[h].target && pc < m->hooks[h].target + m->hooks[h].size) { rc = 17; goto detach; }
        }
    }
    uint32_t applied = 0u;
    for (uint32_t h = 0; h < m->hook_count; h++) {
        uint8_t bytes[SMOD_MAX_PATCH], rd[SMOD_MAX_PATCH];
        hook_bytes(m, &m->hooks[h], bytes);
        if (ml_ptrace_poke(tids[0], m->hooks[h].target, bytes, m->hooks[h].size) < 0 ||
            ml_ptrace_peek(tids[0], m->hooks[h].target, rd, m->hooks[h].size) < 0 ||
            ml_memcmp(rd, bytes, m->hooks[h].size) != 0) {
            for (uint32_t r = h + 1u; r-- > 0; ) {
                ml_ptrace_poke(tids[0], m->hooks[r].target, m->hooks[r].orig, m->hooks[r].size);
            }
            rc = 15;
            goto detach;
        }
        applied = h + 1u;
    }
    (void)applied;
    rc = 0;
detach:
    for (uint32_t i = attached; i-- > 0; ) {
        if (owned[i]) ml_sc4(26, 17 /* PTRACE_DETACH */, tids[i], 0, stop_sig[i]);
    }
    return rc;
}
static int hooks_apply_frozen(Mod *m) {
    if (!m->hook_count) return 0;
    for (uint32_t h = 0; h < m->hook_count; h++) {
        if (ml_make_rwx(m->hooks[h].target, m->hooks[h].size) < 0) return 7;
    }
    int ppid = ml_sc3(20 /* getpid */, 0, 0, 0);
    int child = ml_sc5(120 /* clone */, 17 /* SIGCHLD */, 0, 0, 0, 0);
    if (child < 0) return 97;
    if (child == 0) {
        int crc = ml_freeze_child(m, ppid);
        ml_sc3(1 /* exit */, crc, 0, 0);
        for (;;) {}
    }
    int st = 0;
    int w = ml_wait4_retry(child, &st, 0);
    if (w != child || (st & 0x7f) != 0) return 98;
    int code = (st >> 8) & 0xff;
    if (code == 0) {
        for (uint32_t h = 0; h < m->hook_count; h++)
            ml_flush_all(m->hooks[h].target, m->hooks[h].target + m->hooks[h].size);
    }
    return code;
}

/* Apply the hooks of a mod whose code is loaded and verified, then run its on() entry.
 * The caller has checked that every target still holds its original bytes. */
static void enable_loaded_arg(Mod *m, int on_arg) {
    sync_sub_config(m);
    if (m->kind == KIND_V2 && m->has_target && m->tgt_bss_off != SMOD_TARGET_NO_BSS && m->addr) {
        uint32_t *idx_dst = (uint32_t *)(m->addr + m->code_size + m->tgt_bss_off);
        *idx_dst = (uint32_t)m->tgt_idx;
        ml_flush_all((uint32_t)idx_dst, (uint32_t)idx_dst + 4u);
    }
    int ffd = ml_open(MLV2_FREEZE_HOOKS_FLAG, ML_O_RDONLY);
    if (ffd >= 0) {
        ml_close(ffd);
        int frc = hooks_apply_frozen(m);
        if (frc != 0) {
            m->enabled = 0;
            m->off_called = 1;
            ml_log("freeze_err", (uint32_t)frc);
            m->invalid = 1;
            return;
        }
        ml_log("freeze_ok", m->hook_count);
    } else {
        for (uint32_t h = 0; h < m->hook_count; h++) {
            Hook *hk = &m->hooks[h];
            uint8_t bytes[SMOD_MAX_PATCH];
            hook_bytes(m, hk, bytes);
            if (ml_make_rwx(hk->target, hk->size) < 0) {
                m->enabled = hooks_revert(m, h);
                m->off_called = 1;  /* ON lifecycle never ran. */
                ml_log("tgl_err", 7u);
                m->invalid = 1;
                return;
            }
            patch_code_words(hk->target, bytes, hk->size);
        }
    }
    m->enabled = 1;
    m->off_called = 0;
    if (m->kind == KIND_V2 && m->on_off) call_entry(m->addr + m->on_off, on_arg);
    if (m->kind == KIND_V1 && (m->flags & SMOD_V1_FLAG_LIFECYCLE)) call_entry(m->addr, 1);
    ml_log("mod_on", m->addr);
    ml_log("mod_fnv", m->fnv); /* shipped-file identity for support reports (matches header FNV-1a) */
}

static void enable_loaded(Mod *m) { enable_loaded_arg(m, 1); }

static void toggle_arg(Mod *m, int on_arg) {
    if (!m->enabled) {
        if (m->invalid) return;
        if (m->stale) {
            Ctx *c = ctx_get();
            Mod *n = c ? &c->tmp : 0;
            if (!c || !parse_mod(c, m->path, n) || n->invalid) { m->invalid = 1; return; }
            ml_memcpy(n->folder, m->folder, sizeof(n->folder));
            preserve_sub_vals(m, n);
            n->addr = 0;
            n->map_size = 0;
            ml_memcpy(m, n, sizeof(Mod));
        }
        for (uint32_t h = 0; h < m->hook_count; h++)
            if (ml_memcmp((void *)m->hooks[h].target, m->hooks[h].orig, m->hooks[h].size)) {
                ml_log("tgl_err", 2u);   /* target bytes differ: another patch is present */
                m->invalid = 1;
                return;
            }
        if (m->excl_group) {
            Ctx *c = ctx_get();
            for (uint32_t i = 0; i < c->mod_count; i++) {
                Mod *o = &c->mods[i];
                if (o != m && o->enabled && o->excl_group == m->excl_group) {
                    toggle_arg(o, 0);
                    if (o->enabled) return;
                }
            }
        }
        int rc = load_code(m);
        if (rc) { ml_log("tgl_err", (uint32_t)rc); if (rc > 3) m->invalid = 1; return; }
        enable_loaded_arg(m, on_arg);
    } else {
        if (!m->off_called) {
            if (m->kind == KIND_V2 && m->off_off) call_entry(m->addr + m->off_off, 0);
            if (m->kind == KIND_V1 && (m->flags & SMOD_V1_FLAG_LIFECYCLE)) call_entry(m->addr, 0);
            m->off_called = 1;
        }
        if (m->addr) bus_cleanup_owner(m->addr);
        if (hooks_revert(m, m->hook_count)) {
            m->invalid = 1;
            ml_log("mod_off_failed", m->addr);
            return;
        }
        m->invalid = 0;
        m->enabled = 0;
        ml_log("mod_off", m->addr);
    }
}

static void toggle(Mod *m) { toggle_arg(m, 1); }


/* ---------------- reload ---------------- */
static int targets_original(const Mod *m) {
    for (uint32_t h = 0; h < m->hook_count; h++)
        if (ml_memcmp((void *)m->hooks[h].target, m->hooks[h].orig, m->hooks[h].size)) return 0;
    return 1;
}

/* Every hook of the new version must either replace an old hook exactly (same target, size and
 * original bytes) or sit on bytes that are original now and do not overlap an old hook. */
static int reload_targets_ok(const Mod *old, const Mod *n) {
    for (uint32_t h = 0; h < n->hook_count; h++) {
        const Hook *hk = &n->hooks[h];
        int covered = 0;
        for (uint32_t k = 0; k < old->hook_count; k++) {
            const Hook *ok = &old->hooks[k];
            if (ok->target == hk->target) {
                if (ok->size != hk->size || ml_memcmp(ok->orig, hk->orig, hk->size)) return 0;
                covered = 1;
            } else if ((ok->target < hk->target && hk->target - ok->target < ok->size) ||
                       (hk->target < ok->target && ok->target - hk->target < hk->size)) {
                return 0;
            }
        }
        if (!covered && ml_memcmp((void *)hk->target, hk->orig, hk->size)) return 0;
    }
    return 1;
}

static void reload_result(const char *msg, uint32_t val) {
    ml_log_to(MLV2_RELOAD_RESULT, ML_O_WR_CREAT_APP, msg, val);
    ml_log(msg, val);
}

/* Replace the enabled mod `name` with its current file. Order:
 *   1. parse the new file, require SMOD v2, load it into a fresh mapping and verify its hash;
 *   2. check the new hook targets against the old hooks and the live bytes;
 *   3. switch the old copy OFF (off() entry, revert, readback); stop if that fails;
 *   4. re-check that every new target holds its original bytes, apply the new hooks, run on().
 * Any failure before step 3 leaves the old copy running unchanged. The old mapping is never
 * unmapped, so a thread still inside an old hook finishes in valid code; the new copy starts
 * with fresh (zeroed) bss, so no gesture or other state crosses versions. */
static void reload_mod(Ctx *c, const char *name) {
    uint32_t i = 0;
    while (i < c->mod_count && !eq_ci(base_name(c->mods[i].path), name)) i++;
    if (i >= c->mod_count || !c->mods[i].enabled) { reload_result("reload_scan", i < c->mod_count); return; }
    Mod *m = &c->mods[i], *n = &c->tmp;
    if (m->invalid) { reload_result("reload_err_state", 0); return; }
    {
        /* Volatile /tmp_bt/mods/<name> overrides SD m->path so PrismLink hot-push wins. */
        char ovr_p[64];
        const char *pfx = "/tmp_bt/mods/";
        uint32_t k = 0u, j = 0u;
        while (pfx[k]) { ovr_p[k] = pfx[k]; k++; }
        const char *bn = base_name(m->path);
        while (bn[j] && k + 1u < sizeof(ovr_p)) ovr_p[k++] = bn[j++];
        ovr_p[k] = 0;
        if (!parse_mod(c, ovr_p, n) && !parse_mod(c, m->path, n)) {
            reload_result("reload_err_file", 0);
            return;
        }
    }
    if (n->kind != KIND_V2) { reload_result("reload_err_kind", n->kind); return; }
    if (n->invalid) { reload_result("reload_err_invalid", 0); return; }
    if (!reload_targets_ok(m, n)) { reload_result("reload_err_target", 0); return; }
    n->addr = 0;
    n->map_size = 0;
    int rc = load_code(n);
    if (rc) { reload_result("reload_err_load", (uint32_t)rc); return; }
    toggle(m);
    if (m->enabled || !targets_original(m)) {
        if (n->addr) { ml_munmap(n->addr, n->map_size); n->addr = 0; n->map_size = 0; }
        reload_result("reload_err_off", m->addr);
        return;
    }
    ml_memcpy(n->folder, m->folder, sizeof(n->folder));
    preserve_sub_vals(m, n);
    ml_memcpy(m, n, sizeof(Mod));
    if (!targets_original(m)) {
        if (m->addr) { ml_munmap(m->addr, m->map_size); m->addr = 0; m->map_size = 0; }
        m->invalid = 1;
        reload_result("reload_err_target", 1);
        return;
    }
    enable_loaded(m);
    if (!m->enabled) {
        if (m->addr) bus_cleanup_owner(m->addr);
        reload_result("reload_err_on", m->addr);
        return;
    }
    reload_result("reload_ok", m->addr);
}

/* Consume pending reload request(s) (one .mod filename per line). Returns 1 if a file was present. */
static void reload_result_named(const char *msg, const char *mod_name, uint32_t val) {
    char line[128];
    uint32_t pos = 0;
    while (msg[pos] && pos < 36u) { line[pos] = msg[pos]; pos++; }
    if (mod_name && mod_name[0] && pos + 2u < sizeof(line)) {
        line[pos++] = ' ';
        uint32_t k = 0;
        while (mod_name[k] && pos + 1u < sizeof(line) && k < 48u) line[pos++] = mod_name[k++];
    }
    line[pos] = 0;
    reload_result(line, val);
}

static int process_reload(Ctx *c) {
    int fd = ml_open(MLV2_RELOAD_REQ, ML_O_RDONLY);
    if (fd < 0) return 0;
    char buf[256];
    ml_memset(buf, 0, sizeof(buf));
    int n = ml_read(fd, buf, sizeof(buf) - 1u);
    ml_close(fd);
    ml_unlink(MLV2_RELOAD_RESULT);
    if (ml_unlink(MLV2_RELOAD_REQ) < 0) { reload_result("reload_err_unlink", 0); return 1; }
    if (n <= 0) { reload_result("reload_err_request", (uint32_t)n); return 1; }
    int pos = 0, any = 0;
    while (pos < n) {
        while (pos < n && (buf[pos] == '\n' || buf[pos] == '\r')) pos++;
        if (pos >= n) break;
        int start = pos, bad = 0;
        while (pos < n && buf[pos] != '\n' && buf[pos] != '\r') {
            if (buf[pos] == '/' || buf[pos] < ' ') bad = 1;
            pos++;
        }
        int len = pos - start;
        char name[48];
        if (bad || len <= 0 || len >= (int)sizeof(name)) {
            reload_result("reload_err_request", (uint32_t)len);
            any = 1;
            continue;
        }
        ml_memcpy(name, buf + start, (uint32_t)len);
        name[len] = 0;
        if (!ends_with_mod(name)) {
            reload_result_named("reload_err_request", name, (uint32_t)len);
            any = 1;
            continue;
        }
        uint32_t pre_i = 0;
        while (pre_i < c->mod_count && !eq_ci(base_name(c->mods[pre_i].path), name)) pre_i++;
        reload_mod(c, name);
        if (pre_i < c->mod_count && c->mods[pre_i].enabled) {
            reload_result_named("reload_mod_tag", name, c->mods[pre_i].addr);
        }
        any = 1;
    }
    if (!any) reload_result("reload_err_request", (uint32_t)n);
    return 1;
}

static void menu_switch_view(Ctx *c, uint32_t menu, int32_t new_sub_mod, uint32_t focus_idx) {
    c->sub_mod = new_sub_mod;
    build_tree(c);
    uint32_t pg = focus_idx / 6u;
    if (pg >= c->page_count) pg = 0u;
    uint32_t rw = focus_idx - pg * 6u;
    if ((int32_t)rw >= c->pages[pg].child_count) rw = 0u;
    c->tab_node.selected_idx = (int32_t)(pg + 1u);
    for (uint32_t p = 0; p < c->page_count; p++)
        c->pages[p].selected_idx = (p == pg) ? (int32_t)(rw + 1u) : 1;
    *(volatile uint32_t *)(menu + MLV2_MENU_PAGE) = pg + 1u;
    *(volatile uint32_t *)(menu + MLV2_MENU_ROW) = rw;
#ifdef MLV2_NO_MENU_REFRESH
    refresh_rows(c, menu, 1);
#else
    ((void (*)(uint32_t, uint32_t))VIEW(MLV2_MENU_REFRESH))(menu, 0u);
#endif
}

static int is_excl_folder(const char *f) { return f && f[0] && !eq_ci(f, "Dev") && !eq_ci(f, "Video"); }

static int core_before_enter(uint32_t menu, uint32_t leaf) {
    Ctx *c = ctx_get();
    if (!c) return -1;
    int disabled = sd_disabled(c);
    uint32_t lo = (uint32_t)&c->items[0], hi = (uint32_t)&c->items[MAX_MODS];
    if (leaf < lo || leaf >= hi) return -1;
    if (disabled) return 0;
    uint32_t idx = 0;
    while (idx < MAX_MODS && (uint32_t)&c->items[idx] != leaf) idx++;
    typedef void (*set_text_t)(void *, const char *);
    if (c->sub_mod >= 0 && (uint32_t)c->sub_mod < c->mod_count && has_submenu(&c->mods[c->sub_mod])) {
        uint32_t mi = (uint32_t)c->sub_mod;
        Mod *m = &c->mods[mi];
        if (is_radio_submenu(m)) {
            if (idx == 0u) {
                uint32_t focus_idx = 0u;
                for (uint32_t k = 0; k < c->view_count; k++)
                    if (c->view_map[k] == (int16_t)mi) { focus_idx = k; break; }
                menu_switch_view(c, menu, -1, focus_idx);
                return 0;
            }
            if (idx == 1u) {
                if (m->enabled) toggle(m);
                m->sub_vals[0] = 0u;
                mods_cfg_save(c);
                refresh_rows(c, menu, 0);
                if (m->sub_flags & SMOD_SUBMENU_FLAG_AUTO_CLOSE)
                    ml_log(post_menu_key(c) ? "radio_close" : "radio_close_unavail", 0u);
                return 0;
            }
            if (idx <= (uint32_t)m->sub_radio_count) {
                uint32_t r = idx - 1u;
                m->sub_vals[0] = (uint8_t)r;
                if (!m->enabled) {
                    if (is_excl_folder(m->folder)) {
                        for (uint32_t i = 0; i < c->mod_count; i++)
                            if (&c->mods[i] != m && c->mods[i].enabled && !ml_strcmp(c->mods[i].folder, m->folder))
                                toggle(&c->mods[i]);
                    }
                    toggle(m);
                } else if (m->kind == KIND_V2 && m->addr) {
                    sync_sub_config(m);
                    if (m->sub_cfg_off) call_entry(m->addr + m->sub_cfg_off, 2);
                    ml_log("mod_cfg", r);
                }
                mods_cfg_save(c);
                refresh_rows(c, menu, 0);
                if ((m->sub_flags & SMOD_SUBMENU_FLAG_AUTO_CLOSE) && m->enabled)
                    ml_log(post_menu_key(c) ? "radio_close" : "radio_close_unavail", r);
                return 0;
            }
            uint32_t t = idx - 1u - (uint32_t)m->sub_radio_count;
            const SmodSubmenuItem *it = radio_toggle_item(m, t);
            if (it) {
                uint8_t nxt = (uint8_t)(m->sub_vals[1u + t] + 1u);
                if (nxt >= it->opt_count) nxt = 0u;
                m->sub_vals[1u + t] = nxt;
                if (m->enabled && m->kind == KIND_V2 && m->addr) {
                    sync_sub_config(m);
                    if (m->sub_cfg_off) call_entry(m->addr + m->sub_cfg_off, 2);
                    ml_log("mod_cfg", ((1u + t) << 8) | nxt);
                }
                mods_cfg_save(c);
                uint32_t row = idx % 6u;
                ((set_text_t)VIEW(MLV2_SET_TEXT))(
                    (void *)(menu + MLV2_MENU_ROWS + row * MLV2_MENU_ROW_STRIDE + MLV2_ROW_VALUE), it->opts[nxt]);
            }
            return 0;
        }
        if (idx == 0u) {
            uint32_t focus_idx = 0u;
            for (uint32_t k = 0; k < c->view_count; k++)
                if (c->view_map[k] == (int16_t)mi) { focus_idx = k; break; }
            menu_switch_view(c, menu, -1, focus_idx);
            return 0;
        }
        if (idx == 1u) {
            if (!m->enabled && is_excl_folder(m->folder)) {
                for (uint32_t i = 0; i < c->mod_count; i++)
                    if (&c->mods[i] != m && c->mods[i].enabled && !ml_strcmp(c->mods[i].folder, m->folder))
                        toggle(&c->mods[i]);
            }
            toggle(m);
            mods_cfg_save(c);
            ((set_text_t)VIEW(MLV2_SET_TEXT))((void *)(menu + MLV2_MENU_ROWS + 1u * MLV2_MENU_ROW_STRIDE + MLV2_ROW_VALUE), state_text(m));
            return 0;
        }
        uint32_t s = idx - 2u;
        if (s < m->sub_count) {
            uint8_t nxt = (uint8_t)(m->sub_vals[s] + 1u);
            if (nxt >= m->sub_items[s].opt_count) nxt = 0u;
            m->sub_vals[s] = nxt;
            if (m->enabled && m->kind == KIND_V2 && m->addr) {
                sync_sub_config(m);
                if (m->sub_cfg_off) call_entry(m->addr + m->sub_cfg_off, 2);
                ml_log("mod_cfg", ((uint32_t)s << 8) | nxt);
            }
            mods_cfg_save(c);
            uint32_t row = idx % 6u;
            ((set_text_t)VIEW(MLV2_SET_TEXT))(
                (void *)(menu + MLV2_MENU_ROWS + row * MLV2_MENU_ROW_STRIDE + MLV2_ROW_VALUE), m->sub_items[s].opts[nxt]);
        }
        return 0;
    }
    if (idx >= c->view_count) return 0;
    int16_t v = c->view_map[idx];
    if (v < 0) {
        uint32_t prev_folder = c->in_folder;
        c->in_folder = (v == -1) ? 0u : (uint8_t)(-v - 1);
        uint32_t focus_idx = 0u;
        rebuild_view(c);
        if (v == -1 && prev_folder > 0u) {
            int16_t tag = (int16_t)(-(int16_t)(prev_folder + 1u));
            for (uint32_t k = 0; k < c->view_count; k++)
                if (c->view_map[k] == tag) { focus_idx = k; break; }
        }
        menu_switch_view(c, menu, -1, focus_idx);
        return 0;
    }
    Mod *m = &c->mods[v];
    if (has_submenu(m) && !m->invalid) {
        uint32_t focus = 1u;
        if (is_radio_submenu(m)) {
            focus = (m->enabled && m->sub_vals[0] > 0u && m->sub_vals[0] < m->sub_radio_count)
                ? (1u + (uint32_t)m->sub_vals[0]) : 2u;
        }
        menu_switch_view(c, menu, (int32_t)v, focus);
        return 0;
    }
    if (!m->enabled && is_excl_folder(m->folder)) {
        for (uint32_t i = 0; i < c->mod_count; i++)
            if (&c->mods[i] != m && c->mods[i].enabled && !ml_strcmp(c->mods[i].folder, m->folder))
                toggle(&c->mods[i]);
    }
    int was_on = m->enabled;
    if (is_action(m) && !m->off_off && was_on) {
        if (m->kind == KIND_V2 && m->on_off) call_entry(m->addr + m->on_off, 1);
        ml_log(post_menu_key(c) ? "action_close" : "action_close_unavailable", m->addr);
    } else {
        toggle(m);
        if (is_action(m) && !was_on && m->enabled)
            ml_log(post_menu_key(c) ? "action_close" : "action_close_unavailable", m->addr);
    }
    if (!is_action(m)) mods_cfg_save(c);
    refresh_rows(c, menu, 0);
    return 0;
}

/* ---------------- UI extension callbacks (ModsUI overlay) ---------------- */
static int ui_get_mod(uint32_t idx, MlUiModInfo *out) {
    Ctx *c = ctx_get();
    if (!c || !out || idx >= c->mod_count) return -1;
    const Mod *m = &c->mods[idx];
    ml_memset(out, 0, sizeof(*out));
    ml_memcpy(out->name, m->name, sizeof(out->name));
    ml_memcpy(out->folder, m->folder, sizeof(out->folder));
    const char *st = state_text(m);
    uint32_t k = 0;
    while (st[k] && k < sizeof(out->status_text) - 1u) { out->status_text[k] = st[k]; k++; }
    out->status_text[k] = 0;
    out->enabled = m->enabled;
    out->invalid = (uint8_t)(m->invalid || (m->enabled && !m->present));
    out->stale = m->stale;
    out->flags = m->flags;
    out->sub_count = has_submenu(m) ? m->sub_count : 0u;
    out->is_action = (uint8_t)(is_action(m) ? 1u : 0u);
    out->has_off = (uint8_t)(m->off_off ? 1u : 0u);
    out->sub_flags = m->sub_flags;
    for (uint32_t i = 0; i < out->sub_count && i < SMOD_SUBMENU_MAX_ITEMS; i++) {
        out->sub_vals[i] = m->sub_vals[i];
        ml_memcpy(&out->sub_items[i], &m->sub_items[i], sizeof(SmodSubmenuItem));
    }
    return 0;
}

static int ui_toggle_mod(uint32_t idx) {
    Ctx *c = ctx_get();
    if (!c || idx >= c->mod_count) return -1;
    if (sd_disabled(c)) return -2;
    Mod *m = &c->mods[idx];
    if (!m->enabled && is_excl_folder(m->folder)) {
        for (uint32_t i = 0; i < c->mod_count; i++)
            if (&c->mods[i] != m && c->mods[i].enabled && !ml_strcmp(c->mods[i].folder, m->folder))
                toggle(&c->mods[i]);
    }
    int was_on = m->enabled;
    if (is_action(m) && !m->off_off && was_on) {
        if (m->kind == KIND_V2 && m->on_off) call_entry(m->addr + m->on_off, 1);
        ml_log(post_menu_key(c) ? "action_close" : "action_close_unavailable", m->addr);
    } else {
        toggle(m);
        if (is_action(m) && !was_on && m->enabled)
            ml_log(post_menu_key(c) ? "action_close" : "action_close_unavailable", m->addr);
    }
    ui_api_sync(c);
    mods_cfg_save(c);
    if (m->invalid) return -1;
    return m->enabled ? 1 : 0;
}

static int ui_set_sub_val(uint32_t idx, uint32_t sub_idx, uint8_t val) {
    Ctx *c = ctx_get();
    if (!c || idx >= c->mod_count) return -1;
    Mod *m = &c->mods[idx];
    if (!has_submenu(m)) return -1;
    if (is_radio_submenu(m)) {
        if (sub_idx == 0u) {
            if (val > m->sub_radio_count) val = 0u;
        } else {
            const SmodSubmenuItem *it = radio_toggle_item(m, sub_idx - 1u);
            if (!it) return -1;
            if (val >= it->opt_count) val = 0u;
        }
    } else {
        if (sub_idx >= m->sub_count) return -1;
        if (val >= m->sub_items[sub_idx].opt_count) val = 0u;
    }
    m->sub_vals[sub_idx] = val;
    if (m->enabled && m->kind == KIND_V2 && m->addr) {
        sync_sub_config(m);
        if (m->sub_cfg_off) call_entry(m->addr + m->sub_cfg_off, 2);
        ml_log("mod_cfg", ((uint32_t)sub_idx << 8) | val);
    }
    mods_cfg_save(c);
    return (int)val;
}

static int ui_post_menu_key(void) {
    Ctx *c = ctx_get();
    return c ? post_menu_key(c) : 0;
}

static void ui_force_stock_refresh(void) {
    Ctx *c = ctx_get();
    if (!c || !c->last_menu) return;
    refresh_rows(c, c->last_menu, 1);
#ifndef MLV2_NO_MENU_REFRESH
    ((void (*)(uint32_t, uint32_t))VIEW(MLV2_MENU_REFRESH))(c->last_menu, 0u);
#endif
}

/* ---------------- Core shared bus ("BUS1", MlBusApi) ---------------- */
/* Embedded ASCII marker so host install/flash/reload gates detect BUS1 via b"BUS1" in core_bytes. */
__attribute__((section(".rodata"), used)) static const char bus_cap_marker[4] = { 'B', 'U', 'S', '1' };

#define BUS_MAX_LIVE_VIEWS  16u
#define BUS_MAX_BLOCK_VIEWS 48u

typedef struct {
    uint32_t target;
    uint32_t refcount;
    uint32_t tramp_va;
    uint8_t  installed;
    uint8_t  patch_size;   /* 12 or 14/16 bytes (e.g. libbackup.so Backup_read = 14 B) */
    uint8_t  pad[2];
    uint8_t  orig[16];
    uint8_t  patch[16];
} BusHookSlot;

typedef struct {
    uint32_t owner;
    uint32_t bk4_id;
    uint8_t  len;
    uint8_t  flags;
    uint8_t  active;
    uint8_t  pad;
    uint8_t  data[8];
} BusBkupOvr;

typedef struct {
    uint32_t owner;
    void    *cb;
    void    *user;
    uint16_t gen;
    uint8_t  active;
    int8_t   prio;
    uint8_t  phase;
    uint8_t  pad[3];
    uint32_t seq;
} BusSub;

typedef struct {
    uint32_t owner;
    void    *cb;
    void    *user;
    uint16_t gen;
    uint8_t  active;
    uint8_t  pad;
    char     name[32];
} BusUxcSub;

typedef struct {
    void    *cb;
    void    *user;
    int8_t   prio;
    uint8_t  phase;
    uint8_t  pad[2];
    uint32_t seq;
} BusSnap;

typedef struct {
    uint32_t owner;
    void    *cb;
    void    *user;
    uint16_t gen;
    uint8_t  active;
    uint8_t  pad;
} BusUiDrainSub;

typedef struct {
    void    *cb;
    void    *user;
} BusUxcSnap;

typedef struct {
    uint32_t target;
    uint32_t refcount;
    uint8_t  installed;
    uint8_t  pad[3];
    uint8_t  orig[12];
    uint8_t  patch[12];
} BusV2HookSlot;

typedef struct MlBusStateV2 {
    uint32_t      pub_v2[24];
    uint32_t      ev_entry_stub[2]          __attribute__((aligned(4)));
    uint32_t      render_entry_stub[2]      __attribute__((aligned(4)));
    uint32_t      ppf_entry_stub[2]         __attribute__((aligned(4)));
    uint32_t      uxc_entry_stub[2]         __attribute__((aligned(4)));
    uint32_t      ui_dispatch_entry_stub[2] __attribute__((aligned(4)));
    uint8_t       ev_orig_tramp[20]         __attribute__((aligned(4)));
    uint8_t       render_orig_tramp[20]     __attribute__((aligned(4)));
    uint8_t       ppf_orig_tramp[20]        __attribute__((aligned(4)));
    uint8_t       uxc_orig_tramp[20]        __attribute__((aligned(4)));
    uint8_t       ui_dispatch_orig_tramp[20] __attribute__((aligned(4)));
    BusV2HookSlot ev_hook;
    BusV2HookSlot render_hook;
    BusV2HookSlot ppf_hook;
    BusV2HookSlot uxc_hook;
    BusV2HookSlot ui_dispatch_hook;
    BusSub        ev_subs[16];
    BusSub        render_subs[16];
    BusSub        ppf_subs[16];
    BusSub        touch_subs[16];
    BusUxcSub     uxc_subs[16];
    BusUiDrainSub ui_drain_subs[4];
    uint32_t      view_mgr_va;
    uint32_t      id_gen_get_va;
    uint32_t      wgt_lookup_va;
    uint32_t      next_seq;
    uint16_t      next_gen;
} MlBusStateV2;
_Static_assert(sizeof(((MlBusStateV2 *)0)->pub_v2) == __builtin_offsetof(MlBusApi, raw_input_subscribe),
               "BUS1 v2 MlBusApi size");

static void bus_copy_v2_hook(BusHookSlot *dst, const BusV2HookSlot *src, uint8_t *tramp_dst, const uint8_t *tramp_src) {
    dst->target = src->target;
    dst->refcount = src->refcount;
    dst->tramp_va = src->installed ? (uint32_t)tramp_src : (uint32_t)tramp_dst;
    dst->installed = src->installed;
    dst->patch_size = 12u;
    ml_memcpy(dst->orig, src->orig, 12u);
    ml_memcpy(dst->patch, src->patch, 12u);
    ml_memcpy(tramp_dst, tramp_src, 20u);
}

typedef struct MlBusState {
    MlBusApi pub;                                              /* offset 0: exposed as ShimState.bus_api */
    uint32_t ev_entry_stub[2]     __attribute__((aligned(4))); /* ldr.w pc, [pc, #0]; .word handler|1 */
    uint32_t render_entry_stub[2] __attribute__((aligned(4)));
    uint32_t ppf_entry_stub[2]    __attribute__((aligned(4)));
    uint32_t uxc_entry_stub[2]    __attribute__((aligned(4)));
    uint32_t ui_dispatch_entry_stub[2] __attribute__((aligned(4)));
    uint32_t raw_input_entry_stub[2]   __attribute__((aligned(4)));
    uint32_t bkup_read_entry_stub[2]   __attribute__((aligned(4)));
    uint8_t  ev_orig_tramp[24]     __attribute__((aligned(4))); /* up to 16B orig + ldr.w pc,[pc,#0] + resume */
    uint8_t  render_orig_tramp[24] __attribute__((aligned(4)));
    uint8_t  ppf_orig_tramp[24]    __attribute__((aligned(4)));
    uint8_t  uxc_orig_tramp[24]    __attribute__((aligned(4)));
    uint8_t  ui_dispatch_orig_tramp[24] __attribute__((aligned(4)));
    uint8_t  raw_input_orig_tramp[24]   __attribute__((aligned(4)));
    uint8_t  bkup_read_orig_tramp[24]   __attribute__((aligned(4)));
    BusHookSlot ev_hook;
    BusHookSlot render_hook;
    BusHookSlot ppf_hook;
    BusHookSlot uxc_hook;
    BusHookSlot ui_dispatch_hook;
    BusHookSlot raw_input_hook;
    BusHookSlot bkup_read_hook;
    BusSub      ev_subs[MLV2_BUS_MAX_SUBS];
    BusSub      render_subs[MLV2_BUS_MAX_SUBS];
    BusSub      ppf_subs[MLV2_BUS_MAX_SUBS];
    BusSub      touch_subs[MLV2_BUS_MAX_SUBS];
    BusSub      raw_input_subs[MLV2_BUS_MAX_SUBS];
    BusUxcSub   uxc_subs[MLV2_BUS_MAX_SUBS];
    BusUiDrainSub ui_drain_subs[MLV2_BUS_MAX_UI_DRAIN];
    BusBkupOvr  bkup_ovrs[MLV2_BUS_MAX_BKUP_OVR];
    uint32_t    view_mgr_va;
    uint32_t    id_gen_get_va;
    uint32_t    wgt_lookup_va;
    uint32_t    ev_dtor_va;
    uint32_t    op_delete_va;
    uint32_t    panel_dev_va;
    uint32_t    classic_disp_va;
    uint32_t    fn_menu_va;
    volatile uint32_t modal_owner;
    volatile uint32_t capture_owner;
    volatile uint32_t bkup_active_count;
    volatile uint8_t  classic_disp_cached;
    uint8_t     pad_v3[3];
    uint32_t    next_seq;
    uint16_t    next_gen;
    volatile uint8_t lock;
    volatile uint8_t hook_lock;
    uint8_t     view_ids_ready;
    uint8_t     n_live_views;
    uint8_t     n_block_views;
    uint8_t     pad2;
    int32_t     live_view_ids[BUS_MAX_LIVE_VIEWS];
    int32_t     block_view_ids[BUS_MAX_BLOCK_VIEWS];
} MlBusState;
_Static_assert(sizeof(MlBusState) <= MLV2_BUS_STATE_BYTES, "MlBusState fits 8 KiB (2 pages)");

static MlBusState *bus_state_get(void) {
    if (!core_slot) return 0;
    ShimState *s = *(ShimState *volatile *)core_slot;
    if (!s || s->magic != MLV2_SHIM_MAGIC || s->bus_api_magic != MLV2_BUS_API_MAGIC) return 0;
    MlBusState *b = (MlBusState *)s->bus_api;
    return (b && b->pub.magic == MLV2_BUS_API_MAGIC) ? b : 0;
}

static void bus_spin_lock(volatile uint8_t *lk) {
    uint32_t spins = 0u;
    while (__atomic_exchange_n(lk, 1u, __ATOMIC_ACQ_REL) != 0u) {
        if (++spins <= 16u) {
            ml_sc3(158 /* sched_yield */, 0, 0, 0);
        } else {
            /* SCHED_FIFO RT priority-inversion guard: sleep 1 ms so SCHED_OTHER holder runs. */
            int32_t ts[2] = { 0, 1000000 };
            ml_sc3(162 /* nanosleep */, (int)ts, 0, 0);
        }
    }
}

static void bus_lock(MlBusState *b) { bus_spin_lock(&b->lock); }
static void bus_unlock(MlBusState *b) { __atomic_store_n(&b->lock, 0u, __ATOMIC_RELEASE); }
static void bus_hook_lock(MlBusState *b) { bus_spin_lock(&b->hook_lock); }
static void bus_hook_unlock(MlBusState *b) { __atomic_store_n(&b->hook_lock, 0u, __ATOMIC_RELEASE); }

static uint16_t bus_alloc_gen(MlBusState *b) {
    uint16_t g = (uint16_t)(b->next_gen + 1u);
    g &= 0x7fffu;
    if (!g) g = 1u;
    b->next_gen = g;
    return g;
}

static int bus_make_handle(uint16_t gen, uint32_t idx) {
    return (int)(((uint32_t)gen << 8) | (idx & 0xffu));
}

static int bus_hook_acquire(BusHookSlot *slot, uint8_t orig_tramp[24], const uint32_t entry_stub[2]) {
    uint32_t psz = slot->patch_size ? slot->patch_size : 12u;
    if (!slot->target || psz < 12u || psz > 16u) return -1;
    if (slot->refcount > 0u) {
        if (!slot->installed) return -2;
        slot->refcount++;
        return 0;
    }
    if (!maps_vma_present(slot->target, psz)) return -3;
    if (ml_memcmp((void *)slot->target, slot->orig, psz) != 0) return -2;
    if (ml_make_rwx(slot->target, psz) < 0) return -3;
    ml_memcpy(orig_tramp, slot->orig, psz);
    uint32_t ldr_pc = 0xf000f8dfu;
    uint32_t resume = (slot->target + psz) | 1u;
    /* Keep 4-byte literal alignment after orig bytes (12 -> 12, 14 -> 16 w/ nop). */
    uint32_t off = psz;
    if (off & 3u) {
        uint16_t nop = 0xbf00u;
        ml_memcpy(orig_tramp + off, &nop, 2u);
        off += 2u;
    }
    ml_memcpy(orig_tramp + off, &ldr_pc, 4u);
    ml_memcpy(orig_tramp + off + 4u, &resume, 4u);
    ml_flush_all((uint32_t)orig_tramp, (uint32_t)orig_tramp + off + 8u);
    slot->tramp_va = (uint32_t)orig_tramp;

    uint32_t stub_va = (uint32_t)entry_stub | 1u;
    if ((slot->target & 3u) == 0u) {
        /* 4-byte aligned Thumb-2 site: ldr.w pc, [pc, #4]; nop; nop; .word stub_va; [trailing nop(s)] */
        static const uint8_t tmpl0[8] = { 0xdf, 0xf8, 0x04, 0xf0, 0x00, 0xbf, 0x00, 0xbf };
        ml_memcpy(slot->patch, tmpl0, 8u);
        ml_memcpy(slot->patch + 8u, &stub_va, 4u);
        for (uint32_t k = 12u; k + 1u < psz; k += 2u) {
            slot->patch[k] = 0x00u;
            slot->patch[k + 1u] = 0xbfu;
        }
    } else if ((slot->target & 3u) == 2u) {
        /* 2-byte aligned Thumb-2 site (e.g. render_end): nop; ldr.w pc, [pc, #0]; .word stub_va; [trailing nop(s)] */
        static const uint8_t tmpl2[6] = { 0x00, 0xbf, 0xdf, 0xf8, 0x00, 0xf0 };
        ml_memcpy(slot->patch, tmpl2, 6u);
        ml_memcpy(slot->patch + 6u, &stub_va, 4u);
        for (uint32_t k = 10u; k + 1u < psz; k += 2u) {
            slot->patch[k] = 0x00u;
            slot->patch[k + 1u] = 0xbfu;
        }
    } else {
        return -4;
    }
    patch_code_words(slot->target, slot->patch, psz);
    slot->installed = 1u;
    slot->refcount = 1u;
    return 0;
}

static void bus_hook_release(BusHookSlot *slot) {
    uint32_t psz = slot->patch_size ? slot->patch_size : 12u;
    if (!slot->refcount) return;
    slot->refcount--;
    if (slot->refcount > 0u) return;
    if (!slot->installed || !slot->target) return;
    if (maps_vma_present(slot->target, psz) &&
        ml_memcmp((void *)slot->target, slot->patch, psz) == 0 &&
        ml_make_rwx(slot->target, psz) == 0)
        patch_code_words(slot->target, slot->orig, psz);
    slot->installed = 0u;
}

static uint32_t bus_snapshot_sorted(const BusSub *subs, BusSnap *out) {
    uint32_t n = 0u;
    for (uint32_t i = 0; i < MLV2_BUS_MAX_SUBS; i++) {
        if (!subs[i].active) continue;
        BusSnap s;
        s.cb = subs[i].cb;
        s.user = subs[i].user;
        s.prio = subs[i].prio;
        s.phase = subs[i].phase;
        s.pad[0] = 0u;
        s.pad[1] = 0u;
        s.seq = subs[i].seq;
        uint32_t k = n++;
        while (k > 0u && (out[k - 1u].prio > s.prio ||
                          (out[k - 1u].prio == s.prio && out[k - 1u].seq > s.seq))) {
            ml_memcpy(&out[k], &out[k - 1u], sizeof(BusSnap));
            k--;
        }
        ml_memcpy(&out[k], &s, sizeof(BusSnap));
    }
    return n;
}

static int bus_valid_cb(void *cb) {
    uint32_t a = (uint32_t)cb;
    return a >= 0x00100000u && (a & 1u) != 0u;
}

/* ---- Shared bus detour dispatch handlers ---- */
static uint32_t bus_ev_handler(void *mgr, void *ev, uint32_t notify) {
    MlBusState *b = bus_state_get();
    if (!b) return 0u;
    uint32_t event_id = (ev && (uint32_t)ev >= 0x00100000u)
        ? *(const volatile uint32_t *)((uint32_t)ev + 4u)
        : 0u;
    BusSnap snap[MLV2_BUS_MAX_SUBS];
    bus_lock(b);
    uint32_t n = bus_snapshot_sorted(b->ev_subs, snap);
    bus_unlock(b);

    int is_power_off = (event_id == MLV2_KEY_POWER_OFF);
    if (is_power_off) {
        /* H01: unconditionally clear modal/capture locks and RAM Backup overrides on POWER_OFF. */
        __atomic_store_n(&b->modal_owner, 0u, __ATOMIC_RELEASE);
        __atomic_store_n(&b->capture_owner, 0u, __ATOMIC_RELEASE);
        bus_lock(b);
        for (uint32_t k = 0; k < MLV2_BUS_MAX_BKUP_OVR; k++) b->bkup_ovrs[k].active = 0u;
        __atomic_store_n(&b->bkup_active_count, 0u, __ATOMIC_RELEASE);
        bus_unlock(b);
    }
    int swallowed = 0;
    for (uint32_t i = 0; i < n; i++) {
        int rc = ((MlBusEvCb)snap[i].cb)(event_id, mgr, ev, notify, snap[i].user);
        /* H01 safety invariant: KEY_POWER_OFF is NEVER swallowable; broadcast to ALL + always forward. */
        if (!is_power_off && rc == MLV2_EVT_SWALLOW) {
            swallowed = 1;
            break;
        }
    }
    if (swallowed && !is_power_off) {
        /* Free swallowed Event* heap allocation when dtor/delete VAs are verified (C49). */
        if (b->ev_dtor_va && b->op_delete_va && ev && (uint32_t)ev >= 0x00100000u &&
            *(const volatile uint32_t *)ev >= 0x00100000u) {
            ((void (*)(void *))b->ev_dtor_va)(ev);
            ((void (*)(void *))b->op_delete_va)(ev);
        }
        return 0u;
    }
    return ((uint32_t (*)(void *, void *, uint32_t))((b->ev_hook.tramp_va ? b->ev_hook.tramp_va : (uint32_t)b->ev_orig_tramp) | 1u))(mgr, ev, notify);
}

static int bus_raw_input_handler(void *mgr, void *ev, uint32_t a2) {
    MlBusState *b = bus_state_get();
    if (!b) return 0;
    BusSnap snap[MLV2_BUS_MAX_SUBS];
    bus_lock(b);
    uint32_t n = bus_snapshot_sorted(b->raw_input_subs, snap);
    bus_unlock(b);
    for (uint32_t i = 0; i < n; i++) {
        int rc = ((MlBusRawInputCb)snap[i].cb)(mgr, ev, a2, snap[i].user);
        if (rc == MLV2_EVT_SWALLOW) return 0;
    }
    return ((int (*)(void *, void *, uint32_t))((b->raw_input_hook.tramp_va ? b->raw_input_hook.tramp_va : (uint32_t)b->raw_input_orig_tramp) | 1u))(mgr, ev, a2);
}

static int bus_bkup_read_handler(uint32_t bk4_id, uint8_t *buf) {
    MlBusState *b = bus_state_get();
    if (!b) return -1;
    int rc = ((int (*)(uint32_t, uint8_t *))((b->bkup_read_hook.tramp_va ? b->bkup_read_hook.tramp_va : (uint32_t)b->bkup_read_orig_tramp) | 1u))(bk4_id, buf);
    /* Preserve positive byte-count ABI (rc >= 0) and apply lock-free fast-path skip when idle. */
    if (rc >= 0 && buf && __atomic_load_n(&b->bkup_active_count, __ATOMIC_ACQUIRE) > 0u) {
        bus_lock(b);
        for (uint32_t i = 0; i < MLV2_BUS_MAX_BKUP_OVR; i++) {
            const BusBkupOvr *o = &b->bkup_ovrs[i];
            if (o->active && o->bk4_id == bk4_id && o->len > 0u && o->len <= 8u) {
                ml_memcpy(buf, o->data, o->len);
                break;
            }
        }
        bus_unlock(b);
    }
    return rc;
}

static void bus_render_handler(void *cmd, const void *records, int count) {
    MlBusState *b = bus_state_get();
    if (!b) return;
    BusSnap snap[MLV2_BUS_MAX_SUBS];
    bus_lock(b);
    uint32_t n = bus_snapshot_sorted(b->render_subs, snap);
    bus_unlock(b);

    for (uint32_t i = 0; i < n; i++)
        if (snap[i].phase == MLV2_RENDER_BEFORE && bus_valid_cb(snap[i].cb))
            ((MlBusRenderCb)snap[i].cb)(cmd, records, count, MLV2_RENDER_BEFORE, snap[i].user);

    ((void (*)(void *, const void *, int))((b->render_hook.tramp_va ? b->render_hook.tramp_va : (uint32_t)b->render_orig_tramp) | 1u))(cmd, records, count);

    for (uint32_t i = 0; i < n; i++)
        if (snap[i].phase == MLV2_RENDER_AFTER && bus_valid_cb(snap[i].cb))
            ((MlBusRenderCb)snap[i].cb)(cmd, records, count, MLV2_RENDER_AFTER, snap[i].user);
}

static uint32_t bus_ppf_handler(void *job) {
    MlBusState *b = bus_state_get();
    if (!b) return 0u;
    BusSnap snap[MLV2_BUS_MAX_SUBS];
    bus_lock(b);
    uint32_t n = bus_snapshot_sorted(b->ppf_subs, snap);
    bus_unlock(b);

    for (uint32_t i = 0; i < n; i++)
        if (bus_valid_cb(snap[i].cb))
            ((MlBusPpfCb)snap[i].cb)(job, snap[i].user);

    return ((uint32_t (*)(void *))((b->ppf_hook.tramp_va ? b->ppf_hook.tramp_va : (uint32_t)b->ppf_orig_tramp) | 1u))(job);
}

/* libra::getArchive(db_obj, name_obj, grp, arch, out_handle) detour:
 * name_obj byte 0 bit 7 indicates valid inline C string at name_obj + 1 (E9905). */
static void *bus_uxc_handler(void *db_obj, const uint8_t *name_obj, uint32_t grp, uint32_t arch, void **out_handle) {
    MlBusState *b = bus_state_get();
    if (!b) return 0;
    const char *uxc_name = "";
    if (name_obj && (uint32_t)name_obj >= 0x00100000u && (name_obj[0] & 0x80u)) {
        uxc_name = (const char *)(name_obj + 1);
    }
    void *ret = ((void *(*)(void *, const uint8_t *, uint32_t, uint32_t, void **))((b->uxc_hook.tramp_va ? b->uxc_hook.tramp_va : (uint32_t)b->uxc_orig_tramp) | 1u))(
        db_obj, name_obj, grp, arch, out_handle);
    BusUxcSnap snap[MLV2_BUS_MAX_SUBS];
    uint32_t n = 0u;
    bus_lock(b);
    for (uint32_t i = 0; i < MLV2_BUS_MAX_SUBS; i++) {
        if (!b->uxc_subs[i].active) continue;
        const char *pat = b->uxc_subs[i].name;
        if ((pat[0] == '*' && pat[1] == 0) || (uxc_name[0] && !ml_strcmp(pat, uxc_name))) {
            snap[n].cb = b->uxc_subs[i].cb;
            snap[n].user = b->uxc_subs[i].user;
            n++;
        }
    }
    bus_unlock(b);
    for (uint32_t i = 0; i < n; i++) {
        ((MlBusUxcOverrideCb)snap[i].cb)(uxc_name, ret, 0, snap[i].user);
    }
    return ret;
}

static void bus_ui_drain_run(void) {
    MlBusState *b = bus_state_get();
    if (!b) return;
    BusUxcSnap snap[MLV2_BUS_MAX_UI_DRAIN];
    uint32_t n = 0u;
    bus_lock(b);
    for (uint32_t i = 0; i < MLV2_BUS_MAX_UI_DRAIN; i++) {
        if (!b->ui_drain_subs[i].active) continue;
        snap[n].cb = b->ui_drain_subs[i].cb;
        snap[n].user = b->ui_drain_subs[i].user;
        n++;
    }
    bus_unlock(b);
    for (uint32_t i = 0; i < n; i++) {
        ((MlBusUiDrainCb)snap[i].cb)(snap[i].user);
    }
}

/* ViewManager::dispatchEvent(vm, ev) detour: runs strictly on ui_tid even in Live View
 * and MSC mode. Only MLV2_UI_DRAIN_EVENT triggers ui_drain + widget-free process_reload(). */
static void bus_ui_dispatch_handler(void *vm, void *ev) {
    MlBusState *b = bus_state_get();
    if (!b) return;
    uint32_t event_id = (ev && (uint32_t)ev >= 0x00100000u)
        ? *(const volatile uint32_t *)((uint32_t)ev + 4u)
        : 0u;
    if (event_id == MLV2_UI_DRAIN_EVENT) {
        bus_ui_drain_run();
        Ctx *c = ctx_get();
        if (c && !sd_disabled(c)) {
            int rfd = ml_open(MLV2_RELOAD_REQ, ML_O_RDONLY);
            if (rfd >= 0) {
                ml_close(rfd);
                rescan(c);
                process_reload(c);
                for (uint32_t i = 0; i < c->mod_count; i++) {
                    Mod *m = &c->mods[i];
                    if (m->present != 3) continue;
                    m->present = 1;
                    if (!m->enabled && !m->invalid) {
                        toggle_arg(m, is_action(m) ? 2 : 1);
                        ml_log("auto_on", m->enabled ? m->addr : 0u);
                    }
                }
                ui_api_sync(c);
            }
        }
    }
    ((void (*)(void *, void *))((b->ui_dispatch_hook.tramp_va ? b->ui_dispatch_hook.tramp_va : (uint32_t)b->ui_dispatch_orig_tramp) | 1u))(vm, ev);
}

/* ---- MlBusApi exported methods ---- */
static int bus_sub_add(MlBusState *b, BusSub *table, BusHookSlot *hook, uint8_t orig_tramp[24],
                       const uint32_t entry_stub[2], uint32_t owner, uint8_t phase, int8_t prio,
                       void *cb, void *user) {
    if (!b || !owner || !bus_valid_cb(cb)) return -1;
    if (hook) {
        bus_hook_lock(b);
        int hrc = bus_hook_acquire(hook, orig_tramp, entry_stub);
        bus_hook_unlock(b);
        if (hrc < 0) return hrc;
    }
    bus_lock(b);
    uint32_t free_idx = MLV2_BUS_MAX_SUBS;
    for (uint32_t i = 0; i < MLV2_BUS_MAX_SUBS; i++)
        if (!table[i].active) { free_idx = i; break; }
    if (free_idx >= MLV2_BUS_MAX_SUBS) {
        bus_unlock(b);
        if (hook) { bus_hook_lock(b); bus_hook_release(hook); bus_hook_unlock(b); }
        return -4;
    }
    BusSub *s = &table[free_idx];
    s->owner = owner;
    s->cb = cb;
    s->user = user;
    s->gen = bus_alloc_gen(b);
    s->active = 1u;
    s->prio = prio;
    s->phase = phase;
    s->seq = ++b->next_seq;
    int handle = bus_make_handle(s->gen, free_idx);
    bus_unlock(b);
    return handle;
}

static int bus_sub_del(MlBusState *b, BusSub *table, BusHookSlot *hook, int handle) {
    if (!b || handle <= 0) return -1;
    uint32_t idx = (uint32_t)handle & 0xffu;
    uint16_t gen = (uint16_t)((uint32_t)handle >> 8);
    if (idx >= MLV2_BUS_MAX_SUBS) return -1;
    bus_lock(b);
    BusSub *s = &table[idx];
    if (!s->active || s->gen != gen) { bus_unlock(b); return -1; }
    s->active = 0u;
    s->owner = 0u;
    s->cb = 0;
    s->user = 0;
    bus_unlock(b);
    if (hook) { bus_hook_lock(b); bus_hook_release(hook); bus_hook_unlock(b); }
    return 0;
}

static int bus_ev_subscribe(uint32_t owner, int8_t prio, MlBusEvCb cb, void *user) {
    MlBusState *b = bus_state_get();
    if (!b || !(b->pub.caps & MLV2_BUS_CAP_EV)) return -1;
    return bus_sub_add(b, b->ev_subs, &b->ev_hook, b->ev_orig_tramp, b->ev_entry_stub,
                       owner, 0u, prio, (void *)cb, user);
}

static int bus_ev_unsubscribe(int handle) {
    MlBusState *b = bus_state_get();
    return b ? bus_sub_del(b, b->ev_subs, &b->ev_hook, handle) : -1;
}

static int bus_push_event(uint32_t event_id, uint8_t type, uint8_t flag) {
    Ctx *c = ctx_get();
    if (!c) return 0;
    return push_event_raw(c, event_id, type, flag);
}

static int bus_render_subscribe(uint32_t owner, uint8_t phase, int8_t prio, MlBusRenderCb cb, void *user) {
    MlBusState *b = bus_state_get();
    if (!b || !(b->pub.caps & MLV2_BUS_CAP_RENDER)) return -1;
    if (phase != MLV2_RENDER_BEFORE && phase != MLV2_RENDER_AFTER) return -1;
    return bus_sub_add(b, b->render_subs, &b->render_hook, b->render_orig_tramp, b->render_entry_stub,
                       owner, phase, prio, (void *)cb, user);
}

static int bus_render_unsubscribe(int handle) {
    MlBusState *b = bus_state_get();
    return b ? bus_sub_del(b, b->render_subs, &b->render_hook, handle) : -1;
}

static int bus_ppf_subscribe(uint32_t owner, int8_t prio, MlBusPpfCb cb, void *user) {
    MlBusState *b = bus_state_get();
    if (!b || !(b->pub.caps & MLV2_BUS_CAP_PPF)) return -1;
    return bus_sub_add(b, b->ppf_subs, &b->ppf_hook, b->ppf_orig_tramp, b->ppf_entry_stub,
                       owner, 0u, prio, (void *)cb, user);
}

static int bus_ppf_unsubscribe(int handle) {
    MlBusState *b = bus_state_get();
    return b ? bus_sub_del(b, b->ppf_subs, &b->ppf_hook, handle) : -1;
}

static int bus_touch_subscribe(uint32_t owner, int8_t prio, MlBusTouchCb cb, void *user) {
    MlBusState *b = bus_state_get();
    if (!b) return -1;
    return bus_sub_add(b, b->touch_subs, 0, 0, 0, owner, 0u, prio, (void *)cb, user);
}

static int bus_touch_unsubscribe(int handle) {
    MlBusState *b = bus_state_get();
    return b ? bus_sub_del(b, b->touch_subs, 0, handle) : -1;
}

static uint32_t bus_touch_dispatch(uint32_t kind, int32_t px, int32_t py, int32_t rx, int32_t ry) {
    MlBusState *b = bus_state_get();
    if (!b) return 0u;
    BusSnap snap[MLV2_BUS_MAX_SUBS];
    bus_lock(b);
    uint32_t n = bus_snapshot_sorted(b->touch_subs, snap);
    bus_unlock(b);
    for (uint32_t i = 0; i < n; i++) {
        uint32_t consumed = ((MlBusTouchCb)snap[i].cb)(kind, px, py, rx, ry, snap[i].user);
        if (consumed) return consumed;
    }
    return 0u;
}

static int bus_get_oril_info(MlOrilInfo *out) {
    if (!out) return -1;
    Ctx *c = ctx_get();
    if (!c) return -1;
    ml_memset(out, 0, sizeof(*out));
    int ok = read_oril_id(c);
    out->valid = (uint8_t)(ok ? 1u : 0u);
    out->oril_b8 = c->oril_b8;
    out->oril_bc = c->oril_bc;
    out->oril_aux48 = c->oril_aux48;
    return ok ? 0 : -1;
}

static void bus_init_view_ids(MlBusState *b) {
    if (b->view_ids_ready) return;
    if (b->view_mgr_va < 0x00100000u || (b->view_mgr_va & 3u) != 0u ||
        b->id_gen_get_va < 0x00100000u || (b->id_gen_get_va & 1u) == 0u) return;
    typedef int32_t (*id_gen_fn_t)(const char *);
    id_gen_fn_t fn = (id_gen_fn_t)b->id_gen_get_va;
    /* NUL-separated view names (no pointer table: strictly PIC-safe). */
    const char *live_names =
        "view/STLREC\0view/STL_REC_AUTO\0view/STL_REC_CLASSIC\0view/STL_REC_PNTL\0"
        "view/STL_REC_SCN\0view/STL_REC_SMILE_AUTO\0view/STL_REC_SMILE_CLASSIC\0"
        "view/STL_REC_SMILE_SCN\0view/MOVIE_REC_PATCH\0view/MOV_REC_PATCH\0"
        "view/MOVIE_EXP_MODE\0view/MOTIONVIDEO\0view/INTERVALSHOOT\0"
        "view/PANORAMA_STL\0view/CONT_PRIORITY_EXP_MODE\0view/IRSHOOTING\0";
    const char *block_names =
        "view/GLOBAL_MENU\0view/SETTINGMENUX\0view/BASE_MENU\0view/_KMENU\0"
        "view/FNMENU\0view/QUICK_NAVI\0view/SINGLEPB\0view/SINGLEPB_4K\0"
        "view/INDEX_PLAYBACK\0view/MOVIEPB\0view/ZOOM_PB\0view/OPEN_PLAYBACK\0"
        "view/PANORAMAPB\0view/3DPB\0view/PLAYING_MEDIA\0view/MODE_DIAL_GUIDE\0"
        "view/DRIVE_MODE\0view/CAMERA_AF_MODE\0view/COMMON_DEDICATED_SCREEN_BASE\0"
        "view/EXECUTECONFIRMDLG\0view/FOCUSMODE\0view/USBAUTO\0"
        "view/USBMASSSTORAGE\0view/USBMTP\0"
        "view/FOCUS_MAGNIFICATION\0view/FOCUS_MAGNIFICATION_MOVIE\0view/CUSTOM_WB\0"
        "view/RECALLSHOOTSET\0view/AUTO_POWER_OFF\0view/DUMMY_BLACK\0"
        "view/CAUTION\0view/FORMAT\0view/HARDKEYMENU_MOVIE\0view/HARDKEYMENU_STILL\0"
        "view/ISOSENSITIVITY\0view/WHITEBALANCE\0view/EXPOSURE_COMPENSATION\0"
        "view/PICTUREPROFILE\0view/CREATIVE_STYLE\0view/SEND_TO_SMARTPHONE\0"
        "view/REMOTE_CAMERA_CONTROL\0view/USBREMOTEPC\0";
    b->n_live_views = 0u;
    b->n_block_views = 0u;
    for (const char *p = live_names; *p && b->n_live_views < BUS_MAX_LIVE_VIEWS; ) {
        int32_t id = fn(p);
        if (id > 0) b->live_view_ids[b->n_live_views++] = id;
        while (*p) p++;
        p++;
    }
    for (const char *p = block_names; *p && b->n_block_views < BUS_MAX_BLOCK_VIEWS; ) {
        int32_t id = fn(p);
        if (id > 0) b->block_view_ids[b->n_block_views++] = id;
        while (*p) p++;
        p++;
    }
    b->view_ids_ready = 1u;
}

static int bus_query_live_view(void) {
    MlBusState *b = bus_state_get();
    if (!b || !(b->pub.caps & MLV2_BUS_CAP_VIEW)) return -1;
    if (!b->view_ids_ready) bus_init_view_ids(b);
    if (!b->view_ids_ready || !b->n_live_views) return -1;
    uint32_t vm = *(const volatile uint32_t *)b->view_mgr_va;
    if (vm < 0x00100000u || (vm & 3u) != 0u) return -1;
    int32_t count = *(const volatile int32_t *)vm;
    uint32_t slots = *(const volatile uint32_t *)(vm + 0x20u);
    if (count <= 0 || count > 64 || slots < 0x00100000u || (slots & 3u) != 0u) return -1;
    /* Topmost-category-wins: Live View is active iff last_live > last_block
     * (so USB views sitting BELOW Live View in PC Remote mode still return 1). */
    int32_t last_live = -1, last_block = -1;
    for (int32_t i = 0; i < count; i++) {
        uint32_t slot = slots + (uint32_t)i * 16u;
        uint32_t view_ptr = *(const volatile uint32_t *)(slot + 4u);
        if (!view_ptr) continue;
        int32_t vid = *(const volatile int32_t *)(slot + 8u);
        for (uint32_t k = 0; k < b->n_block_views; k++) {
            if (vid == b->block_view_ids[k]) { last_block = i; break; }
        }
        for (uint32_t k = 0; k < b->n_live_views; k++) {
            if (vid == b->live_view_ids[k]) { last_live = i; break; }
        }
    }
    return (last_live >= 0 && last_live > last_block) ? 1 : 0;
}

static void *bus_get_widget(uint32_t group_id, uint32_t layout_id, uint32_t widget_id, uint32_t *err_out) {
    MlBusState *b = bus_state_get();
    uint32_t err = ~0u;
    if (!b || !b->wgt_lookup_va) {
        if (err_out) *err_out = err;
        return 0;
    }
    typedef void *(*wgt_lookup_t)(uint32_t, uint32_t, uint32_t, uint32_t *);
    void *w = ((wgt_lookup_t)b->wgt_lookup_va)(group_id, layout_id, widget_id, &err);
    if (err_out) *err_out = err;
    return err ? 0 : w;
}

static int bus_set_label_text(void *label, const char *text) {
    if ((uint32_t)label < 0x00100000u || !text) return -1;
    ((void (*)(void *, const char *))VIEW(MLV2_SET_TEXT))(label, text);
    return 0;
}

static int bus_set_widget_mode(void *widget, int mode) {
    if ((uint32_t)widget < 0x00100000u) return -1;
    ((void (*)(void *, int))VIEW(MLV2_SET_MODE))(widget, mode);
    return 0;
}

static int bus_uxc_register_override(uint32_t owner, const char *uxc_name, MlBusUxcOverrideCb cb, void *user) {
    MlBusState *b = bus_state_get();
    if (!b || !(b->pub.caps & MLV2_BUS_CAP_UXC) || !owner || !uxc_name || !uxc_name[0] || !bus_valid_cb((void *)cb)) return -1;
    uint32_t nlen = 0u;
    while (uxc_name[nlen] && nlen < 32u) nlen++;
    if (nlen >= 32u) return -1;
    bus_lock(b);
    uint32_t free_idx = MLV2_BUS_MAX_SUBS;
    for (uint32_t i = 0; i < MLV2_BUS_MAX_SUBS; i++)
        if (!b->uxc_subs[i].active) { free_idx = i; break; }
    if (free_idx >= MLV2_BUS_MAX_SUBS) { bus_unlock(b); return -4; }
    if (b->uxc_hook.target) {
        int hrc = bus_hook_acquire(&b->uxc_hook, b->uxc_orig_tramp, b->uxc_entry_stub);
        if (hrc < 0) { bus_unlock(b); return hrc; }
    }
    BusUxcSub *u = &b->uxc_subs[free_idx];
    u->owner = owner;
    u->cb = (void *)cb;
    u->user = user;
    u->gen = bus_alloc_gen(b);
    u->active = 1u;
    ml_memset(u->name, 0, sizeof(u->name));
    ml_memcpy(u->name, uxc_name, nlen);
    int handle = bus_make_handle(u->gen, free_idx);
    bus_unlock(b);
    return handle;
}

static int bus_uxc_unregister_override(int handle) {
    MlBusState *b = bus_state_get();
    if (!b || handle <= 0) return -1;
    uint32_t idx = (uint32_t)handle & 0xffu;
    uint16_t gen = (uint16_t)((uint32_t)handle >> 8);
    if (idx >= MLV2_BUS_MAX_SUBS) return -1;
    bus_lock(b);
    BusUxcSub *u = &b->uxc_subs[idx];
    if (!u->active || u->gen != gen) { bus_unlock(b); return -1; }
    u->active = 0u;
    u->owner = 0u;
    u->cb = 0;
    u->user = 0;
    ml_memset(u->name, 0, sizeof(u->name));
    if (b->uxc_hook.target) bus_hook_release(&b->uxc_hook);
    bus_unlock(b);
    return 0;
}

static int bus_ui_drain_register(uint32_t owner, MlBusUiDrainCb cb, void *user) {
    MlBusState *b = bus_state_get();
    if (!b || !owner || !bus_valid_cb((void *)cb)) return -1;
    bus_lock(b);
    uint32_t free_idx = MLV2_BUS_MAX_UI_DRAIN;
    for (uint32_t i = 0; i < MLV2_BUS_MAX_UI_DRAIN; i++)
        if (!b->ui_drain_subs[i].active) { free_idx = i; break; }
    if (free_idx >= MLV2_BUS_MAX_UI_DRAIN) { bus_unlock(b); return -4; }
    if (b->ui_dispatch_hook.target) {
        int hrc = bus_hook_acquire(&b->ui_dispatch_hook, b->ui_dispatch_orig_tramp, b->ui_dispatch_entry_stub);
        if (hrc < 0) b->pub.caps &= ~MLV2_BUS_CAP_UI_DISPATCH;
    }
    BusUiDrainSub *s = &b->ui_drain_subs[free_idx];
    s->owner = owner;
    s->cb = (void *)cb;
    s->user = user;
    s->gen = bus_alloc_gen(b);
    s->active = 1u;
    int handle = bus_make_handle(s->gen, free_idx);
    bus_unlock(b);
    return handle;
}

static int bus_ui_drain_unregister(int handle) {
    MlBusState *b = bus_state_get();
    if (!b || handle <= 0) return -1;
    uint32_t idx = (uint32_t)handle & 0xffu;
    uint16_t gen = (uint16_t)((uint32_t)handle >> 8);
    if (idx >= MLV2_BUS_MAX_UI_DRAIN) return -1;
    bus_lock(b);
    BusUiDrainSub *s = &b->ui_drain_subs[idx];
    if (!s->active || s->gen != gen) { bus_unlock(b); return -1; }
    s->active = 0u;
    s->owner = 0u;
    s->cb = 0;
    s->user = 0;
    if (b->ui_dispatch_hook.refcount > 0u) bus_hook_release(&b->ui_dispatch_hook);
    bus_unlock(b);
    return 0;
}

static int bus_raw_input_subscribe(uint32_t owner, int8_t prio, MlBusRawInputCb cb, void *user) {
    MlBusState *b = bus_state_get();
    if (!b || !(b->pub.caps & MLV2_BUS_CAP_RAW_INPUT)) return -1;
    return bus_sub_add(b, b->raw_input_subs, &b->raw_input_hook, b->raw_input_orig_tramp,
                       b->raw_input_entry_stub, owner, 0u, prio, (void *)cb, user);
}

static int bus_raw_input_unsubscribe(int handle) {
    MlBusState *b = bus_state_get();
    return b ? bus_sub_del(b, b->raw_input_subs, &b->raw_input_hook, handle) : -1;
}

static int bus_bkup_ovr_set(uint32_t owner, uint32_t bk4_id, const void *data, uint8_t len, uint8_t flags) {
    MlBusState *b = bus_state_get();
    if (!b || !(b->pub.caps & MLV2_BUS_CAP_BKUP_OVR) || !owner || !data || len == 0u || len > 8u) return -1;
    bus_lock(b);
    uint32_t slot = MLV2_BUS_MAX_BKUP_OVR;
    for (uint32_t i = 0; i < MLV2_BUS_MAX_BKUP_OVR; i++) {
        if (b->bkup_ovrs[i].active && b->bkup_ovrs[i].bk4_id == bk4_id && b->bkup_ovrs[i].owner == owner) {
            slot = i;
            break;
        }
        if (!b->bkup_ovrs[i].active && slot == MLV2_BUS_MAX_BKUP_OVR) slot = i;
    }
    if (slot >= MLV2_BUS_MAX_BKUP_OVR) { bus_unlock(b); return -4; }
    int was_active = b->bkup_ovrs[slot].active;
    bus_unlock(b);
    if (!was_active) {
        bus_hook_lock(b);
        int hrc = bus_hook_acquire(&b->bkup_read_hook, b->bkup_read_orig_tramp, b->bkup_read_entry_stub);
        bus_hook_unlock(b);
        if (hrc < 0) return hrc;
    }
    bus_lock(b);
    BusBkupOvr *o = &b->bkup_ovrs[slot];
    o->owner = owner;
    o->bk4_id = bk4_id;
    o->len = len;
    o->flags = flags;
    ml_memcpy(o->data, data, len);
    if (!o->active) {
        o->active = 1u;
        __atomic_add_fetch(&b->bkup_active_count, 1u, __ATOMIC_RELEASE);
    }
    bus_unlock(b);
    return 0;
}

static int bus_bkup_ovr_clear(uint32_t owner, uint32_t bk4_id) {
    MlBusState *b = bus_state_get();
    if (!b || !owner) return -1;
    uint32_t cleared = 0u;
    bus_lock(b);
    for (uint32_t i = 0; i < MLV2_BUS_MAX_BKUP_OVR; i++) {
        if (b->bkup_ovrs[i].active && b->bkup_ovrs[i].owner == owner &&
            (!bk4_id || b->bkup_ovrs[i].bk4_id == bk4_id)) {
            b->bkup_ovrs[i].active = 0u;
            b->bkup_ovrs[i].owner = 0u;
            b->bkup_ovrs[i].bk4_id = 0u;
            __atomic_sub_fetch(&b->bkup_active_count, 1u, __ATOMIC_RELEASE);
            cleared++;
        }
    }
    bus_unlock(b);
    if (cleared) {
        bus_hook_lock(b);
        for (uint32_t k = 0; k < cleared; k++) bus_hook_release(&b->bkup_read_hook);
        bus_hook_unlock(b);
    }
    return (int)cleared;
}

static int bus_modal_try_acquire(uint32_t owner) {
    MlBusState *b = bus_state_get();
    if (!b || !owner) return 0;
    uint32_t exp = 0u;
    if (__atomic_compare_exchange_n(&b->modal_owner, &exp, owner, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        return 1;
    return exp == owner ? 1 : 0;
}

static int bus_modal_release(uint32_t owner) {
    MlBusState *b = bus_state_get();
    if (!b || !owner) return 0;
    uint32_t exp = owner;
    return __atomic_compare_exchange_n(&b->modal_owner, &exp, 0u, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE) ? 1 : 0;
}

static uint32_t bus_modal_get_owner(void) {
    MlBusState *b = bus_state_get();
    return b ? __atomic_load_n(&b->modal_owner, __ATOMIC_ACQUIRE) : 0u;
}

static int bus_capture_try_acquire(uint32_t owner) {
    MlBusState *b = bus_state_get();
    if (!b || !owner) return 0;
    uint32_t exp = 0u;
    if (__atomic_compare_exchange_n(&b->capture_owner, &exp, owner, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
        return 1;
    return exp == owner ? 1 : 0;
}

static int bus_capture_release(uint32_t owner) {
    MlBusState *b = bus_state_get();
    if (!b || !owner) return 0;
    uint32_t exp = owner;
    return __atomic_compare_exchange_n(&b->capture_owner, &exp, 0u, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE) ? 1 : 0;
}

static uint32_t bus_capture_get_owner(void) {
    MlBusState *b = bus_state_get();
    return b ? __atomic_load_n(&b->capture_owner, __ATOMIC_ACQUIRE) : 0u;
}

static int bus_query_panel_dev(void) {
    MlBusState *b = bus_state_get();
    if (!b || !b->panel_dev_va) return 0;
    return ((int (*)(void))b->panel_dev_va)();
}

static int bus_query_classic_disp(void) {
    MlBusState *b = bus_state_get();
    if (!b || !b->classic_disp_va) return 0;
    return (int)__atomic_load_n(&b->classic_disp_cached, __ATOMIC_ACQUIRE);
}

static int bus_query_fn_menu(void) {
    MlBusState *b = bus_state_get();
    if (!b || !b->fn_menu_va) return 0;
    return ((int (*)(void))b->fn_menu_va)();
}

static uint32_t bus_cleanup_owner(uint32_t owner) {
    MlBusState *b = bus_state_get();
    if (!b || !owner) return 0u;
    uint32_t removed = 0u;
    uint32_t rel_ev = 0u, rel_ren = 0u, rel_ppf = 0u, rel_uxc = 0u, rel_ui = 0u, rel_ri = 0u, rel_bk = 0u;
    uint32_t exp_m = owner, exp_c = owner;
    __atomic_compare_exchange_n(&b->modal_owner, &exp_m, 0u, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    __atomic_compare_exchange_n(&b->capture_owner, &exp_c, 0u, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    bus_lock(b);
    for (uint32_t i = 0; i < MLV2_BUS_MAX_SUBS; i++) {
        if (b->ev_subs[i].active && b->ev_subs[i].owner == owner) {
            b->ev_subs[i].active = 0u; b->ev_subs[i].owner = 0u; b->ev_subs[i].cb = 0;
            rel_ev++; removed++;
        }
        if (b->render_subs[i].active && b->render_subs[i].owner == owner) {
            b->render_subs[i].active = 0u; b->render_subs[i].owner = 0u; b->render_subs[i].cb = 0;
            rel_ren++; removed++;
        }
        if (b->ppf_subs[i].active && b->ppf_subs[i].owner == owner) {
            b->ppf_subs[i].active = 0u; b->ppf_subs[i].owner = 0u; b->ppf_subs[i].cb = 0;
            rel_ppf++; removed++;
        }
        if (b->touch_subs[i].active && b->touch_subs[i].owner == owner) {
            b->touch_subs[i].active = 0u; b->touch_subs[i].owner = 0u; b->touch_subs[i].cb = 0;
            removed++;
        }
        if (b->raw_input_subs[i].active && b->raw_input_subs[i].owner == owner) {
            b->raw_input_subs[i].active = 0u; b->raw_input_subs[i].owner = 0u; b->raw_input_subs[i].cb = 0;
            rel_ri++; removed++;
        }
        if (b->uxc_subs[i].active && b->uxc_subs[i].owner == owner) {
            b->uxc_subs[i].active = 0u; b->uxc_subs[i].owner = 0u; b->uxc_subs[i].cb = 0;
            ml_memset(b->uxc_subs[i].name, 0, sizeof(b->uxc_subs[i].name));
            rel_uxc++; removed++;
        }
    }
    for (uint32_t i = 0; i < MLV2_BUS_MAX_UI_DRAIN; i++) {
        if (b->ui_drain_subs[i].active && b->ui_drain_subs[i].owner == owner) {
            b->ui_drain_subs[i].active = 0u; b->ui_drain_subs[i].owner = 0u; b->ui_drain_subs[i].cb = 0;
            rel_ui++; removed++;
        }
    }
    for (uint32_t i = 0; i < MLV2_BUS_MAX_BKUP_OVR; i++) {
        if (b->bkup_ovrs[i].active && b->bkup_ovrs[i].owner == owner) {
            b->bkup_ovrs[i].active = 0u; b->bkup_ovrs[i].owner = 0u; b->bkup_ovrs[i].bk4_id = 0u;
            __atomic_sub_fetch(&b->bkup_active_count, 1u, __ATOMIC_RELEASE);
            rel_bk++; removed++;
        }
    }
    bus_unlock(b);
    if (rel_ev || rel_ren || rel_ppf || rel_uxc || rel_ui || rel_ri || rel_bk) {
        bus_hook_lock(b);
        while (rel_ev--)  bus_hook_release(&b->ev_hook);
        while (rel_ren--) bus_hook_release(&b->render_hook);
        while (rel_ppf--) bus_hook_release(&b->ppf_hook);
        while (rel_uxc--) if (b->uxc_hook.target) bus_hook_release(&b->uxc_hook);
        while (rel_ui--)  if (b->ui_dispatch_hook.refcount > 0u) bus_hook_release(&b->ui_dispatch_hook);
        while (rel_ri--)  if (b->raw_input_hook.target) bus_hook_release(&b->raw_input_hook);
        while (rel_bk--)  if (b->bkup_read_hook.target) bus_hook_release(&b->bkup_read_hook);
        bus_hook_unlock(b);
    }
    if (removed) ml_log("bus_cleanup", removed);
    return removed;
}

static void bus_resolve_targets(Ctx *c, MlBusState *b, int check_v1_busy) {
    /* Verified 12-byte Thumb-2 prologues across CXD90045 targets (bionz-preset/src/lib.rs). */
    static const uint8_t orig_ev[12]     = { 0x2d, 0xe9, 0xf0, 0x41, 0x84, 0xb0, 0x04, 0x46, 0x02, 0xaf, 0x08, 0x46 };
    static const uint8_t orig_render[12] = { 0x2d, 0xe9, 0xf0, 0x47, 0x00, 0xf1, 0x08, 0x08, 0x00, 0xaf, 0x04, 0x46 };
    static const uint8_t orig_ppf[12]    = { 0x2d, 0xe9, 0xf0, 0x41, 0x84, 0xb0, 0x05, 0x46, 0x04, 0xaf, 0x03, 0x6b };
    static const uint8_t orig_uxc[12]    = { 0x2d, 0xe9, 0xf0, 0x47, 0x86, 0xb0, 0x05, 0x46, 0x02, 0xaf, 0x08, 0x46 };
    static const uint8_t orig_ui_disp[12] = { 0xf0, 0xb5, 0xc1, 0xb0, 0x04, 0x46, 0x00, 0xaf, 0x0d, 0x46, 0xa1, 0x64 };
    static const uint8_t orig_raw_input[12] = { 0xb0, 0xb5, 0x84, 0xb0, 0x0d, 0x46, 0x04, 0xaf, 0x14, 0x46, 0x09, 0x6a };
    static const uint8_t orig_bkup_read[14] = { 0x80, 0xb5, 0x84, 0xb0, 0x02, 0xaf, 0x07, 0xf1, 0x08, 0x03, 0x4f, 0xf0, 0xff, 0x32 };
    if (!b->ev_hook.installed)          { b->ev_hook.patch_size = 12u; ml_memcpy(b->ev_hook.orig, orig_ev, 12u); }
    if (!b->render_hook.installed)      { b->render_hook.patch_size = 12u; ml_memcpy(b->render_hook.orig, orig_render, 12u); }
    if (!b->ppf_hook.installed)         { b->ppf_hook.patch_size = 12u; ml_memcpy(b->ppf_hook.orig, orig_ppf, 12u); }
    if (!b->uxc_hook.installed)         { b->uxc_hook.patch_size = 12u; ml_memcpy(b->uxc_hook.orig, orig_uxc, 12u); }
    if (!b->ui_dispatch_hook.installed) { b->ui_dispatch_hook.patch_size = 12u; ml_memcpy(b->ui_dispatch_hook.orig, orig_ui_disp, 12u); }
    if (!b->raw_input_hook.installed)   { b->raw_input_hook.patch_size = 12u; ml_memcpy(b->raw_input_hook.orig, orig_raw_input, 12u); }
    if (!b->bkup_read_hook.installed)   { b->bkup_read_hook.patch_size = 14u; ml_memcpy(b->bkup_read_hook.orig, orig_bkup_read, 14u); }

    uint32_t ev_off = 0u, render_off = 0u, ppf_off = 0u, uxc_off = 0u, ui_disp_off = 0u;
    uint32_t raw_input_off = 0u, ev_dtor_off = 0u, op_del_off = 0u;
    uint32_t vm_off = 0u, idg_off = 0u, wgt_off = 0u;
    uint32_t panel_dev_off = 0u, classic_disp_off = 0u, fn_menu_off = 0u;
    uint32_t bkup_read_off = 0u;
    if (core_libobj_ok) {
        uint32_t lo = REF_LIBOBJ_BASE + core_libobj_bias;
#if defined(MLV2_TARGET_ILCE6400A)
        (void)c;
        ev_off = 0x00836c48u;
        vm_off = 0x01405a98u;
        wgt_off = 0x005b2e1bu;
#elif defined(MLV2_TARGET_A6100)
        (void)c;
        ev_off = 0x00842528u;
        vm_off = 0x01425dacu;
        wgt_off = 0x005ca7dfu;
#elif defined(MLV2_TARGET_A7C)
        (void)c;
        ev_off = 0x0089a0bcu;
        vm_off = 0x01488fdcu;
        wgt_off = 0x005f7273u;
#elif defined(MLV2_TARGET_A7C_203)
        (void)c;
        ev_off = 0x008a1894u;
        render_off = 0x006f6e0eu;
        ppf_off = 0x00774ff0u;
        uxc_off = 0x008539ecu;
        ui_disp_off = 0x008a2d8cu;
        raw_input_off = 0x008c2490u;
        ev_dtor_off = 0x008a033fu;
        op_del_off = 0x0010a278u;
        vm_off = 0x0148d34cu;
        idg_off = 0x0015193bu;
        wgt_off = 0x005f05efu;
        panel_dev_off = 0x00473f71u;
        classic_disp_off = 0x004a1641u;
        fn_menu_off = 0x004a487du;
        bkup_read_off = 0x00001204u;
#elif defined(MLV2_TARGET_ILCE7M3)
        (void)c;
        ev_off = 0x00863f88u;
        render_off = 0x006badfeu;
        ppf_off = 0x0073a100u;
        uxc_off = 0x008161ccu;
        ui_disp_off = 0x00865474u;
        vm_off = 0x013289f4u;
        idg_off = 0x0014518du;
        wgt_off = 0x005bc42fu;
#elif defined(MLV2_TARGET_ILCE7RM3A)
        (void)c;
        ev_off = 0x0082e648u;
        vm_off = 0x012d4d1cu;
        wgt_off = 0x005a6d6bu;
#elif defined(MLV2_TARGET_ZVE10)
        (void)c;
        ev_off = 0x008a1794u;
        vm_off = 0x014921d4u;
        wgt_off = 0x005f05afu;
#elif defined(MLV2_TARGET_ILCE7RM4A)
        (void)c;
        ev_off = 0x008ae1d8u;
        render_off = 0x00700d4au;
        ppf_off = 0x00781cc0u;
        vm_off = 0x01471284u;
        idg_off = 0x001527e7u;
        wgt_off = 0x005fd38fu;
#else
        /* ILCE-6400 2.00: runtime ORIL disambiguation between 8.2.5.7 and 8.2.6.0 (fail-closed if unknown). */
        int have_oril = read_oril_id(c);
        if (have_oril && c->oril_b8 == ORIL_B8_A6400_8257) {
            ev_off = 0x00842598u;
            render_off = 0x0070ab9au;
            ppf_off = 0x0072b430u;
            uxc_off = 0x0079dcf4u;
            ui_disp_off = 0x00843a84u;
            vm_off = 0x01424eacu;
            idg_off = 0x00402db5u;
            wgt_off = 0x005ca857u;
        } else if (!have_oril || c->oril_b8 == ORIL_B8_A6400_8260) {
            ev_off = 0x00842528u;
            render_off = 0x0070ab22u;
            ppf_off = 0x0072b3c0u;
            vm_off = 0x014257ecu;
            idg_off = 0x00402d3du;
            wgt_off = 0x005ca7dfu;
        }
#endif
        if (!b->ev_hook.installed)          b->ev_hook.target          = ev_off        ? (lo + ev_off)        : 0u;
        if (!b->render_hook.installed)      b->render_hook.target      = render_off    ? (lo + render_off)    : 0u;
        if (!b->ppf_hook.installed)         b->ppf_hook.target         = ppf_off       ? (lo + ppf_off)       : 0u;
        if (!b->uxc_hook.installed)         b->uxc_hook.target         = uxc_off       ? (lo + uxc_off)       : 0u;
        if (!b->ui_dispatch_hook.installed) b->ui_dispatch_hook.target = ui_disp_off   ? (lo + ui_disp_off)   : 0u;
        if (!b->raw_input_hook.installed)   b->raw_input_hook.target   = raw_input_off ? (lo + raw_input_off) : 0u;
        b->view_mgr_va     = vm_off           ? (lo + vm_off)                          : 0u;
        b->id_gen_get_va   = idg_off          ? (lo + idg_off)                         : 0u;
        b->wgt_lookup_va   = wgt_off          ? (lo + wgt_off)                         : 0u;
        b->ev_dtor_va      = ev_dtor_off      ? (lo + ev_dtor_off)                     : 0u;
        b->op_delete_va    = op_del_off       ? (lo + op_del_off)                      : 0u;
        b->panel_dev_va    = panel_dev_off    ? (VIEW(MLV2_REF_VIEW_BASE + panel_dev_off))    : 0u;
        b->classic_disp_va = classic_disp_off ? (VIEW(MLV2_REF_VIEW_BASE + classic_disp_off)) : 0u;
        b->fn_menu_va      = fn_menu_off      ? (VIEW(MLV2_REF_VIEW_BASE + fn_menu_off))      : 0u;
    } else {
        if (!b->ev_hook.installed)          b->ev_hook.target = 0u;
        if (!b->render_hook.installed)      b->render_hook.target = 0u;
        if (!b->ppf_hook.installed)         b->ppf_hook.target = 0u;
        if (!b->uxc_hook.installed)         b->uxc_hook.target = 0u;
        if (!b->ui_dispatch_hook.installed) b->ui_dispatch_hook.target = 0u;
        if (!b->raw_input_hook.installed)   b->raw_input_hook.target = 0u;
        b->view_mgr_va = 0u;
        b->id_gen_get_va = 0u;
        b->wgt_lookup_va = 0u;
        b->ev_dtor_va = 0u;
        b->op_delete_va = 0u;
        b->panel_dev_va = 0u;
        b->classic_disp_va = 0u;
        b->fn_menu_va = 0u;
    }
    if (!b->bkup_read_hook.installed) {
        b->bkup_read_hook.target = 0u;
        if (bkup_read_off) {
            SmodRelocLib bklib;
            ml_memset(&bklib, 0, sizeof(bklib));
            ml_memcpy(bklib.name, "libbackup.so", 13);
            uint32_t bkbase = 0u;
            if (maps_bases(&bklib, 1u, &bkbase) && bkbase)
                b->bkup_read_hook.target = bkbase + bkup_read_off;
        }
    }
    uint32_t caps = MLV2_BUS_CAP_TOUCH;
    uint32_t busy_mask = 0u;
    if (b->ev_hook.target) {
        if (!check_v1_busy || b->ev_hook.installed || ml_memcmp((void *)b->ev_hook.target, b->ev_hook.orig, 12u) == 0)
            caps |= MLV2_BUS_CAP_EV;
        else
            busy_mask |= MLV2_BUS_CAP_EV;
    }
    if (b->render_hook.target) {
        if (!check_v1_busy || b->render_hook.installed || ml_memcmp((void *)b->render_hook.target, b->render_hook.orig, 12u) == 0)
            caps |= MLV2_BUS_CAP_RENDER;
        else
            busy_mask |= MLV2_BUS_CAP_RENDER;
    }
    if (b->ppf_hook.target) {
        if (!check_v1_busy || b->ppf_hook.installed || ml_memcmp((void *)b->ppf_hook.target, b->ppf_hook.orig, 12u) == 0)
            caps |= MLV2_BUS_CAP_PPF;
        else
            busy_mask |= MLV2_BUS_CAP_PPF;
    }
    if (b->uxc_hook.target) caps |= MLV2_BUS_CAP_UXC;
    if (b->ui_dispatch_hook.target) {
        if (!check_v1_busy || b->ui_dispatch_hook.installed ||
            ml_memcmp((void *)b->ui_dispatch_hook.target, b->ui_dispatch_hook.orig, 12u) == 0)
            caps |= MLV2_BUS_CAP_UI_DISPATCH;
        else
            busy_mask |= MLV2_BUS_CAP_UI_DISPATCH;
    }
    if (b->raw_input_hook.target) {
        if (!check_v1_busy || b->raw_input_hook.installed ||
            ml_memcmp((void *)b->raw_input_hook.target, b->raw_input_hook.orig, 12u) == 0)
            caps |= MLV2_BUS_CAP_RAW_INPUT;
        else
            busy_mask |= MLV2_BUS_CAP_RAW_INPUT;
    }
    if (b->bkup_read_hook.target) {
        if (!check_v1_busy || b->bkup_read_hook.installed ||
            ml_memcmp((void *)b->bkup_read_hook.target, b->bkup_read_hook.orig, 14u) == 0)
            caps |= MLV2_BUS_CAP_BKUP_OVR;
        else
            busy_mask |= MLV2_BUS_CAP_BKUP_OVR;
    }
    if (busy_mask) ml_log("bus_site_busy", busy_mask);
    if (b->view_mgr_va && b->id_gen_get_va && b->wgt_lookup_va) caps |= MLV2_BUS_CAP_VIEW;
    b->pub.caps = caps;
}

static void bus_init(ShimState *s, Ctx *c) {
    /* Reference bus_cap_marker so it is guaranteed present in core.bin. */
    uint32_t marker_magic = ((uint32_t)(uint8_t)bus_cap_marker[0]) |
                            ((uint32_t)(uint8_t)bus_cap_marker[1] << 8) |
                            ((uint32_t)(uint8_t)bus_cap_marker[2] << 16) |
                            ((uint32_t)(uint8_t)bus_cap_marker[3] << 24);
    MlBusState *b = (s->bus_api_magic == MLV2_BUS_API_MAGIC) ? (MlBusState *)s->bus_api : 0;
    MlBusStateV2 *old_v2 = 0;
    int upgraded_from_v1 = 0;
    /* MlBusApi grew and MlBusState shifted offsets in BUS1 v2 and v3: never reuse an older
     * MlBusState in place. Keep the old page mapped and allocate a clean v3 8 KiB block.
     * For BUS1 v2 -> v3, migrate all 5 hook slots, trampolines, and subscriber tables into
     * the new v3 block, then redirect old_v2->*_entry_stub[1] to the v3 handlers so live
     * hooks installed in .text never call into an old handler reading shifted v3 offsets. */
    if (!b || b->pub.version != MLV2_BUS_API_VER) {
        if (b) {
            ml_log("bus_upgrade", b->pub.version);
            if (b->pub.version == 2u) {
                old_v2 = (MlBusStateV2 *)b;
            } else {
                upgraded_from_v1 = 1;
            }
        }
        b = (MlBusState *)ml_mmap_rwx(MLV2_BUS_STATE_BYTES);
        if (!b) return;
        ml_memset(b, 0, sizeof(*b));
        if (old_v2) {
            bus_copy_v2_hook(&b->ev_hook, &old_v2->ev_hook, b->ev_orig_tramp, old_v2->ev_orig_tramp);
            bus_copy_v2_hook(&b->render_hook, &old_v2->render_hook, b->render_orig_tramp, old_v2->render_orig_tramp);
            bus_copy_v2_hook(&b->ppf_hook, &old_v2->ppf_hook, b->ppf_orig_tramp, old_v2->ppf_orig_tramp);
            bus_copy_v2_hook(&b->uxc_hook, &old_v2->uxc_hook, b->uxc_orig_tramp, old_v2->uxc_orig_tramp);
            bus_copy_v2_hook(&b->ui_dispatch_hook, &old_v2->ui_dispatch_hook, b->ui_dispatch_orig_tramp, old_v2->ui_dispatch_orig_tramp);
            ml_memcpy(b->ev_subs, old_v2->ev_subs, sizeof(old_v2->ev_subs));
            ml_memcpy(b->render_subs, old_v2->render_subs, sizeof(old_v2->render_subs));
            ml_memcpy(b->ppf_subs, old_v2->ppf_subs, sizeof(old_v2->ppf_subs));
            ml_memcpy(b->touch_subs, old_v2->touch_subs, sizeof(old_v2->touch_subs));
            ml_memcpy(b->uxc_subs, old_v2->uxc_subs, sizeof(old_v2->uxc_subs));
            ml_memcpy(b->ui_drain_subs, old_v2->ui_drain_subs, sizeof(old_v2->ui_drain_subs));
            b->next_seq = old_v2->next_seq;
            b->next_gen = old_v2->next_gen;
            ml_flush_all((uint32_t)b->ev_orig_tramp, (uint32_t)&b->bkup_read_orig_tramp[24]);
        }
    }
    b->ev_entry_stub[0]          = 0xf000f8dfu;
    b->ev_entry_stub[1]          = (uint32_t)bus_ev_handler | 1u;
    b->render_entry_stub[0]      = 0xf000f8dfu;
    b->render_entry_stub[1]      = (uint32_t)bus_render_handler | 1u;
    b->ppf_entry_stub[0]         = 0xf000f8dfu;
    b->ppf_entry_stub[1]         = (uint32_t)bus_ppf_handler | 1u;
    b->uxc_entry_stub[0]         = 0xf000f8dfu;
    b->uxc_entry_stub[1]         = (uint32_t)bus_uxc_handler | 1u;
    b->ui_dispatch_entry_stub[0] = 0xf000f8dfu;
    b->ui_dispatch_entry_stub[1] = (uint32_t)bus_ui_dispatch_handler | 1u;
    b->raw_input_entry_stub[0]   = 0xf000f8dfu;
    b->raw_input_entry_stub[1]   = (uint32_t)bus_raw_input_handler | 1u;
    b->bkup_read_entry_stub[0]   = 0xf000f8dfu;
    b->bkup_read_entry_stub[1]   = (uint32_t)bus_bkup_read_handler | 1u;
    ml_flush_all((uint32_t)b->ev_entry_stub, (uint32_t)&b->bkup_read_entry_stub[2]);

    b->pub.magic                   = marker_magic;
    b->pub.version                 = MLV2_BUS_API_VER;
    b->pub.ev_subscribe            = bus_ev_subscribe;
    b->pub.ev_unsubscribe          = bus_ev_unsubscribe;
    b->pub.push_event              = bus_push_event;
    b->pub.render_subscribe        = bus_render_subscribe;
    b->pub.render_unsubscribe      = bus_render_unsubscribe;
    b->pub.ppf_subscribe           = bus_ppf_subscribe;
    b->pub.ppf_unsubscribe         = bus_ppf_unsubscribe;
    b->pub.touch_subscribe         = bus_touch_subscribe;
    b->pub.touch_unsubscribe       = bus_touch_unsubscribe;
    b->pub.touch_dispatch          = bus_touch_dispatch;
    b->pub.get_oril_info           = bus_get_oril_info;
    b->pub.query_live_view         = bus_query_live_view;
    b->pub.get_widget              = bus_get_widget;
    b->pub.set_label_text          = bus_set_label_text;
    b->pub.set_widget_mode         = bus_set_widget_mode;
    b->pub.uxc_register_override   = bus_uxc_register_override;
    b->pub.uxc_unregister_override = bus_uxc_unregister_override;
    b->pub.cleanup_owner           = bus_cleanup_owner;
    b->pub.ui_drain_register       = bus_ui_drain_register;
    b->pub.ui_drain_unregister     = bus_ui_drain_unregister;
    b->pub.raw_input_subscribe     = bus_raw_input_subscribe;
    b->pub.raw_input_unsubscribe   = bus_raw_input_unsubscribe;
    b->pub.bkup_ovr_set            = bus_bkup_ovr_set;
    b->pub.bkup_ovr_clear          = bus_bkup_ovr_clear;
    b->pub.modal_try_acquire       = bus_modal_try_acquire;
    b->pub.modal_release           = bus_modal_release;
    b->pub.modal_get_owner         = bus_modal_get_owner;
    b->pub.capture_try_acquire     = bus_capture_try_acquire;
    b->pub.capture_release         = bus_capture_release;
    b->pub.capture_get_owner       = bus_capture_get_owner;
    b->pub.query_panel_dev         = bus_query_panel_dev;
    b->pub.query_classic_disp      = bus_query_classic_disp;
    b->pub.query_fn_menu           = bus_query_fn_menu;

    bus_resolve_targets(c, b, upgraded_from_v1);
    __sync_synchronize();
    s->bus_api = &b->pub;
    s->bus_api_magic = MLV2_BUS_API_MAGIC;
    __sync_synchronize();
    if (old_v2) {
        old_v2->ev_entry_stub[1]          = (uint32_t)bus_ev_handler | 1u;
        old_v2->render_entry_stub[1]      = (uint32_t)bus_render_handler | 1u;
        old_v2->ppf_entry_stub[1]         = (uint32_t)bus_ppf_handler | 1u;
        old_v2->uxc_entry_stub[1]         = (uint32_t)bus_uxc_handler | 1u;
        old_v2->ui_dispatch_entry_stub[1] = (uint32_t)bus_ui_dispatch_handler | 1u;
        /* Redirect v2 function pointers cached by already-loaded mods (e.g. PrismLink)
         * so they never invoke old v2 handlers against the shifted v3 MlBusState layout.
         * Keep old_v2->version == 2 and mask caps to v2 bits (0x7f) since pub_v2 is 96 B. */
        ml_memcpy(&old_v2->pub_v2[4], &b->pub.ev_subscribe,
                  sizeof(old_v2->pub_v2) - 4u * sizeof(uint32_t));
        old_v2->pub_v2[2] = b->pub.caps & 0x7fu;
        __sync_synchronize();
        ml_flush_all((uint32_t)old_v2->ev_entry_stub, (uint32_t)&old_v2->ui_dispatch_entry_stub[2]);
        ml_log("bus_v2_migrated", b->pub.caps);
    }
    ml_log("bus_init", b->pub.caps);
}

/* ---------------- init / takeover / upgrade ---------------- */
static void import_v1(Ctx *c) {
    volatile uint32_t *anchor = (volatile uint32_t *)VIEW(MLV2_V1_ANCHOR);
    if (anchor[0] != MLV2_V1_MAGIC || !anchor[1]) return;
    V1State *v = (V1State *)anchor[1];
    for (uint32_t i = 0; i < v->mod_count && i < 12u && c->mod_count < MAX_MODS; i++) {
        V1Mod *o = &v->mods[i];
        if (!o->enabled) continue;
        Mod *m = &c->mods[c->mod_count++];
        ml_memset(m, 0, sizeof(*m));
        ml_memcpy(m->name, o->name, 31);
        ml_memcpy(m->path, o->path, 63);
        m->kind = KIND_V1;
        m->enabled = 1;
        m->flags = o->pad;          /* v1 stored the SMOD flags in pad */
        uint32_t hc = o->hook_count > SMOD_MAX_HOOKS ? SMOD_MAX_HOOKS : o->hook_count;
        m->hook_count = (uint8_t)hc;
        m->code_size = o->code_size;
        m->addr = o->code_addr;
        m->state_addr = o->state_addr;
        m->extra_size = o->state_size;
        m->fnv = o->fnv1a_32;
        m->present = 1;
        m->data_off = 68u + hc * 40u;
        for (uint32_t h = 0; h < hc; h++) {
            uint32_t ps = o->hooks[h].patch_size;
            if (ps > SMOD_MAX_PATCH) ps = SMOD_MAX_PATCH;
            m->hooks[h].target = o->hooks[h].target_addr;
            m->hooks[h].size = (uint8_t)ps;
            m->hooks[h].fixup = SMOD_V2_NO_FIXUP;
            ml_memcpy(m->hooks[h].orig, o->hooks[h].orig_bytes, SMOD_MAX_PATCH);
            ml_memcpy(m->hooks[h].patch, o->hooks[h].hook_bytes, SMOD_MAX_PATCH);
        }
        ml_log("v1_import", m->addr);
    }
}

__attribute__((section(".text.core_init"), used))
int core_init(ShimState *s) {
    int layout = s->layout_magic == MLV2_LAYOUT_MAGIC;
    core_view_bias = layout ? s->view_bias : 0u;
    core_slot = MLV2_REF_SHIM_ADDR + (layout ? s->testcmd_bias : 0u);
    Ctx *c = (Ctx *)s->ctx;
    if (c && c->magic == CTX_MAGIC && c->version == 6u) {
        if (c->mod_count > MAX_MODS || c->page_count > MAX_PAGES || c->folder_count > MAX_FOLDERS) {
            ml_log("core_refuse", c->version);
            return -1;
        }
        c->version = CTX_VERSION;
        ml_log("ctx_v6_migrated", c->mod_count);
    }
    if (c && (c->magic != CTX_MAGIC || c->version != CTX_VERSION)) {
        if (c->magic == CTX_MAGIC && c->version == 7u) {
            V7Ctx *v7 = (V7Ctx *)c;
            if (v7->mod_count > V7_MAX_MODS || v7->page_count > V7_MAX_PAGES || v7->folder_count > MAX_FOLDERS) {
                ml_log("core_refuse", v7->version);
                return -1;
            }
            Ctx *nc = (Ctx *)ml_mmap_rwx(CTX_BYTES);
            if (!nc) return -2;
            ml_memset(nc, 0, sizeof(*nc));
            nc->magic = CTX_MAGIC;
            nc->version = CTX_VERSION;
            nc->mod_count = v7->mod_count;
            nc->page_count = v7->page_count;
            nc->vtable_ready = v7->vtable_ready;
            nc->sub_mod = -1;
            nc->orig_root = v7->orig_root;
            nc->orig_tab5 = v7->orig_tab5;
            nc->last_menu = v7->last_menu;
            ml_memcpy(nc->vtable, v7->vtable, sizeof(nc->vtable));
            ml_memcpy(nc->root_children, v7->root_children, sizeof(nc->root_children));
            ml_memcpy(nc->mods, v7->mods, v7->mod_count * sizeof(Mod));
            nc->folder_count = v7->folder_count;
            ml_memcpy(nc->folder_names, v7->folder_names, sizeof(nc->folder_names));
            nc->original_children = v7->original_children;
            nc->original_child_count = v7->original_child_count;
            nc->oril_checked = v7->oril_checked;
            nc->oril_ok = v7->oril_ok;
            nc->fsys_synced = v7->fsys_synced;
            nc->oril_b8 = v7->oril_b8;
            nc->oril_bc = v7->oril_bc;
            nc->oril_aux48 = v7->oril_aux48;
            rebuild_view(nc);
            build_tree(nc);
            nc->tab_node.parent = nc->orig_root;
            if (nc->orig_root && nc->orig_root->children == v7->root_children) {
                nc->root_children[6] = &nc->tab_node;
                nc->orig_root->children = nc->root_children;
            }
            c = nc;
            ml_log("ctx_v7_migrated", nc->mod_count);
        } else
#if !defined(MLV2_TARGET_ILCE6400A) && !defined(MLV2_TARGET_A6100) && !defined(MLV2_TARGET_A7C) && \
    !defined(MLV2_TARGET_A7C_203) && !defined(MLV2_TARGET_ILCE7M3) && !defined(MLV2_TARGET_ILCE7RM3A) && \
    !defined(MLV2_TARGET_ZVE10) && !defined(MLV2_TARGET_ILCE7RM4A)
        if (c->magic == CTX_MAGIC && c->version == 2u) {
            V2Ctx *v2 = (V2Ctx *)c;
            if (v2->mod_count > V2_MAX_MODS) { ml_log("core_refuse", v2->version); return -1; }
            Ctx *nc = (Ctx *)ml_mmap_rwx(CTX_BYTES);
            if (!nc) return -2;
            ml_memset(nc, 0, sizeof(*nc));
            nc->magic = CTX_MAGIC;
            nc->version = CTX_VERSION;
            nc->mod_count = v2->mod_count;
            nc->page_count = v2->page_count;
            nc->vtable_ready = v2->vtable_ready;
            nc->sub_mod = -1;
            nc->orig_root = v2->orig_root;
            nc->orig_tab5 = v2->orig_tab5;
            nc->last_menu = v2->last_menu;
            ml_memcpy(nc->vtable, v2->vtable, sizeof(nc->vtable));
            ml_memcpy(nc->root_children, v2->root_children, sizeof(nc->root_children));
            for (uint32_t i = 0; i < v2->mod_count; i++) {
                const V2Mod *s2 = &v2->mods[i];
                Mod *d2 = &nc->mods[i];
                ml_memcpy(d2->name, s2->name, sizeof(s2->name));
                ml_memcpy(d2->path, s2->path, sizeof(s2->path));
                d2->fnv = s2->fnv;
                d2->kind = s2->kind;
                d2->enabled = s2->enabled;
                d2->invalid = s2->invalid;
                d2->flags = s2->flags;
                d2->hook_count = s2->hook_count;
                d2->present = s2->present;
                d2->stale = s2->stale;
                d2->off_called = s2->off_called;
                d2->code_size = s2->code_size;
                d2->extra_size = s2->extra_size;
                d2->addr = s2->addr;
                d2->map_size = s2->map_size;
                d2->state_addr = s2->state_addr;
                d2->on_off = s2->on_off;
                d2->off_off = s2->off_off;
                d2->data_off = s2->data_off;
                ml_memcpy(d2->hooks, s2->hooks, sizeof(s2->hooks));
            }
            nc->original_children = v2->original_children;
            nc->original_child_count = v2->original_child_count;
            rebuild_view(nc);
            build_tree(nc);
            nc->tab_node.parent = nc->orig_root;
            if (nc->orig_root && nc->orig_root->children == v2->root_children) {
                nc->root_children[6] = &nc->tab_node;
                nc->orig_root->children = nc->root_children;
            }
            c = nc;
            ml_log("ctx_v2_migrated", nc->mod_count);
        } else if (c->magic == CTX_MAGIC && c->version == 4u) {
            V4Ctx *v4 = (V4Ctx *)c;
            if (v4->mod_count > MAX_MODS || v4->page_count > MAX_PAGES || v4->folder_count > MAX_FOLDERS) {
                ml_log("core_refuse", v4->version);
                return -1;
            }
            Ctx *nc = (Ctx *)ml_mmap_rwx(CTX_BYTES);
            if (!nc) return -2;
            ml_memset(nc, 0, sizeof(*nc));
            nc->magic = CTX_MAGIC;
            nc->version = CTX_VERSION;
            nc->mod_count = v4->mod_count;
            nc->page_count = v4->page_count;
            nc->vtable_ready = v4->vtable_ready;
            nc->sub_mod = -1;
            nc->orig_root = v4->orig_root;
            nc->orig_tab5 = v4->orig_tab5;
            nc->last_menu = v4->last_menu;
            ml_memcpy(nc->vtable, v4->vtable, sizeof(nc->vtable));
            ml_memcpy(nc->root_children, v4->root_children, sizeof(nc->root_children));
            for (uint32_t i = 0; i < v4->mod_count; i++) {
                const V4Mod *s4 = &v4->mods[i];
                Mod *d4 = &nc->mods[i];
                ml_memcpy(d4->name, s4->name, sizeof(s4->name));
                ml_memcpy(d4->path, s4->path, sizeof(s4->path));
                ml_memcpy(d4->folder, s4->folder, sizeof(s4->folder));
                d4->fnv = s4->fnv;
                d4->kind = s4->kind;
                d4->enabled = s4->enabled;
                d4->invalid = s4->invalid;
                d4->flags = s4->flags;
                d4->hook_count = s4->hook_count;
                d4->present = s4->present;
                d4->stale = s4->stale;
                d4->off_called = s4->off_called;
                d4->code_size = s4->code_size;
                d4->extra_size = s4->extra_size;
                d4->addr = s4->addr;
                d4->map_size = s4->map_size;
                d4->state_addr = s4->state_addr;
                d4->on_off = s4->on_off;
                d4->off_off = s4->off_off;
                d4->data_off = s4->data_off;
                ml_memcpy(d4->hooks, s4->hooks, sizeof(s4->hooks));
                d4->sub_count = s4->sub_count;
                d4->sub_bss_off = s4->sub_bss_off;
                d4->sub_flags = s4->sub_pad[0];
                d4->sub_radio_count = s4->sub_pad[1];
                ml_memcpy(d4->sub_vals, s4->sub_vals, sizeof(s4->sub_vals));
                d4->sub_cfg_off = s4->sub_cfg_off;
                ml_memcpy(d4->sub_items, s4->sub_items, sizeof(s4->sub_items));
            }
            nc->folder_count = v4->folder_count;
            ml_memcpy(nc->folder_names, v4->folder_names, sizeof(nc->folder_names));
            nc->original_children = v4->original_children;
            nc->original_child_count = v4->original_child_count;
            rebuild_view(nc);
            build_tree(nc);
            nc->tab_node.parent = nc->orig_root;
            if (nc->orig_root && nc->orig_root->children == v4->root_children) {
                nc->root_children[6] = &nc->tab_node;
                nc->orig_root->children = nc->root_children;
            }
            c = nc;
            ml_log("ctx_v4_migrated", nc->mod_count);
        } else if (c->magic == CTX_MAGIC) {
            ml_log("core_refuse", c->version);
            return -1;
        } else {
            c = 0;
        }
#else
        {
            if (c->magic == CTX_MAGIC && c->mod_count) { ml_log("core_refuse", c->version); return -1; }
            c = 0;
        }
#endif
    }
    if (!c) {
        c = (Ctx *)ml_mmap_rwx(CTX_BYTES);
        if (!c) return -2;
        ml_memset(c, 0, sizeof(*c));
        c->magic = CTX_MAGIC;
        c->version = CTX_VERSION;
        c->sub_mod = -1;
        import_v1(c);
        /* Fresh install (no v1): provide the anchor block the tab artwork uses for its cache. */
        volatile uint32_t *anchor = (volatile uint32_t *)VIEW(MLV2_V1_ANCHOR);
        if (anchor[0] != MLV2_V1_MAGIC || !anchor[1]) {
            uint32_t blk = ml_mmap_rwx(MLV2_V1_STATE_BYTES);
            if (blk) {
                if (ml_make_rwx(VIEW(MLV2_V1_ANCHOR), 8u) == 0) {
                    anchor[1] = blk;
                    anchor[0] = MLV2_V1_MAGIC;
                } else {
                    ml_munmap(blk, MLV2_V1_STATE_BYTES);
                }
            }
        }
    }
    vtable_bind(c);
    s->ctx = c;
    s->before_set_root = core_before_set_root;
    s->after_refresh = core_after_refresh;
    s->before_enter = core_before_enter;
    {
        MlUiApi *api = (s->ui_api_magic == MLV2_UI_API_MAGIC) ? (MlUiApi *)s->ui_api : 0;
        if (!api) {
            api = (MlUiApi *)ml_mmap_rwx(4096u);
            if (api) ml_memset(api, 0, sizeof(*api));
        }
        if (api) {
            api->magic = MLV2_UI_API_MAGIC;
            api->version = MLV2_UI_API_VER;
            api->get_mod = ui_get_mod;
            api->toggle_mod = ui_toggle_mod;
            api->set_sub_val = ui_set_sub_val;
            api->post_menu_key = ui_post_menu_key;
            api->force_stock_refresh = ui_force_stock_refresh;
            s->ui_api = api;
            s->ui_api_magic = MLV2_UI_API_MAGIC;
            ui_api_sync(c);
        }
    }
    ml_log("core_init", CTX_VERSION);
    if (core_view_bias) ml_log("core_view_bias", core_view_bias);
    {
        SmodRelocLib lib;
        uint32_t base = 0;
        ml_memset(&lib, 0, sizeof(lib));
        lib.ref_lo = REF_LIBOBJ_BASE;
        lib.ref_hi = REF_LIBOBJ_BASE + 1u;
        ml_memcpy(lib.name, "libObj.so", 10);
        if (maps_bases(&lib, 1, &base)) {
            core_libobj_bias = base - REF_LIBOBJ_BASE;
            core_libobj_ok = 1;
        }
        ml_log(mtl_present() ? "tab_icon_mtl" : "tab_icon_tab6", core_libobj_bias);
    }
    bus_init(s, c);
    return 0;
}
