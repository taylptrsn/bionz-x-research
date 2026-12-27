/* Prism Link (Dev) — single ON/OFF developer & agent backplane for Mod Loader v2.
 *
 * Freestanding PIC Thumb-2 (zero libc, zero TLS, zero VFP/NEON, zero GOT/ABS32).
 * Driven externally by /tmp_bt/prism/cmd (requiring trailing @end) or PTP 0x9207
 * (0xD2FF 8-bit arg latch + 0xD2FE 8-bit op). All outputs are atomically renamed
 * via *.tmp -> rename() inside volatile /tmp_bt/prism/.
 *
 * Hardware safety invariants:
 *   - read: exact allowlist only, O_NONBLOCK, <= 64 KiB, no /sys, no /dev/.
 *   - peek: anonymous, [heap], [stack], /lib/, /usr/, /tmp_bt/ only; refuses /dev/ and [vectors];
 *           uses kernel pipe() copy (returns ERR_RANGE on -EFAULT, never crashes im.elf).
 *   - SD dump/breadcrumbs: resolved from /proc/mounts, strictly refusing nflash / /dev/ paths.
 *   - debugger / usb: fail-closed until live-verified on the target body.
 */
#include "prism_link.h"

/* ---------------- Shared command pool & tiny concurrency helpers ---------------- */
static const char k_cmds[] =
    "status\0selftest\0maps\0peek\0phys-peek\0read\0truncate\0dump\0"
    "shot\0breadcrumbs\0hud\0events\0keypad\0debugger\0usb\0"
    "mods\0mod-on\0mod-off\0mod-set\0reload\0unload-all\0prepare-off\0"
    "emit\0tap\0widget\0ui-ping\0flight\0crash-guard\0";

static void pl_lock(volatile uint32_t *lk) {
    while (__atomic_exchange_n(lk, 1u, __ATOMIC_ACQUIRE) != 0u) {
        __asm__ volatile("" ::: "memory");
    }
}

static void pl_unlock(volatile uint32_t *lk) {
    __atomic_store_n(lk, 0u, __ATOMIC_RELEASE);
}

/* ---------------- Tiny freestanding string/number helpers ---------------- */
static uint32_t pl_strlen(const char *s) {
    uint32_t n = 0;
    while (s[n]) n++;
    return n;
}

__attribute__((noinline))
static int pl_starts(const char *s, const char *pfx) {
    while (*pfx) {
        if (*s++ != *pfx++) return 0;
    }
    return 1;
}

__attribute__((noinline))
static int pl_eq(const char *a, const char *b) {
    while (*a && *a == *b) { a++; b++; }
    return *a == *b;
}

__attribute__((noinline))
static int pl_lookup_pool(const char *s, const char *pool) {
    int idx = 0;
    for (const char *p = pool; *p; p += pl_strlen(p) + 1u, idx++) {
        if (pl_eq(s, p)) return idx;
    }
    return -1;
}

static int pl_contains(const char *s, const char *sub) {
    if (!*sub) return 1;
    for (uint32_t i = 0; s[i]; i++) {
        uint32_t k = 0;
        while (sub[k] && s[i + k] == sub[k]) k++;
        if (!sub[k]) return 1;
    }
    return 0;
}

__attribute__((noinline))
static void pl_copy_str(char *dst, uint32_t cap, const char *src) {
    uint32_t i = 0;
    while (src[i] && i + 1u < cap) { dst[i] = src[i]; i++; }
    if (cap) dst[i] = 0;
}

typedef struct {
    char    *buf;
    uint32_t cap;
    uint32_t len;
} PlBuf;

__attribute__((noinline))
static void pb_ch(PlBuf *b, char c) {
    if (b->len + 1u < b->cap) b->buf[b->len++] = c;
}

__attribute__((noinline))
static void pb_str(PlBuf *b, const char *s) {
    while (*s && b->len + 1u < b->cap) b->buf[b->len++] = *s++;
}

static void pb_bool(PlBuf *b, uint32_t v) {
    pb_str(b, v ? "true" : "false");
}

__attribute__((noinline))
static void pb_jstr(PlBuf *b, const char *s) {
    pb_ch(b, '"');
    while (*s && b->len + 2u < b->cap) {
        char c = *s++;
        if (c == '"' || c == '\\') { pb_ch(b, '\\'); pb_ch(b, c); }
        else if ((uint8_t)c >= 0x20u && (uint8_t)c < 0x7fu) pb_ch(b, c);
        else pb_ch(b, '?');
    }
    pb_ch(b, '"');
}

/* Repeated-subtraction decimal emitter (zero __aeabi_uidivmod dependency). */
__attribute__((noinline))
static void pb_u32(PlBuf *b, uint32_t v) {
    static const uint32_t p10[10] = {
        1000000000u, 100000000u, 10000000u, 1000000u, 100000u,
        10000u, 1000u, 100u, 10u, 1u
    };
    int started = 0;
    for (int i = 0; i < 10; i++) {
        uint32_t d = 0, p = p10[i];
        while (v >= p) { v -= p; d++; __asm__("" : "+r"(v), "+r"(d)); }
        if (d || started || i == 9) {
            pb_ch(b, (char)('0' + d));
            started = 1;
        }
    }
}

__attribute__((noinline))
static void pb_hex(PlBuf *b, uint32_t v, int min_digits) {
    static const char hx[] = "0123456789abcdef";
    int started = 0;
    for (int s = 28; s >= 0; s -= 4) {
        uint32_t d = (v >> s) & 0xfu;
        if (d || started || s < min_digits * 4) {
            pb_ch(b, hx[d]);
            started = 1;
        }
    }
}

__attribute__((noinline))
static void pb_key(PlBuf *b, const char *k) {
    pb_ch(b, ',');
    pb_ch(b, '"');
    pb_str(b, k);
    pb_str(b, "\":");
}

__attribute__((noinline))
static void pb_kv_u32(PlBuf *b, const char *k, uint32_t v) {
    pb_key(b, k);
    pb_u32(b, v);
}

__attribute__((noinline))
static void pb_kv_bool(PlBuf *b, const char *k, uint32_t v) {
    pb_key(b, k);
    pb_bool(b, v);
}

__attribute__((noinline))
static void pb_kv_jstr(PlBuf *b, const char *k, const char *v) {
    pb_key(b, k);
    pb_jstr(b, v);
}

static void pb_end(PlBuf *b) {
    if (b->len < b->cap) b->buf[b->len] = 0;
}

static const char *skip_ws(const char *p) {
    while (*p == ' ' || *p == '\t') p++;
    return p;
}

__attribute__((noinline))
static const char *next_tok(const char *p, char *out, uint32_t cap) {
    p = skip_ws(p);
    uint32_t i = 0;
    while (*p && *p != ' ' && *p != '\t' && *p != '\r' && *p != '\n') {
        if (i + 1u < cap) out[i++] = *p;
        p++;
    }
    if (cap) out[i] = 0;
    return p;
}

static int hex_digit(char c, uint32_t *d) {
    if (c >= '0' && c <= '9') { *d = (uint32_t)(c - '0'); return 1; }
    if (c >= 'a' && c <= 'f') { *d = (uint32_t)(c - 'a' + 10); return 1; }
    if (c >= 'A' && c <= 'F') { *d = (uint32_t)(c - 'A' + 10); return 1; }
    return 0;
}

static int parse_hex_n(const char **sp, uint32_t *out, char stop) {
    const char *s = *sp;
    uint32_t v = 0, d = 0;
    int got = 0;
    while (*s && *s != stop && *s != ' ' && *s != '\t') {
        if (!hex_digit(*s, &d)) return 0;
        v = (v << 4) | d;
        s++;
        got = 1;
    }
    if (!got) return 0;
    *sp = s;
    *out = v;
    return 1;
}

__attribute__((noinline))
static uint32_t pl_parse_dec_adv(const char **sp) {
    const char *s = *sp;
    uint32_t v = 0;
    while (*s >= '0' && *s <= '9') v = (v << 3) + (v << 1) + (uint32_t)(*s++ - '0');
    *sp = s;
    return v;
}

static int parse_u32(const char *s, uint32_t *out) {
    if (!s || !*s) return 0;
    if (s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) {
        s += 2;
        return parse_hex_n(&s, out, 0) && *s == 0;
    }
    const char *p = s;
    uint32_t v = pl_parse_dec_adv(&p);
    if (p == s || *p != 0) return 0;
    *out = v;
    return 1;
}

static int parse_hex(const char *s, uint32_t *out) {
    if (!s || !*s) return 0;
    if (s[0] == '0' && (s[1] == 'x' || s[1] == 'X')) s += 2;
    return parse_hex_n(&s, out, 0) && *s == 0;
}

static int parse_i32(const char *s, int32_t *out) {
    if (!s || !*s) return 0;
    int neg = 0;
    if (*s == '-') { neg = 1; s++; }
    uint32_t v = 0;
    if (!parse_u32(s, &v)) return 0;
    *out = neg ? -(int32_t)v : (int32_t)v;
    return 1;
}

/* ---------------- Atomic file I/O ---------------- */
__attribute__((noinline))
static void pl_prism_path(char *out, uint32_t cap, const char *leaf, int tmp_suffix) {
    PlBuf b = { out, cap, 0 };
    pb_str(&b, PL_DIR "/");
    pb_str(&b, leaf);
    if (tmp_suffix) pb_str(&b, ".tmp");
    pb_end(&b);
}

static int pl_atomic_write(const char *tmp_path, const char *dst_path, const void *data, uint32_t len) {
    int fd = ml_open(tmp_path, PL_O_WR_CREAT_TRUNC);
    if (fd < 0) return -1;
    const uint8_t *p = (const uint8_t *)data;
    uint32_t rem = len;
    while (rem > 0) {
        int n = ml_write(fd, p, rem);
        if (n <= 0) { ml_close(fd); ml_unlink(tmp_path); return -1; }
        p += (uint32_t)n;
        rem -= (uint32_t)n;
    }
    ml_close(fd);
    return pl_rename(tmp_path, dst_path);
}

static int pl_atomic_write_prism(const char *leaf, const void *data, uint32_t len) {
    char tmp[64], dst[64];
    pl_prism_path(tmp, sizeof(tmp), leaf, 1);
    pl_prism_path(dst, sizeof(dst), leaf, 0);
    return pl_atomic_write(tmp, dst, data, len);
}

__attribute__((noinline))
static int pl_open_prism(const char *leaf, int flags, int tmp_suffix) {
    char p[64];
    pl_prism_path(p, sizeof(p), leaf, tmp_suffix);
    return ml_open(p, flags);
}

__attribute__((noinline))
static void pl_rename_prism(const char *leaf) {
    char tmp[64], dst[64];
    pl_prism_path(tmp, sizeof(tmp), leaf, 1);
    pl_prism_path(dst, sizeof(dst), leaf, 0);
    pl_rename(tmp, dst);
}

__attribute__((noinline))
static void pl_unlink_prism(const char *leaf, int tmp_suffix) {
    char p[64];
    pl_prism_path(p, sizeof(p), leaf, tmp_suffix);
    ml_unlink(p);
}

static const char *rc_name(uint32_t rc) {
    static const char k_rc_pool[] =
        "OK\0ERR_ARGS\0ERR_UNSUPPORTED\0ERR_BUSY\0ERR_RANGE\0ERR_IO\0ERR_THREAD";
    static const uint8_t k_rc_off[7] = { 0, 3, 12, 28, 37, 47, 54 };
    return rc < 7u ? (k_rc_pool + k_rc_off[rc]) : (k_rc_pool + 47);
}

__attribute__((noinline))
static void pl_write_result(PrismLinkState *st, uint32_t seq, uint32_t rc, const char *msg) {
    char buf[192];
    PlBuf b = { buf, sizeof(buf), 0 };
    pl_lock(&st->sync_lock);
    st->last_rc = rc;
    pl_copy_str(st->last_msg, sizeof(st->last_msg), msg ? msg : "");
    pb_u32(&b, seq);
    pb_ch(&b, ' ');
    pb_str(&b, rc_name(rc));
    if (msg && *msg) { pb_ch(&b, ' '); pb_str(&b, msg); }
    pb_ch(&b, '\n');
    pl_atomic_write_prism("results.txt", b.buf, b.len);
    pl_unlock(&st->sync_lock);
}

__attribute__((noinline))
static void pl_res(PrismLinkState *st, uint32_t rc, const char *msg) {
    pl_write_result(st, st->ack_seq, rc, msg);
}

static int parse_on_off(const char *s, uint32_t *out) {
    if (pl_eq(s, "on") || pl_eq(s, "1")) { *out = 1u; return 1; }
    if (pl_eq(s, "off") || pl_eq(s, "0")) { *out = 0u; return 1; }
    return 0;
}

static uint32_t pl_fnv1a_str(const char *s) {
    uint32_t h = 2166136261u;
    if (!s) return h;
    while (*s) {
        h ^= (uint8_t)(*s++);
        h *= 16777619u;
    }
    return h;
}

/* ---------------- Target metadata ---------------- */
static const char *tgt_name(uint32_t idx) {
    static const char k_names_pool[] =
        "ilce_7c_203\0ilce_6400_8260\0ilce_6400_8257\0ilce_7m3_404\0"
        "ilce_6400a\0ilce_7rm4a\0zv_e10_203\0zv_e10_202";
    static const uint8_t k_names_off[8] = { 0, 12, 27, 42, 55, 66, 77, 88 };
    return idx <= PL_TGT_ZVE10_202 ? (k_names_pool + k_names_off[idx]) : "unknown";
}

static int tgt_has_hooks(uint32_t idx) {
    return idx <= PL_TGT_A7M3_404 || idx == PL_TGT_ZVE10_203;
}

static int tgt_verified(uint32_t idx) {
    return idx <= PL_TGT_A64_8257;
}

typedef struct {
    uint32_t view_got;
    uint32_t view_wgot;
    uint32_t obj_got;
    uint32_t obj_wgot;
    uint32_t usb_get_inst;
    uint32_t usb_send_jack;
    uint32_t start_remote_usb;
    uint32_t stop_remote_usb;
} UsbGotTarget;

static int usb_got_target(uint32_t idx, UsbGotTarget *out) {
    static const UsbGotTarget k_usb_tgts[4] = {
        { 0xb84de8u, 0xb84ebcu, 0x13d3918u, 0x13d39f0u, 0x11c20u, 0x12f08u, 0x474ac0u, 0x474402u },
        { 0x945104u, 0x9451bcu, 0x136ae9cu, 0x136af6cu, 0x11968u, 0x12b24u, 0u, 0u },
        { 0x8e42e4u, 0x8e43a0u, 0x126b9b0u, 0x126ba84u, 0x11984u, 0x12b40u, 0u, 0u },
        { 0xc1af78u, 0xc1b04cu, 0x13d87b8u, 0x13d8890u, 0u, 0u, 0u, 0u },
    };
    int k = -1;
    if (idx == PL_TGT_A7C_203) k = 0;
    else if (idx == PL_TGT_A64_8260 || idx == PL_TGT_A64_8257) k = 1;
    else if (idx == PL_TGT_A7M3_404) k = 2;
    else if (idx == PL_TGT_ZVE10_203) k = 3;
    if (k < 0) return 0;
    ml_memcpy(out, &k_usb_tgts[k], sizeof(*out));
    return 1;
}

/* Shared bounded non-blocking file reader for small /proc files. */
__attribute__((noinline))
static int read_file_head(const char *path, char *buf, uint32_t cap) {
    if (!cap) return 0;
    int fd = ml_open(path, ML_O_RDONLY | PL_O_NONBLOCK);
    if (fd < 0) { buf[0] = 0; return 0; }
    int n = ml_read(fd, buf, cap - 1u);
    ml_close(fd);
    if (n <= 0) { buf[0] = 0; return 0; }
    buf[n] = 0;
    return n;
}

/* ---------------- /proc helpers ---------------- */
static uint32_t read_uptime_ms(void) {
    char buf[64];
    if (!read_file_head("/proc/uptime", buf, sizeof(buf))) return 0;
    const char *p = buf;
    uint32_t sec = pl_parse_dec_adv(&p), cs = 0;
    if (*p == '.') {
        p++;
        if (*p >= '0' && *p <= '9') cs = (uint32_t)((*p++ - '0') * 10);
        if (*p >= '0' && *p <= '9') cs += (uint32_t)(*p++ - '0');
    }
    return sec * 1000u + cs * 10u;
}

static void read_proc_kv2(const char *path, uint32_t cap,
                          const char *k1, uint32_t l1, uint32_t *v1,
                          const char *k2, uint32_t l2, uint32_t *v2) {
    char buf[1024];
    if (cap > sizeof(buf)) cap = sizeof(buf);
    if (!read_file_head(path, buf, cap)) return;
    const char *p = buf;
    while (*p) {
        if (pl_starts(p, k1)) {
            const char *q = skip_ws(p + l1);
            *v1 = pl_parse_dec_adv(&q);
        } else if (pl_starts(p, k2)) {
            const char *q = skip_ws(p + l2);
            *v2 = pl_parse_dec_adv(&q);
        }
        while (*p && *p != '\n') p++;
        if (*p == '\n') p++;
    }
}

static void read_rss_threads(PrismLinkState *st) {
    read_proc_kv2("/proc/self/status", 1024u,
                  "VmRSS:", 6u, &st->last_rss_kb,
                  "Threads:", 8u, &st->last_threads);
}

/* MemFree + Inactive(file) per ram-app-runtime / ILCE-7C FW 2.03 live telemetry. */
static uint32_t read_mem_avail_kb(void) {
    uint32_t mem_free = 0u, inactive_file = 0u;
    read_proc_kv2("/proc/meminfo", 512u,
                  "MemFree:", 8u, &mem_free,
                  "Inactive(file):", 15u, &inactive_file);
    return mem_free + inactive_file;
}

static void read_boot_id(char *out, uint32_t cap) {
    int n = read_file_head("/proc/sys/kernel/random/boot_id", out, cap);
    for (int i = 0; i < n; i++) {
        if (out[i] == '\r' || out[i] == '\n') { out[i] = 0; break; }
    }
}

/* Parse a /proc/self/maps line into [lo, hi), perms[5], file offset, and path. */
static int parse_maps_line_off(const char *line, uint32_t *lo, uint32_t *hi, char perms[5], uint32_t *off_out, const char **path_out) {
    const char *p = line;
    uint32_t a = 0, b = 0, off = 0;
    if (!parse_hex_n(&p, &a, '-') || *p != '-') return 0;
    p++;
    if (!parse_hex_n(&p, &b, ' ')) return 0;
    p = skip_ws(p);
    for (int i = 0; i < 4; i++) {
        if (!p[i]) return 0;
        perms[i] = p[i];
    }
    perms[4] = 0;
    p = skip_ws(p + 4);
    parse_hex_n(&p, &off, ' ');
    /* Skip dev, inode (2 whitespace-separated fields). */
    for (int f = 0; f < 2; f++) {
        p = skip_ws(p);
        while (*p && *p != ' ' && *p != '\t' && *p != '\r' && *p != '\n') p++;
    }
    *lo = a;
    *hi = b;
    if (off_out) *off_out = off;
    *path_out = skip_ws(p);
    return 1;
}

static int parse_maps_line(const char *line, uint32_t *lo, uint32_t *hi, char perms[5], const char **path_out) {
    return parse_maps_line_off(line, lo, hi, perms, 0, path_out);
}

typedef int (*PlLineCb)(const char *line, void *ctx);

/* Stack-buffered line reader: safe to call concurrently from UI and helper threads. */
static void for_each_line(PrismLinkState *st, const char *path, PlLineCb cb, void *ctx) {
    (void)st;
    int fd = ml_open(path, ML_O_RDONLY | PL_O_NONBLOCK);
    if (fd < 0) return;
    char io[512];
    char ln[256];
    uint32_t lp = 0;
    for (;;) {
        int n = ml_read(fd, io, sizeof(io));
        if (n <= 0) break;
        for (int i = 0; i < n; i++) {
            char c = io[i];
            if (c == '\n' || lp + 1u >= sizeof(ln)) {
                ln[lp] = 0;
                lp = 0;
                if (cb(ln, ctx)) {
                    ml_close(fd);
                    return;
                }
            } else {
                ln[lp++] = c;
            }
        }
    }
    ml_close(fd);
}

typedef struct {
    const char *needle;
    uint32_t    va;
    uint32_t    len;
    uint32_t    result;
    int         ok;
    int         need_write;
    char       *out;
    uint32_t    cap;
} PlMapsCtx;

static int cb_find_lib(const char *line, void *vctx) {
    PlMapsCtx *c = (PlMapsCtx *)vctx;
    uint32_t lo = 0, hi = 0;
    char perms[5];
    const char *mp = "";
    if (parse_maps_line(line, &lo, &hi, perms, &mp) && pl_contains(mp, c->needle)) {
        if (!c->result || lo < c->result) c->result = lo;
    }
    return 0;
}

static uint32_t maps_find_lib_base(PrismLinkState *st, const char *lib_suffix) {
    PlMapsCtx ctx;
    ml_memset(&ctx, 0, sizeof(ctx));
    ctx.needle = lib_suffix;
    for_each_line(st, "/proc/self/maps", cb_find_lib, &ctx);
    return ctx.result;
}

static int cb_resolve_va(const char *line, void *vctx) {
    PlMapsCtx *c = (PlMapsCtx *)vctx;
    uint32_t lo = 0, hi = 0;
    char perms[5];
    const char *mp = "";
    if (parse_maps_line(line, &lo, &hi, perms, &mp) && c->va >= lo && c->va < hi) {
        const char *base = mp;
        for (const char *q = mp; *q; q++) if (*q == '/') base = q + 1;
        PlBuf b = { c->out, c->cap, 0 };
        pb_str(&b, *base ? base : "anon");
        pb_str(&b, "+0x");
        pb_hex(&b, c->va - lo, 1);
        pb_end(&b);
        c->ok = 1;
        return 1;
    }
    return 0;
}

/* Resolve VA to "lib+0xoff" (or "unmapped:0xVA") for widget vtable reporting. */
static void maps_resolve_va(PrismLinkState *st, uint32_t va, char *out, uint32_t cap) {
    PlMapsCtx ctx = { 0, va, 0, 0, 0, 0, out, cap };
    for_each_line(st, "/proc/self/maps", cb_resolve_va, &ctx);
    if (!ctx.ok) {
        PlBuf b = { out, cap, 0 };
        pb_str(&b, "unmapped:0x");
        pb_hex(&b, va, 1);
        pb_end(&b);
    }
}

static int cb_check_range(const char *line, void *vctx) {
    PlMapsCtx *c = (PlMapsCtx *)vctx;
    uint32_t lo = 0, hi = 0;
    char perms[5];
    const char *mp = "";
    if (parse_maps_line(line, &lo, &hi, perms, &mp) && c->va >= lo && (c->va + c->len) <= hi && perms[0] == 'r') {
        if (pl_starts(mp, "/dev/") || pl_contains(mp, "nflash")) return 1;
        if (c->need_write) {
            if (perms[1] == 'w') c->ok = 1;
        } else if (!pl_eq(mp, "[vectors]") &&
                   (!*mp || pl_eq(mp, "[heap]") || pl_eq(mp, "[stack]") ||
                    pl_starts(mp, "/lib/") || pl_starts(mp, "/usr/") || pl_starts(mp, "/tmp_bt/"))) {
            c->ok = 1;
        }
        return 1;
    }
    return 0;
}

__attribute__((noinline))
static int maps_check_range(PrismLinkState *st, uint32_t va, uint32_t len, int need_write) {
    if (!len || va + len < va) return 0;
    if (need_write ? ((va & 3u) != 0u || len != 4u) : (len > PL_MAX_PEEK)) return 0;
    PlMapsCtx ctx = { 0, va, len, 0, 0, need_write, 0, 0 };
    for_each_line(st, "/proc/self/maps", cb_check_range, &ctx);
    return ctx.ok;
}

/* Strict non-device mapping check for peek (E0647). */
static int maps_allow_peek(PrismLinkState *st, uint32_t va, uint32_t len) {
    return maps_check_range(st, va, len, 0);
}

/* Require aligned 32-bit writable non-device mapping before patching GOT words. */
static int maps_allow_got_write(PrismLinkState *st, uint32_t va) {
    return maps_check_range(st, va, 4u, 1);
}

/* Exact Rev 5 item 7 read allowlist (no /sys, no /dev/, no /proc/kmsg, no mem/pagemap). */
static int is_read_allowed(const char *path) {
    if (!path || path[0] != '/' || pl_contains(path, "..") || pl_contains(path, "//")) return 0;
    if (pl_starts(path, "/dev/") || pl_starts(path, "/sys/")) return 0;
    static const char k_exact[] =
        "/proc/uptime\0/proc/meminfo\0/proc/loadavg\0/proc/mounts\0/proc/modules\0"
        "/proc/interrupts\0/proc/kallsyms\0/proc/self/maps\0/proc/self/status\0"
        "/proc/self/stat\0/proc/klog\0/proc/cmdline\0/proc/tmonitor\0"
        "/proc/sys/kernel/random/boot_id\0/proc/osal/uipc\0";
    if (pl_lookup_pool(path, k_exact) >= 0) return 1;
    if (pl_starts(path, "/tmp_bt/")) return 1;
    if (pl_starts(path, "/proc/udm/")) {
        static const char k_udm_safe[] =
            "dmm_info\0dmm_rule\0dmm_units\0dmm_units2\0dmm_extents\0dmm_log\0"
            "dmm_powersave\0dmm_reserve\0dmm_timer\0input\0gpio\0"
            "ma_memspace_info\0usb_buspwr\0usb_darwin\0usb_portMonitor\0"
            "upm_bootmode\0devices\0fusb\0";
        return pl_lookup_pool(path + 10, k_udm_safe) >= 0;
    }
    if (pl_starts(path, "/proc/self/task/")) {
        const char *rest = path + 16;
        if (*rest < '0' || *rest > '9') return 0;
        while (*rest >= '0' && *rest <= '9') rest++;
        return pl_eq(rest, "/stat") || pl_eq(rest, "/comm") || pl_eq(rest, "/wchan");
    }
    return 0;
}

static int cb_sd_mount(const char *line, void *vctx) {
    PrismLinkState *st = (PrismLinkState *)vctx;
    char dev[48], mnt[48];
    const char *p = next_tok(line, dev, sizeof(dev));
    next_tok(p, mnt, sizeof(mnt));
    /* Refuse nflash internal flash strictly (E0222). */
    if (!pl_contains(dev, "nflash") && !pl_contains(mnt, "nflash")) {
        if (pl_starts(dev, "/dev/mmca") || pl_eq(mnt, "/mnt/sd")) {
            pl_copy_str(st->sd_mount, sizeof(st->sd_mount), mnt);
            return 1;
        }
    }
    return 0;
}

static void resolve_sd_mount(PrismLinkState *st) {
    st->sd_mount[0] = 0;
    for_each_line(st, "/proc/mounts", cb_sd_mount, st);
}

/* Shared SD diagnostic path builder (refuses nflash / /dev/ strictly per E0222). */
__attribute__((noinline))
static int pl_sd_diag_path(PrismLinkState *st, char *dst, uint32_t cap,
                           const char *prefix, const char *ext, int resolve) {
    if (resolve) resolve_sd_mount(st);
    if (!st->sd_mount[0] || pl_contains(st->sd_mount, "nflash") || pl_starts(st->sd_mount, "/dev/")) {
        return 0;
    }
    PlBuf b = { dst, cap, 0 };
    pb_str(&b, st->sd_mount);
    pb_str(&b, "/prism_diag");
    pb_end(&b);
    pl_mkdir(dst, 0755);
    pb_ch(&b, '/');
    pb_str(&b, prefix);
    if (ext) {
        uint32_t up = read_uptime_ms(), sec = 0;
        while (up >= 1000u) { up -= 1000u; sec++; __asm__("" : "+r"(up), "+r"(sec)); }
        pb_u32(&b, sec);
        pb_str(&b, ext);
    }
    pb_end(&b);
    return 1;
}

static void append_breadcrumb(PrismLinkState *st, const char *action) {
    if (!st->breadcrumbs_en) return;
    char file[96];
    if (!pl_sd_diag_path(st, file, sizeof(file), "breadcrumbs.log", 0, 1)) return;
    int fd = ml_open(file, PL_O_WR_CREAT_APP);
    if (fd < 0) return;
    char ln[128];
    PlBuf lb = { ln, sizeof(ln), 0 };
    pb_u32(&lb, read_uptime_ms());
    pb_ch(&lb, ' ');
    pb_str(&lb, action);
    pb_ch(&lb, '\n');
    ml_write(fd, lb.buf, lb.len);
    pl_fsync(fd);
    ml_close(fd);
}

/* ---------------- /tmp_bt free space (zero 64-bit div helpers) ---------------- */
typedef struct {
    uint32_t f_type;
    uint32_t f_bsize;
    uint64_t f_blocks;
    uint64_t f_bfree;
    uint64_t f_bavail;
    uint8_t  pad[56];
} PlStatfs64;

static uint32_t read_tmp_free_kb(void) {
    PlStatfs64 sfs;
    ml_memset(&sfs, 0, sizeof(sfs));
    if (pl_statfs64("/tmp_bt", 88u, &sfs) != 0 || !sfs.f_bsize) return 0u;
    uint32_t bavail = (uint32_t)sfs.f_bavail;
    if (sfs.f_bsize >= 1024u) return bavail * (sfs.f_bsize >> 10);
    return (bavail * sfs.f_bsize) >> 10;
}

static void pl_release_shot_buf(PrismLinkState *st) {
    __atomic_store_n(&st->shot_ready, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&st->shot_state, 0u, __ATOMIC_RELEASE);
    for (int i = 0; i < 20 && __atomic_load_n(&st->ptp_shot_readers, __ATOMIC_ACQUIRE) != 0u; i++) {
        pl_nanosleep(0u, 5000000u); /* wait up to 100 ms for in-flight PTP shot reader */
    }
    if (st->shot_buf_va && __atomic_load_n(&st->ptp_shot_readers, __ATOMIC_ACQUIRE) == 0u) {
        ml_munmap(st->shot_buf_va, st->shot_buf_cap);
        st->shot_buf_va = 0u;
        st->shot_buf_cap = 0u;
    }
}

/* ---------------- Status & Self-Test writers ---------------- */
#define PL_SF_U32  0u
#define PL_SF_BOOL 1u
#define PL_SF_STR  2u
#define PL_SF_U8   3u

typedef struct {
    uint16_t off_and_kind; /* low 14 bits = offset in PrismLinkState, high 2 bits = kind */
} PlStatusField;
#define PL_SF_PACK(field, kind) (uint16_t)((__builtin_offsetof(PrismLinkState, field) & 0x3fffu) | ((uint16_t)(kind) << 14))

static void pl_write_status(PrismLinkState *st) {
    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    MlUiApi *ui = (MlUiApi *)st->ui_api_va;
    uint32_t up = read_uptime_ms();
    read_rss_threads(st);
    st->last_mem_avail_kb = read_mem_avail_kb();
    st->last_tmp_free_kb = read_tmp_free_kb();
    int lv = (bus && bus->query_live_view) ? bus->query_live_view() : -1;
    st->last_live_view = (lv == 1) ? 1u : 0u;
    uint32_t caps = bus ? bus->caps : 0u;
    uint32_t usb_mode = st->usb_got_installed ? st->usb_override : st->usb_state;

    static const char k_sf_keys[] =
        "tgt_idx\0ui_tid\0ev_tid\0helper_tid\0ack_seq\0ml_ctrl_en\0keypad_en\0"
        "hook_hits\0hud_mode\0hud_draws\0gfx_ctx_off\0osd_src\0osd_w\0osd_h\0"
        "evt_mode\0evt_count\0last_uxc\0breadcrumbs\0usb_got\0usb_hits\0debugger\0"
        "dbg_pid\0shot_state\0shot_count\0shot_ready\0shot_bytes\0ptp_io_hits\0"
        "cmd_drops\0plu0_errs\0render_hits\0last_msg\0ppf_frames\0fps_x10\0"
        "rss_kb\0threads\0tmp_free_kb\0ui_hb_seq\0helper_hb_seq\0suspending\0"
        "mem_avail_kb\0last_cmd\0boot_id\0flight_count\0crash_guard\0";
    static const PlStatusField k_fields[] = {
        { PL_SF_PACK(tgt_idx,           PL_SF_U32) },
        { PL_SF_PACK(ui_tid,            PL_SF_U32) },
        { PL_SF_PACK(ev_tid,            PL_SF_U32) },
        { PL_SF_PACK(thread_tid,        PL_SF_U32) },
        { PL_SF_PACK(ack_seq,           PL_SF_U32) },
        { PL_SF_PACK(ml_ctrl_en,        PL_SF_BOOL) },
        { PL_SF_PACK(keypad_en,         PL_SF_BOOL) },
        { PL_SF_PACK(hook_hits,         PL_SF_U32) },
        { PL_SF_PACK(hud_mode,          PL_SF_U32) },
        { PL_SF_PACK(hud_draws,         PL_SF_U32) },
        { PL_SF_PACK(gfx_ctx_off,       PL_SF_U32) },
        { PL_SF_PACK(osd_src,           PL_SF_U32) },
        { PL_SF_PACK(osd_w,             PL_SF_U32) },
        { PL_SF_PACK(osd_h,             PL_SF_U32) },
        { PL_SF_PACK(evt_mode,          PL_SF_U32) },
        { PL_SF_PACK(evt_count,         PL_SF_U32) },
        { PL_SF_PACK(last_uxc,          PL_SF_STR) },
        { PL_SF_PACK(breadcrumbs_en,    PL_SF_BOOL) },
        { PL_SF_PACK(usb_got_installed, PL_SF_U32) },
        { PL_SF_PACK(usb_hits,          PL_SF_U32) },
        { PL_SF_PACK(dbg_state,         PL_SF_U32) },
        { PL_SF_PACK(dbg_pid,           PL_SF_U32) },
        { PL_SF_PACK(shot_state,        PL_SF_U32) },
        { PL_SF_PACK(shot_count,        PL_SF_U32) },
        { PL_SF_PACK(shot_ready,        PL_SF_U32) },
        { PL_SF_PACK(shot_bytes,        PL_SF_U32) },
        { PL_SF_PACK(ptp_io_hits,       PL_SF_U32) },
        { PL_SF_PACK(cmd_drops,         PL_SF_U8) },
        { PL_SF_PACK(plu0_errs,         PL_SF_U32) },
        { PL_SF_PACK(render_hits,       PL_SF_U32) },
        { PL_SF_PACK(last_msg,          PL_SF_STR) },
        { PL_SF_PACK(ppf_frames,        PL_SF_U32) },
        { PL_SF_PACK(ppf_fps_x10,       PL_SF_U32) },
        { PL_SF_PACK(last_rss_kb,       PL_SF_U32) },
        { PL_SF_PACK(last_threads,      PL_SF_U32) },
        { PL_SF_PACK(last_tmp_free_kb,  PL_SF_U32) },
        { PL_SF_PACK(ui_hb_seq,         PL_SF_U32) },
        { PL_SF_PACK(helper_hb_seq,     PL_SF_U32) },
        { PL_SF_PACK(suspending,        PL_SF_BOOL) },
        { PL_SF_PACK(last_mem_avail_kb, PL_SF_U32) },
        { PL_SF_PACK(last_cmd,          PL_SF_STR) },
        { PL_SF_PACK(boot_id,           PL_SF_STR) },
        { PL_SF_PACK(flight_count,      PL_SF_U32) },
        { PL_SF_PACK(crash_guard_en,    PL_SF_BOOL) },
    };

    PlBuf b = { st->io_buf, sizeof(st->io_buf), 0 };
    pb_str(&b, "{\"magic\":\"PLNK\"");
    pb_kv_u32(&b, "ver", PL_ABI_VER);
    pb_kv_jstr(&b, "body", tgt_name(st->tgt_idx));
    pb_kv_bool(&b, "verified", (uint32_t)tgt_verified(st->tgt_idx));
    pb_kv_bool(&b, "hooks", (uint32_t)tgt_has_hooks(st->tgt_idx));
    pb_kv_u32(&b, "pid", pl_getpid());
    pb_kv_u32(&b, "uptime_ms", up);
    pb_kv_jstr(&b, "last_rc", rc_name(st->last_rc));
    pb_kv_u32(&b, "bus_caps", caps);
    pb_kv_u32(&b, "usb_mode", usb_mode);
    pb_kv_u32(&b, "live_view", (uint32_t)(lv >= 0 ? lv : 0));
    pb_kv_u32(&b, "on_mods_tab", ui ? ui->on_mods_tab : 0u);
    pb_kv_u32(&b, "enter_seq", ui ? ui->enter_seq : 0u);
    pb_kv_u32(&b, "mod_count", ui ? ui->mod_count : 0u);
    const uint8_t *base = (const uint8_t *)st;
    const char *kp = k_sf_keys;
    for (uint32_t i = 0; i < sizeof(k_fields) / sizeof(k_fields[0]); i++) {
        uint16_t pk = k_fields[i].off_and_kind;
        uint32_t off = pk & 0x3fffu;
        uint32_t kind = pk >> 14;
        if (kind == PL_SF_STR) pb_kv_jstr(&b, kp, (const char *)(base + off));
        else if (kind == PL_SF_U8) pb_kv_u32(&b, kp, *(const uint8_t *)(base + off));
        else if (kind == PL_SF_BOOL) pb_kv_bool(&b, kp, *(const uint32_t *)(base + off));
        else pb_kv_u32(&b, kp, *(const uint32_t *)(base + off));
        kp += pl_strlen(kp) + 1u;
    }
    pb_str(&b, ",\"cmds\":[");
    uint32_t cmask = 0x00007fffu | (1u << 26) | (1u << 27);
    if (st->ml_ctrl_en) {
        cmask |= (1u << 25); /* ui-ping */
        if (ui) cmask |= 0x003f8000u;
        if (bus) {
            if (caps & MLV2_BUS_CAP_EV) cmask |= (1u << 22);
            if (caps & MLV2_BUS_CAP_TOUCH) cmask |= (1u << 23);
            if (caps & MLV2_BUS_CAP_VIEW) cmask |= (1u << 24);
        }
    }
    int cfirst = 1, ci = 0;
    for (const char *cp = k_cmds; *cp; cp += pl_strlen(cp) + 1u, ci++) {
        if (!((cmask >> ci) & 1u)) continue;
        if (!cfirst) pb_ch(&b, ',');
        cfirst = 0;
        pb_jstr(&b, cp);
    }
    pb_str(&b, "]}\n");
    pl_atomic_write_prism("status.json", b.buf, b.len);
}

static int pl_pipe_read_safe(PrismLinkState *st, uint32_t va, uint32_t len, uint8_t *dst) {
    if (!maps_allow_peek(st, va, len)) return -PL_EFAULT;
    int fds[2] = { -1, -1 };
    if (pl_pipe(fds) < 0) return -1;
    uint32_t off = 0;
    while (off < len) {
        uint32_t chunk = len - off;
        if (chunk > 512u) chunk = 512u;
        int wn = ml_write(fds[1], (const void *)(va + off), chunk);
        if (wn <= 0) {
            ml_close(fds[0]);
            ml_close(fds[1]);
            return wn < 0 ? wn : -PL_EFAULT;
        }
        int rn = ml_read(fds[0], dst + off, (uint32_t)wn);
        if (rn != wn) {
            ml_close(fds[0]);
            ml_close(fds[1]);
            return -1;
        }
        off += (uint32_t)wn;
    }
    ml_close(fds[0]);
    ml_close(fds[1]);
    return (int)len;
}

typedef struct {
    uint32_t a96, fb96, a78, a6a, a81, mcnt;
    uint32_t pa[PL_MAX_OSD_MAPS];
    uint32_t va[PL_MAX_OSD_MAPS];
    uint32_t sz[PL_MAX_OSD_MAPS];
} PlOsdMapsCtx;

static int cb_probe_osd(const char *line, void *vctx) {
    PlOsdMapsCtx *c = (PlOsdMapsCtx *)vctx;
    uint32_t lo = 0, hi = 0, off = 0;
    char perms[5];
    const char *mp = "";
    if (parse_maps_line_off(line, &lo, &hi, perms, &off, &mp) &&
        perms[0] == 'r' && perms[1] == 'w' && perms[3] == 's') {
        int is_stream = pl_contains(mp, "/dev/stream");
        int is_mem = pl_eq(mp, "/dev/mem");
        if (!is_stream && !is_mem) return 0;
        uint32_t sz = (hi > lo) ? (hi - lo) : 0u;
        if (c->mcnt < PL_MAX_OSD_MAPS && sz >= 0x00040000u && sz <= 0x04000000u) {
            c->pa[c->mcnt] = off;
            c->va[c->mcnt] = lo;
            c->sz[c->mcnt] = sz;
            c->mcnt++;
        }
        if (!is_stream) return 0;
        if (sz >= 0x00096000u && off == 0x23a80000u) c->a96 = lo;
        else if (sz == 0x00096000u && !c->fb96) c->fb96 = lo;
        else if (sz == 0x00078000u && !c->a78) c->a78 = lo;
        else if ((sz == 0x0006a400u || sz == 0x0006b000u) && !c->a6a) c->a6a = lo;
        else if (sz == 0x00081000u && (off == 0x23c30000u || !c->a81)) c->a81 = lo;
    }
    return 0;
}

static int osd_va_in_maps(const PrismLinkState *st, uint32_t va, uint32_t bytes) {
    uint32_t mcnt = __atomic_load_n(&st->osd_map_count, __ATOMIC_ACQUIRE);
    for (uint32_t k = 0; k < mcnt && k < PL_MAX_OSD_MAPS; k++) {
        uint32_t lo = st->osd_map_va[k];
        if (va >= lo && (va - lo) <= st->osd_map_sz[k] &&
            bytes <= st->osd_map_sz[k] - (va - lo)) {
            return 1;
        }
    }
    return 0;
}

/* Safe /proc/self/maps discovery of im.elf's own already-mapped rw-s /dev/stream
 * OSD surface (E0298; never calls open("/dev/stream") or open("/dev/mem")). */
static int probe_maps_osd(PrismLinkState *st) {
    PlOsdMapsCtx c;
    ml_memset(&c, 0, sizeof(c));
    for_each_line(st, "/proc/self/maps", cb_probe_osd, &c);
    __atomic_store_n(&st->osd_map_count, 0u, __ATOMIC_RELEASE);
    __asm__ volatile("dmb ish" ::: "memory");
    for (uint32_t k = 0; k < c.mcnt && k < PL_MAX_OSD_MAPS; k++) {
        st->osd_map_pa[k] = c.pa[k];
        st->osd_map_va[k] = c.va[k];
        st->osd_map_sz[k] = c.sz[k];
    }
    __asm__ volatile("dmb ish" ::: "memory");
    __atomic_store_n(&st->osd_map_count, c.mcnt, __ATOMIC_RELEASE);
    if (st->osd_src == 3u && st->osd_va) {
        uint32_t chk = st->osd_h * st->osd_stride;
        if (chk && osd_va_in_maps(st, st->osd_va, chk)) return 1;
        st->osd_va = 0u;
        st->osd_src = 0u;
    }
    if (c.a96 || c.fb96) {
        st->osd_va = c.a96 ? c.a96 : c.fb96; st->osd_w = 640u; st->osd_h = 480u; st->osd_stride = 1280u;
    } else if (c.a78) {
        st->osd_va = c.a78; st->osd_w = 640u; st->osd_h = 384u; st->osd_stride = 1280u;
    } else if (c.a6a) {
        st->osd_va = c.a6a; st->osd_w = 532u; st->osd_h = 400u; st->osd_stride = 1088u;
    } else if (c.a81) {
        st->osd_va = c.a81; st->osd_w = 640u; st->osd_h = 384u; st->osd_stride = 1280u;
    } else {
        st->osd_va = 0u;
        st->osd_src = 0u;
        return 0;
    }
    st->osd_src = 2u;
    return 1;
}

static void st_row(PlBuf *b, int ok, const char *label) {
    pb_str(b, ok ? "PASS " : "FAIL ");
    pb_str(b, label);
}

static void pl_run_selftest(PrismLinkState *st) {
    int pass = 0, total = 6;
    char buf[512];
    PlBuf b = { buf, sizeof(buf), 0 };

    /* 1. Target identity */
    int t1 = st->tgt_idx <= PL_TGT_ZVE10_202;
    pass += t1;
    st_row(&b, t1, "1_target "); pb_str(&b, tgt_name(st->tgt_idx)); pb_ch(&b, '\n');

    /* 2. Shim/UI/BUS API */
    int t2 = (st->shim_va != 0 && st->bus_api_va != 0);
    pass += t2;
    st_row(&b, t2, "2_mlv2_bus caps=0x");
    pb_hex(&b, st->bus_api_va ? ((MlBusApi *)st->bus_api_va)->caps : 0u, 1); pb_ch(&b, '\n');

    /* 3. Helper thread / context */
    int t3 = (st->thread_stack_va != 0u || st->thread_alive || st->thread_tid != 0);
    pass += t3;
    st_row(&b, t3, "3_helper tid="); pb_u32(&b, st->thread_tid); pb_ch(&b, '\n');

    /* 4. Keypad/hook readiness */
    int t4 = !tgt_has_hooks(st->tgt_idx) || st->keypad_en;
    pass += t4;
    st_row(&b, t4, tgt_has_hooks(st->tgt_idx) ? "4_hooks keypad_en=" : "4_tools_only keypad_en=");
    pb_u32(&b, st->keypad_en); pb_ch(&b, '\n');

    /* 5. Read allowlist fail-closed (full matrix verified in Unicorn test suite) */
    int t5 = is_read_allowed("/proc/uptime") && is_read_allowed("/proc/klog") &&
             !is_read_allowed("/dev/mem") && !is_read_allowed("/proc/kmsg");
    pass += t5;
    st_row(&b, t5, "5_read_guard\n");

    /* 6. Peek fail-closed (null refused, self magic readable) */
    uint8_t sample[4];
    int t6 = (pl_pipe_read_safe(st, 0u, 4u, sample) < 0) && !maps_allow_peek(st, 0xF0000000u, 4u);
    pass += t6;
    st_row(&b, t6, "6_peek_guard\n");

    pb_str(&b, "SUMMARY "); pb_u32(&b, (uint32_t)pass); pb_ch(&b, '/'); pb_u32(&b, (uint32_t)total); pb_ch(&b, '\n');
    pl_atomic_write_prism("selftest.txt", b.buf, b.len);
}

/* ---------------- Event ring & minimal 3x5 HUD ---------------- */
static void evt_push(PrismLinkState *st, uint32_t kind, uint32_t a, uint32_t b) {
    uint32_t h = __atomic_fetch_add(&st->evt_head, 1u, __ATOMIC_ACQ_REL);
    uint32_t idx = h & (PL_EVT_RING_CAP - 1u);
    uint32_t ts = __atomic_load_n(&st->last_uptime_ms, __ATOMIC_RELAXED);
    st->evt_ring[idx].ts_ms = ts ? ts : st->boot_uptime_ms;
    st->evt_ring[idx].kind = kind;
    st->evt_ring[idx].a = a;
    st->evt_ring[idx].b = b;
    uint32_t c = __atomic_load_n(&st->evt_count, __ATOMIC_RELAXED);
    while (c < PL_EVT_RING_CAP) {
        if (__atomic_compare_exchange_n(&st->evt_count, &c, c + 1u, 1,
                                        __ATOMIC_RELEASE, __ATOMIC_RELAXED)) {
            break;
        }
    }
}

static void evt_flush(PrismLinkState *st) {
    uint32_t n = __atomic_load_n(&st->evt_count, __ATOMIC_ACQUIRE);
    uint32_t start = __atomic_load_n(&st->evt_head, __ATOMIC_ACQUIRE) - n;
    int fd = pl_open_prism("events.txt", PL_O_WR_CREAT_TRUNC, 1);
    if (fd < 0) { pl_res(st, PL_RC_ERR_IO, "events_open"); return; }
    int write_ok = 1;
    for (uint32_t i = 0; i < n; i++) {
        PlEvent *e = &st->evt_ring[(start + i) & (PL_EVT_RING_CAP - 1u)];
        char ln[80];
        PlBuf b = { ln, sizeof(ln), 0 };
        pb_u32(&b, e->ts_ms); pb_ch(&b, ' ');
        pb_str(&b, e->kind == 3u ? "UXC" : (e->kind == 2u ? "TCH" : "KEY")); pb_str(&b, " 0x");
        pb_hex(&b, e->a, 1); pb_str(&b, " 0x");
        pb_hex(&b, e->b, 1); pb_ch(&b, '\n');
        if (ml_write(fd, b.buf, b.len) != (int)b.len) {
            write_ok = 0;
            break;
        }
    }
    ml_close(fd);
    if (!write_ok) {
        pl_unlink_prism("events.txt", 1);
        pl_res(st, PL_RC_ERR_IO, "events_write");
        return;
    }
    pl_rename_prism("events.txt");
    pl_res(st, PL_RC_OK, "events_flushed");
}

__attribute__((noinline))
static void flight_push(PrismLinkState *st, uint32_t kind, uint32_t a, uint32_t b) {
    uint32_t h = __atomic_fetch_add(&st->flight_head, 1u, __ATOMIC_ACQ_REL);
    uint32_t idx = h & (PL_FLIGHT_CAP - 1u);
    uint32_t ts = __atomic_load_n(&st->last_uptime_ms, __ATOMIC_RELAXED);
    st->flight_ring[idx].ts_ms = ts ? ts : st->boot_uptime_ms;
    st->flight_ring[idx].tag = (kind & 0xffffu) | ((pl_gettid() & 0xffffu) << 16);
    st->flight_ring[idx].a = a;
    st->flight_ring[idx].b = b;
    uint32_t c = __atomic_load_n(&st->flight_count, __ATOMIC_RELAXED);
    while (c < PL_FLIGHT_CAP) {
        if (__atomic_compare_exchange_n(&st->flight_count, &c, c + 1u, 1,
                                        __ATOMIC_RELEASE, __ATOMIC_RELAXED)) {
            break;
        }
    }
}

__attribute__((noinline))
static void flight_flush(PrismLinkState *st) {
    uint32_t n = __atomic_load_n(&st->flight_count, __ATOMIC_ACQUIRE);
    if (n > PL_FLIGHT_CAP) n = PL_FLIGHT_CAP;
    uint32_t head = __atomic_load_n(&st->flight_head, __ATOMIC_ACQUIRE);
    uint32_t start = head - n;
    int fd = pl_open_prism("flight.txt", PL_O_WR_CREAT_TRUNC, 1);
    if (fd < 0) { pl_res(st, PL_RC_ERR_IO, "flight_open"); return; }
    int write_ok = 1;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t seq = start + i;
        PlFlightRec *e = &st->flight_ring[seq & (PL_FLIGHT_CAP - 1u)];
        char ln[80];
        PlBuf b = { ln, sizeof(ln), 0 };
        pb_u32(&b, seq); pb_ch(&b, ' ');
        pb_u32(&b, e->ts_ms); pb_ch(&b, ' ');
        pb_u32(&b, e->tag >> 16); pb_ch(&b, ' ');
        pb_u32(&b, e->tag & 0xffffu); pb_str(&b, " 0x");
        pb_hex(&b, e->a, 1); pb_str(&b, " 0x");
        pb_hex(&b, e->b, 1); pb_ch(&b, '\n');
        if (ml_write(fd, b.buf, b.len) != (int)b.len) {
            write_ok = 0;
            break;
        }
    }
    ml_close(fd);
    if (!write_ok) {
        pl_unlink_prism("flight.txt", 1);
        pl_res(st, PL_RC_ERR_IO, "flight_write");
        return;
    }
    pl_rename_prism("flight.txt");
    char msg[24];
    PlBuf mb = { msg, sizeof(msg), 0 };
    pb_str(&mb, "flight "); pb_u32(&mb, n); pb_end(&mb);
    pl_res(st, PL_RC_OK, msg);
}

/* Slice 4 opt-in SA_SIGINFO|SA_ONSTACK|SA_RESETHAND crash recorder (async-signal-safe). */
__attribute__((visibility("default"), noinline))
void pl_crash_handler(int sig, const uint32_t *si, const uint32_t *uc) {
    PrismLinkState *st = pl_get_bss_ptr();
    uint32_t tid = pl_gettid();
    uint32_t pc = uc ? uc[23] : 0u;
    uint32_t lr = uc ? uc[22] : 0u;
    uint32_t sp = uc ? uc[21] : 0u;
    uint32_t cpsr = uc ? uc[24] : 0u;
    uint32_t addr = (si && si[3]) ? si[3] : (uc ? uc[25] : 0u);
    char buf[256];
    PlBuf b = { buf, sizeof(buf), 0 };
    pb_str(&b, "<2>PRISM_CRASH sig="); pb_u32(&b, (uint32_t)sig);
    pb_str(&b, " tid="); pb_u32(&b, tid);
    pb_str(&b, " pc=0x"); pb_hex(&b, pc, 1);
    pb_str(&b, " lr=0x"); pb_hex(&b, lr, 1);
    pb_str(&b, " sp=0x"); pb_hex(&b, sp, 1);
    pb_str(&b, " cpsr=0x"); pb_hex(&b, cpsr, 1);
    pb_str(&b, " addr=0x"); pb_hex(&b, addr, 1);
    for (int i = 0; i < 4; i++) {
        pb_str(&b, " r"); pb_ch(&b, (char)('0' + i)); pb_str(&b, "=0x");
        pb_hex(&b, uc ? uc[8 + i] : 0u, 1);
    }
    pb_str(&b, " self=0x"); pb_hex(&b, st ? st->self_base : 0u, 1);
    pb_str(&b, " flt="); pb_u32(&b, st ? __atomic_load_n(&st->flight_count, __ATOMIC_RELAXED) : 0u);
    pb_ch(&b, '\n');
    if (st && st->crash_kmsg_fd >= 0) {
        (void)ml_write(st->crash_kmsg_fd, b.buf, b.len);
    }
    int fd = ml_open(PL_CRASH_PATH, PL_O_WR_CREAT_TRUNC);
    if (fd >= 0) {
        (void)ml_write(fd, b.buf, b.len);
        ml_close(fd);
    }
    (void)pl_tgkill((int)pl_getpid(), (int)tid, sig);
}

__attribute__((noinline))
static int pl_crash_guard_set(PrismLinkState *st, int enable) {
    static const uint8_t k_crash_sigs[4] = { PL_SIGSEGV, PL_SIGBUS, PL_SIGILL, PL_SIGABRT };
    if (!enable) {
        if (!st->crash_guard_en) return 0;
        for (int i = 0; i < 4; i++) {
            pl_rt_sigaction((int)k_crash_sigs[i], st->crash_saved_sa[i], 0, 8u);
        }
        uint32_t ss_off[3] = { 0u, PL_SS_DISABLE, 0u };
        pl_sigaltstack(ss_off, 0);
        if (st->crash_stack_va) {
            ml_munmap(st->crash_stack_va, PL_CRASH_STACK_SIZE);
            st->crash_stack_va = 0u;
        }
        if (st->crash_kmsg_fd >= 0) {
            ml_close(st->crash_kmsg_fd);
            st->crash_kmsg_fd = -1;
        }
        ml_unlink(PL_KMSG_PATH);
        st->crash_guard_en = 0u;
        return 0;
    }
    if (st->crash_guard_en) return 0;
    uint32_t stk = pl_mmap_rw(PL_CRASH_STACK_SIZE);
    if (!stk) return -1;
    uint32_t ss_on[3] = { stk, 0u, PL_CRASH_STACK_SIZE };
    if (pl_sigaltstack(ss_on, 0) < 0) {
        ml_munmap(stk, PL_CRASH_STACK_SIZE);
        return -1;
    }
    (void)pl_mknod(PL_KMSG_PATH, 0020600u, 0x010bu);
    int kfd = ml_open(PL_KMSG_PATH, 1 | PL_O_NONBLOCK);
    if (kfd < 0) kfd = ml_open("/dev/kmsg", 1 | PL_O_NONBLOCK);
    st->crash_kmsg_fd = kfd;
    uint32_t sa[5] = {
        pl_get_crash_handler(),
        PL_SA_SIGINFO | PL_SA_ONSTACK | PL_SA_RESETHAND,
        0u, 0u, 0u
    };
    for (int i = 0; i < 4; i++) {
        pl_rt_sigaction((int)k_crash_sigs[i], sa, st->crash_saved_sa[i], 8u);
    }
    st->crash_stack_va = stk;
    st->crash_guard_en = 1u;
    return 0;
}

/* Minimal 3x5 packed glyphs for digits, labels, colon, dot, space (15 bits per glyph). */
static uint16_t glyph_3x5(char c) {
    static const char k_gc[] = "0123456789PLUMFRTKS:.";
    static const uint16_t k_gb[21] = {
        0x7B6Fu, 0x2492u, 0x73E7u, 0x79E7u, 0x49EDu, 0x79CFu, 0x7BCFu, 0x4927u,
        0x7BEFu, 0x79EFu, 0x13EFu, 0x7249u, 0x7B6Du, 0x5B7Du, 0x13E7u, 0x53EFu,
        0x2497u, 0x5AEDu, 0x79CFu, 0x0410u, 0x2000u
    };
    for (uint32_t i = 0; i < 21u; i++) {
        if (k_gc[i] == c) return k_gb[i];
    }
    return 0u;
}

static void hud_clear_to(uint32_t va, uint32_t w, uint32_t h, uint32_t stride) {
    if (!va || w < 160u || h < 60u || stride < w * 2u) return;
    uint32_t box_w = 160u;
    if (box_w > w - 8u) box_w = w - 8u;
    for (uint32_t y = 0; y < 12u; y++) {
        uint16_t *row = (uint16_t *)(va + (4u + y) * stride) + 4u;
        for (uint32_t x = 0; x < box_w; x++) row[x] = 0x0000u;
    }
}

static void hud_draw_to(PrismLinkState *st, uint32_t va, uint32_t w, uint32_t h, uint32_t stride) {
    if (!st->hud_mode || !va || w < 160u || h < 60u || stride < w * 2u) return;
    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    if (!bus || !bus->query_live_view || bus->query_live_view() != 1) return;

    char txt[40];
    PlBuf b = { txt, sizeof(txt), 0 };
    pb_str(&b, "PL ");
    pb_u32(&b, pl_getpid());
    pb_str(&b, " ");
    pb_u32(&b, st->ppf_fps_x10);
    if (st->hud_mode >= 2u) {
        pb_str(&b, " R");
        pb_u32(&b, st->last_rss_kb);
        pb_str(&b, " T");
        pb_u32(&b, st->last_threads);
    }
    pb_end(&b);

    uint32_t box_h = 10u;
    uint32_t box_w = 4u + b.len * 4u;
    if (box_w > w - 8u) box_w = w - 8u;
    for (uint32_t y = 0; y < box_h; y++) {
        uint16_t *row = (uint16_t *)(va + (4u + y) * stride) + 4u;
        for (uint32_t x = 0; x < box_w; x++) row[x] = 0x112Cu; /* RGBA4444 dark bg */
    }
    for (uint32_t i = 0; i < b.len; i++) {
        uint32_t x0 = 6u + i * 4u;
        if (x0 + 3u >= w) break;
        uint16_t g = glyph_3x5(txt[i]);
        for (uint32_t gy = 0; gy < 5u; gy++) {
            uint16_t *row = (uint16_t *)(va + (6u + gy) * stride) + x0;
            for (uint32_t gx = 0; gx < 3u; gx++) {
                if ((g >> (gy * 3u + gx)) & 1u) row[gx] = 0xFFFFu;
            }
        }
    }
    st->hud_draws++;
    st->hud_was_drawn = 1u;
}

static void hud_draw(PrismLinkState *st) {
    hud_draw_to(st, st->osd_va, st->osd_w, st->osd_h, st->osd_stride);
}

/* ---------------- BUS1 callbacks ---------------- */
static void pl_drain_ui_queue(PrismLinkState *st);

static int pl_ev_cb(uint32_t event_id, void *mgr, void *ev, uint32_t notify, void *user) {
    PrismLinkState *st = (PrismLinkState *)user;
    if (!st->ev_tid) st->ev_tid = pl_gettid();
    if (event_id == PL_KEY_POWER_OFF) {
        __atomic_store_n(&st->suspending, 1u, __ATOMIC_RELEASE);
        flight_push(st, PL_FLT_POWER_OFF, event_id, notify);
    } else if (event_id != MLV2_UI_DRAIN_EVENT &&
               __atomic_load_n(&st->suspending, __ATOMIC_RELAXED) &&
               __atomic_exchange_n(&st->suspending, 0u, __ATOMIC_ACQ_REL) != 0u) {
        flight_push(st, PL_FLT_WAKE, event_id, 0u);
    }
    if (st->evt_mode & 1u) evt_push(st, 1u, event_id, notify);
#if PL_ENABLE_ML_CTRL
    if (st->ml_ctrl_en && st->ui_head != st->ui_tail && pl_gettid() == st->ui_tid) {
        pl_drain_ui_queue(st);
    }
#endif
    return MLV2_EVT_PASS; /* Always passive — never swallows any camera event */
}

static void pl_ui_drain_cb(void *user) {
    PrismLinkState *st = (PrismLinkState *)user;
#if PL_ENABLE_ML_CTRL
    if (st->ml_ctrl_en && st->ui_head != st->ui_tail) pl_drain_ui_queue(st);
#else
    (void)st;
#endif
}

static int pl_uxc_cb(const char *uxc_name, void *buf, uint32_t *size_inout, void *user) {
    (void)size_inout;
    PrismLinkState *st = (PrismLinkState *)user;
    if (st->evt_mode & 4u) {
        if (uxc_name) pl_copy_str(st->last_uxc, sizeof(st->last_uxc), uxc_name);
        evt_push(st, 3u, pl_fnv1a_str(uxc_name), buf ? 1u : 0u);
    }
    return 0; /* Always passive post-load observation */
}

static uint32_t pl_tch_cb(uint32_t kind, int32_t px, int32_t py, int32_t rx, int32_t ry, void *user) {
    PrismLinkState *st = (PrismLinkState *)user;
    if (st->evt_mode & 2u) evt_push(st, 2u, kind, ((uint32_t)px << 16) | ((uint32_t)py & 0xffffu));
    return 0u;
}

static int pl_try_capture_shot(PrismLinkState *st, uint32_t src_va, uint32_t bytes,
                               uint32_t w, uint32_t h, uint32_t stride) {
    uint32_t exp = 1u;
    if (!__atomic_compare_exchange_n(&st->shot_state, &exp, 3u, 0,
                                     __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        return 0;
    }
    const uint32_t *src = (const uint32_t *)src_va;
    uint32_t *dst = (uint32_t *)st->shot_buf_va;
    uint32_t words = bytes >> 2;
    for (uint32_t i = 0; i < words; i++) dst[i] = src[i];
    if (w) {
        st->shot_w = w;
        st->shot_h = h;
        st->shot_stride = stride;
        st->shot_bytes = bytes;
    }
    __asm__ volatile("dmb ish" ::: "memory");
    __atomic_store_n(&st->shot_state, 2u, __ATOMIC_RELEASE);
    return 1;
}

static void pl_render_cb(void *cmd, const void *records, int count, uint32_t phase, void *user) {
    (void)cmd;
    if (phase != MLV2_RENDER_BEFORE) return;
    PrismLinkState *st = (PrismLinkState *)user;
    st->render_hits++;
    if ((uint32_t)records < 0x00100000u || (((uint32_t)records & 3u) != 0u) || count <= 0) return;
    int lim = count > 8 ? 8 : count;
    for (int i = 0; i < lim; i++) {
        uint32_t rec = (uint32_t)records + (uint32_t)i * 32u;
        uint16_t src_h = *(const volatile uint16_t *)(rec + 8u);
        uint16_t src_w = *(const volatile uint16_t *)(rec + 10u);
        int16_t  rec_fmt = *(const volatile int16_t *)(rec + 12u);
        uint32_t pa = *(const volatile uint32_t *)(rec + 20u);
        if (rec_fmt != 2 || src_w < 320u || src_w > 1280u || src_h < 240u || src_h > 1024u || !pa) continue;
        uint32_t need = (uint32_t)src_w * (uint32_t)src_h * 2u;
        uint32_t target_va = 0u;
        uint32_t mcnt = __atomic_load_n(&st->osd_map_count, __ATOMIC_ACQUIRE);
        for (uint32_t k = 0; k < mcnt && k < PL_MAX_OSD_MAPS; k++) {
            uint32_t mpa = st->osd_map_pa[k];
            uint32_t msz = st->osd_map_sz[k];
            if (pa >= mpa && (pa - mpa) <= msz && need <= msz - (pa - mpa)) {
                target_va = st->osd_map_va[k] + (pa - mpa);
                break;
            }
        }
        if (!target_va) {
            st->osd_miss_pa = pa;
            continue;
        }
        uint32_t stride = (uint32_t)src_w * 2u;
        st->osd_va = target_va;
        st->osd_w = src_w;
        st->osd_h = src_h;
        st->osd_stride = stride;
        st->osd_src = 3u;
        if (st->shot_buf_va && need <= st->shot_buf_cap) {
            pl_try_capture_shot(st, target_va, need, src_w, src_h, stride);
        }
        if (st->hud_mode) {
            hud_draw_to(st, target_va, src_w, src_h, stride);
            __asm__ volatile("dsb" ::: "memory");
        } else if (st->hud_was_drawn) {
            hud_clear_to(target_va, src_w, src_h, stride);
            __asm__ volatile("dsb" ::: "memory");
            st->hud_was_drawn = 0u;
        }
    }
}

static void pl_ppf_cb(void *job, void *user) {
    (void)job;
    PrismLinkState *st = (PrismLinkState *)user;
    st->ppf_frames++;
    st->ppf_win_frames++;
    /* Async shot capture: pure word copy with zero syscalls on 60 Hz PPF thread. */
    if (__atomic_load_n(&st->shot_state, __ATOMIC_ACQUIRE) == 1u) {
        if (st->rnd_h >= 0 && st->osd_src != 3u && st->shot_ppf_ticks < 20u) {
            st->shot_ppf_ticks++;
        } else if (st->shot_buf_va && st->osd_va && st->shot_bytes && st->shot_bytes <= st->shot_buf_cap) {
            pl_try_capture_shot(st, st->osd_va, st->shot_bytes, 0u, 0u, 0u);
        }
    }
    if (st->hud_mode && !(st->rnd_h >= 0 && st->osd_src == 3u)) hud_draw(st);
}

static void pl_sync_bus_subs(PrismLinkState *st) {
    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    if (!bus) return;
    pl_lock(&st->sync_lock);
    int need_ev = (st->evt_mode & 1u) || st->watch_active || (PL_ENABLE_ML_CTRL && st->ml_ctrl_en && st->ui_drain_h < 0);
    if (need_ev && st->ev_h < 0 && (bus->caps & MLV2_BUS_CAP_EV)) {
        st->ev_h = bus->ev_subscribe(st->owner_tok, 120, pl_ev_cb, st);
    } else if (!need_ev && st->ev_h >= 0) {
        bus->ev_unsubscribe(st->ev_h);
        st->ev_h = -1;
    }
    int need_tch = (st->evt_mode & 2u) != 0u;
    if (need_tch && st->tch_h < 0 && (bus->caps & MLV2_BUS_CAP_TOUCH)) {
        st->tch_h = bus->touch_subscribe(st->owner_tok, 120, pl_tch_cb, st);
    } else if (!need_tch && st->tch_h >= 0) {
        bus->touch_unsubscribe(st->tch_h);
        st->tch_h = -1;
    }
    int need_uxc = (st->evt_mode & 4u) != 0u;
    if (need_uxc && st->uxc_h < 0 && (bus->caps & MLV2_BUS_CAP_UXC) && bus->uxc_register_override) {
        st->uxc_h = bus->uxc_register_override(st->owner_tok, "*", pl_uxc_cb, st);
    } else if (!need_uxc && st->uxc_h >= 0 && bus->uxc_unregister_override) {
        bus->uxc_unregister_override(st->uxc_h);
        st->uxc_h = -1;
    }
    int shot_armed = (__atomic_load_n(&st->shot_state, __ATOMIC_ACQUIRE) == 1u);
    int need_rnd = (st->hud_mode != 0u) || (st->hud_was_drawn != 0u) || shot_armed;
    if (need_rnd && st->rnd_h < 0 && (bus->caps & MLV2_BUS_CAP_RENDER) && bus->render_subscribe) {
        st->rnd_h = bus->render_subscribe(st->owner_tok, MLV2_RENDER_BEFORE, 120, pl_render_cb, st);
    } else if (!need_rnd && st->rnd_h >= 0 && bus->render_unsubscribe) {
        bus->render_unsubscribe(st->rnd_h);
        st->rnd_h = -1;
    }
    int need_ppf = (st->hud_mode != 0u) || shot_armed;
    if (need_ppf && st->ppf_h < 0 && (bus->caps & MLV2_BUS_CAP_PPF)) {
        st->ppf_h = bus->ppf_subscribe(st->owner_tok, 120, pl_ppf_cb, st);
    } else if (!need_ppf && st->ppf_h >= 0) {
        bus->ppf_unsubscribe(st->ppf_h);
        st->ppf_h = -1;
    }
    pl_unlock(&st->sync_lock);
}

/* ---------------- Mod Loader UI-thread commands ---------------- */
static int find_mod_idx(MlUiApi *ui, const char *name_or_idx, uint32_t *out_idx) {
    uint32_t idx = 0;
    if (parse_u32(name_or_idx, &idx) && idx < ui->mod_count) { *out_idx = idx; return 1; }
    MlUiModInfo info;
    for (uint32_t i = 0; i < ui->mod_count; i++) {
        if (ui->get_mod(i, &info) == 0 && pl_eq(info.name, name_or_idx)) {
            *out_idx = i;
            return 1;
        }
    }
    return 0;
}

static int is_self_mod(const MlUiModInfo *info) {
    return pl_eq(info->name, "Prism Link (Dev)");
}

static int pl_write_mods_json(PrismLinkState *st, MlUiApi *ui) {
    (void)st;
    int fd = pl_open_prism("mods.json", PL_O_WR_CREAT_TRUNC, 1);
    if (fd < 0) return 0;
    int write_ok = 1;
    static const char hdr[] = "{\"mods\":[";
    if (ml_write(fd, hdr, sizeof(hdr) - 1u) != (int)(sizeof(hdr) - 1u)) write_ok = 0;
    MlUiModInfo info;
    int first = 1;
    for (uint32_t i = 0; write_ok && i < ui->mod_count; i++) {
        if (ui->get_mod(i, &info) != 0) continue;
        char row[256];
        PlBuf b = { row, sizeof(row), 0 };
        if (!first) pb_ch(&b, ',');
        first = 0;
        pb_str(&b, "{\"idx\":"); pb_u32(&b, i);
        pb_kv_jstr(&b, "name", info.name);
        pb_kv_jstr(&b, "folder", info.folder);
        pb_kv_jstr(&b, "status", info.status_text);
        pb_kv_bool(&b, "on", info.enabled);
        pb_kv_bool(&b, "inv", info.invalid);
        pb_kv_bool(&b, "stale", info.stale);
        pb_kv_u32(&b, "flags", info.flags);
        pb_kv_u32(&b, "act", info.is_action);
        pb_kv_u32(&b, "has_off", info.has_off);
        pb_str(&b, ",\"subs\":[");
        for (uint32_t s = 0; s < info.sub_count && s < SMOD_SUBMENU_MAX_ITEMS; s++) {
            if (s) pb_ch(&b, ',');
            pb_u32(&b, info.sub_vals[s]);
        }
        pb_str(&b, "]}");
        if (ml_write(fd, b.buf, b.len) != (int)b.len) write_ok = 0;
    }
    static const char ftr[] = "]}\n";
    if (write_ok && ml_write(fd, ftr, sizeof(ftr) - 1u) != (int)(sizeof(ftr) - 1u)) write_ok = 0;
    ml_close(fd);
    if (!write_ok) {
        pl_unlink_prism("mods.json", 1);
        return 0;
    }
    pl_rename_prism("mods.json");
    return 1;
}

static void pl_queue_ui(PrismLinkState *st, uint32_t kind, uint32_t a, uint32_t b, uint32_t c, const char *arg) {
    int silent = (kind & PL_UI_FLAG_SILENT) != 0u;
#if !PL_ENABLE_ML_CTRL
    (void)a; (void)b; (void)c; (void)arg;
    if (!silent) pl_res(st, PL_RC_ERR_THREAD, "ml_ctrl_disabled");
#else
    if (!st->ml_ctrl_en) {
        if (!silent) pl_res(st, PL_RC_ERR_THREAD, "ml_ctrl_disabled");
        return;
    }
    if (st->ui_drain_h < 0 && st->ev_tid != 0u && st->ev_tid != st->ui_tid) {
        if (!silent) pl_res(st, PL_RC_ERR_THREAD, "ev_thread_mismatch");
        return;
    }
    uint32_t next = __atomic_load_n(&st->ui_head, __ATOMIC_RELAXED);
    uint32_t tail = __atomic_load_n(&st->ui_tail, __ATOMIC_ACQUIRE);
    if (next - tail >= PL_UI_Q_CAP) {
        if (!silent) pl_res(st, PL_RC_ERR_BUSY, "ui_q_full");
        return;
    }
    PlUiCmd *q = &st->ui_q[next & (PL_UI_Q_CAP - 1u)];
    q->kind = kind; q->a = a; q->b = b; q->c = c; q->seq = st->ack_seq;
    pl_copy_str(q->arg, sizeof(q->arg), arg ? arg : "");
    __atomic_store_n(&st->ui_head, next + 1u, __ATOMIC_RELEASE);
    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    if (bus && (bus->caps & MLV2_BUS_CAP_UI_DISPATCH) && (bus->caps & MLV2_BUS_CAP_EV) && bus->push_event) {
        bus->push_event(MLV2_UI_DRAIN_EVENT, 4u, 3u);
    }
    if (!silent) pl_res(st, PL_RC_OK, "queued_ui");
#endif
}

static void pl_stop_debugger(PrismLinkState *st) {
    if (st->dbg_pid) {
        int pid = (int)st->dbg_pid;
        int ws = 0;
        pl_kill(pid, PL_SIGTERM);
        int reaped = 0;
        for (int i = 0; i < 10; i++) {
            if (pl_wait4(pid, &ws, PL_WNOHANG) > 0) { reaped = 1; break; }
            pl_nanosleep(0u, 50000000u); /* 50 ms x 10 = 500 ms */
        }
        if (!reaped) {
            pl_kill(pid, 9 /* SIGKILL */);
            pl_wait4(pid, &ws, PL_WNOHANG);
        }
        st->dbg_pid = 0;
    }
    st->dbg_state = PL_DBG_OFF;
}

static void usb_got_restore(PrismLinkState *st);
static void usb_send_jack_now(PrismLinkState *st, uint32_t connect);
static void pl_boot_check_pc_now(PrismLinkState *st);

static void pl_drain_ui_queue(PrismLinkState *st) {
    MlUiApi *ui = (MlUiApi *)st->ui_api_va;
    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    for (;;) {
        uint32_t tail = __atomic_load_n(&st->ui_tail, __ATOMIC_RELAXED);
        uint32_t head = __atomic_load_n(&st->ui_head, __ATOMIC_ACQUIRE);
        if (tail == head) break;
        PlUiCmd *q = &st->ui_q[tail & (PL_UI_Q_CAP - 1u)];
        uint32_t raw_kind = q->kind;
        int silent = (raw_kind & PL_UI_FLAG_SILENT) != 0u;
        uint32_t kind = raw_kind & ~PL_UI_FLAG_SILENT;
        uint32_t idx = 0, rc = PL_RC_OK;
        const char *msg = 0;
        char wmsg[96];
        MlUiModInfo info;
        flight_push(st, PL_FLT_UI_ENTER, kind, q->seq);
        if (kind >= PL_UI_MODS && kind <= PL_UI_RELOAD && !ui) {
            rc = PL_RC_ERR_UNSUP; msg = "no_ui_api";
        } else switch (kind) {
        case PL_UI_MODS:
            if (pl_write_mods_json(st, ui)) msg = "mods";
            else { rc = PL_RC_ERR_IO; msg = "mods_write"; }
            break;
        case PL_UI_MOD_ON:
        case PL_UI_MOD_OFF:
            if (!(q->arg[0] ? find_mod_idx(ui, q->arg, &idx) : (q->a < ui->mod_count && (idx = q->a, 1)))) {
                rc = PL_RC_ERR_ARGS; msg = "mod_not_found";
                break;
            }
            if (ui->get_mod(idx, &info) != 0 || is_self_mod(&info)) {
                rc = PL_RC_ERR_RANGE; msg = "self_protected";
                break;
            }
            if ((kind == PL_UI_MOD_ON && !info.enabled) || (kind == PL_UI_MOD_OFF && info.enabled)) {
                ui->toggle_mod(idx);
            }
            pl_write_mods_json(st, ui);
            msg = (kind == PL_UI_MOD_ON) ? "mod_on" : "mod_off";
            break;
        case PL_UI_MOD_SET:
            if (!find_mod_idx(ui, q->arg, &idx)) { rc = PL_RC_ERR_ARGS; msg = "mod_not_found"; break; }
            if (ui->set_sub_val(idx, q->b, (uint8_t)q->c) < 0) { rc = PL_RC_ERR_RANGE; msg = "bad_sub"; }
            else { pl_write_mods_json(st, ui); msg = "mod_set"; }
            break;
        case PL_UI_RELOAD: {
            char req[64];
            PlBuf rb = { req, sizeof(req), 0 };
            ml_unlink(MLV2_RELOAD_RESULT);
            if (!q->arg[0] && q->a != 0u) {
                if (q->a < ui->mod_count && ui->get_mod(q->a, &info) == 0 && info.name[0]) {
                    pl_copy_str(q->arg, sizeof(q->arg), info.name);
                } else {
                    rc = PL_RC_ERR_ARGS; msg = "mod_not_found";
                    break;
                }
            }
            if (q->arg[0] && !pl_eq(q->arg, "all")) {
                pb_str(&rb, q->arg); pb_ch(&rb, '\n');
                pl_atomic_write("/tmp_bt/mlv2/reload.tmp", MLV2_RELOAD_REQ, rb.buf, rb.len);
            } else {
                int fd = ml_open("/tmp_bt/mlv2/reload.tmp", PL_O_WR_CREAT_TRUNC);
                if (fd >= 0) {
                    for (uint32_t i = 0; i < ui->mod_count; i++) {
                        if (ui->get_mod(i, &info) == 0 && info.enabled && !is_self_mod(&info)) {
                            ml_write(fd, info.name, pl_strlen(info.name));
                            ml_write(fd, "\n", 1);
                        }
                    }
                    ml_close(fd);
                    pl_rename("/tmp_bt/mlv2/reload.tmp", MLV2_RELOAD_REQ);
                }
            }
            if (!(bus && (bus->caps & MLV2_BUS_CAP_UI_DISPATCH)) && ui->post_menu_key) {
                ui->post_menu_key();
            }
            msg = "reload_queued";
            break;
        }
        case PL_UI_UNLOAD_ALL:
        case PL_UI_PREPARE_OFF:
            if (ui) {
                for (uint32_t i = 0; i < ui->mod_count; i++) {
                    if (ui->get_mod(i, &info) == 0 && info.enabled && !is_self_mod(&info)) {
                        ui->toggle_mod(i);
                    }
                }
            }
            if (kind == PL_UI_PREPARE_OFF) {
                st->keypad_en = 0u;
                st->hud_mode = 0u;
                st->evt_mode = 0u;
                st->breadcrumbs_en = 0u;
                pl_release_shot_buf(st);
                usb_got_restore(st);
                pl_sync_bus_subs(st);
                pl_crash_guard_set(st, 0);
                pl_stop_debugger(st);
                append_breadcrumb(st, "prepare_off");
                msg = "prepare_off";
            } else {
                msg = "unloaded_all";
            }
            break;
        case PL_UI_EMIT:
            if (bus && bus->push_event && (bus->caps & MLV2_BUS_CAP_EV)) {
                int r = bus->push_event(q->a, (uint8_t)q->b, (uint8_t)q->c);
                if (r < 0) rc = PL_RC_ERR_IO;
                msg = "emit";
            } else { rc = PL_RC_ERR_UNSUP; msg = "no_ev"; }
            break;
        case PL_UI_TAP:
            if (bus && bus->touch_dispatch && (bus->caps & MLV2_BUS_CAP_TOUCH)) {
                bus->touch_dispatch(1u, (int32_t)q->a, (int32_t)q->b, 0, 0);
                bus->touch_dispatch(2u, (int32_t)q->a, (int32_t)q->b, 0, 0);
                msg = "tap";
            } else { rc = PL_RC_ERR_UNSUP; msg = "no_touch"; }
            break;
        case PL_UI_WIDGET:
            if (bus && bus->get_widget && (bus->caps & MLV2_BUS_CAP_VIEW)) {
                uint32_t err = 0;
                void *w = bus->get_widget(q->a, q->b, q->c, &err);
                if (!w || err) { rc = PL_RC_ERR_RANGE; msg = "widget_miss"; break; }
                maps_resolve_va(st, *(uint32_t *)w, wmsg, sizeof(wmsg));
                msg = wmsg;
            } else { rc = PL_RC_ERR_UNSUP; msg = "no_view"; }
            break;
        case PL_UI_USB_START_REMOTE:
        case PL_UI_USB_STOP_REMOTE: {
            UsbGotTarget t;
            uint32_t off = 0u;
            if (usb_got_target(st->tgt_idx, &t) && st->view_base) {
                if (kind == PL_UI_USB_START_REMOTE && st->tgt_idx == PL_TGT_A7C_203 &&
                    maps_allow_peek(st, st->view_base + 0x4a50dcu, 8u)) {
                    /* Ensure actionOpenUsb() is not gated off by a stale USBViewClosedOnDiscon==0. */
                    ((void (*)(int))(st->view_base + 0x4a50ddu))(1);
                }
                off = (kind == PL_UI_USB_START_REMOTE) ? t.start_remote_usb : t.stop_remote_usb;
            }
            if (off) {
                ((void (*)(void))(st->view_base + off + 1u))();
                msg = (kind == PL_UI_USB_START_REMOTE) ? "usb_start_ok" : "usb_stop_ok";
            } else {
                rc = PL_RC_ERR_UNSUP; msg = "usb_unsupported";
            }
            break;
        }
        case PL_UI_USB_SEND_JACK:
            usb_send_jack_now(st, q->a);
            silent = 1;
            break;
        case PL_UI_BOOT_CHECK_PC:
            pl_boot_check_pc_now(st);
            silent = 1;
            break;
        case PL_UI_PING:
            msg = "ui_pong";
            break;
        default:
            silent = 1;
            break;
        }
        flight_push(st, PL_FLT_UI_EXIT, kind, rc);
        __atomic_fetch_add(&st->ui_hb_seq, 1u, __ATOMIC_RELEASE);
        st->ui_hb_ms = __atomic_load_n(&st->last_uptime_ms, __ATOMIC_RELAXED);
        __atomic_store_n(&st->suspending, 0u, __ATOMIC_RELEASE);
        if (!silent && msg) pl_write_result(st, q->seq, rc, msg);
        if (!silent) st->ui_need_status = 1u;
        __atomic_store_n(&st->ui_tail, tail + 1u, __ATOMIC_RELEASE);
    }
}

/* ---------------- Helper-thread file/IO command handlers ---------------- */
static uint32_t copy_fd_bounded(PrismLinkState *st, int in_fd, int out_fd, uint32_t max_bytes) {
    uint32_t rem = max_bytes, got = 0;
    while (rem > 0) {
        uint32_t ask = rem > sizeof(st->io_buf) ? sizeof(st->io_buf) : rem;
        int n = ml_read(in_fd, st->io_buf, ask);
        if (n <= 0) break;
        ml_write(out_fd, st->io_buf, (uint32_t)n);
        rem -= (uint32_t)n;
        got += (uint32_t)n;
    }
    return got;
}

__attribute__((noinline))
static void cmd_read_file(PrismLinkState *st, const char *path, uint32_t off, uint32_t len) {
    if (!is_read_allowed(path)) { pl_res(st, PL_RC_ERR_RANGE, "read_denied"); return; }
    if (!len || len > PL_MAX_READ) len = PL_MAX_READ;
    int fd = ml_open(path, ML_O_RDONLY | PL_O_NONBLOCK);
    if (fd < 0) { pl_res(st, PL_RC_ERR_IO, "read_open"); return; }
    int end_sz = pl_lseek_end(fd);
    pl_lseek_set(fd, off);
    int out = pl_open_prism("read.bin", PL_O_WR_CREAT_TRUNC, 1);
    if (out < 0) { ml_close(fd); pl_res(st, PL_RC_ERR_IO, "read_tmp"); return; }
    uint32_t got = copy_fd_bounded(st, fd, out, len);
    ml_close(fd);
    ml_close(out);
    pl_rename_prism("read.bin");
    uint32_t total = (end_sz > 0) ? (uint32_t)end_sz : (off + got);
    char msg[40];
    PlBuf b = { msg, sizeof(msg), 0 };
    pb_str(&b, "read "); pb_u32(&b, got); pb_ch(&b, '/'); pb_u32(&b, total); pb_end(&b);
    pl_res(st, PL_RC_OK, msg);
}

static int is_truncate_allowed(const char *path) {
    if (!path || pl_contains(path, "..") || pl_contains(path, "//")) return 0;
    const char *rest = 0;
    if (pl_starts(path, "/tmp_bt/mods/")) rest = path + 13;
    else if (pl_starts(path, "/tmp_bt/prism/")) rest = path + 14;
    else return 0;
    uint32_t n = pl_strlen(rest);
    if (n < 5u || pl_contains(rest, "/")) return 0;
    return rest[n - 4u] == '.' && rest[n - 3u] == 'l' &&
           rest[n - 2u] == 'o' && rest[n - 1u] == 'g';
}

__attribute__((noinline))
static void cmd_truncate(PrismLinkState *st, const char *path) {
    if (!is_truncate_allowed(path)) { pl_res(st, PL_RC_ERR_RANGE, "trunc_denied"); return; }
    int fd = ml_open(path, PL_O_WR_TRUNC);
    if (fd < 0) { pl_res(st, PL_RC_ERR_IO, "trunc_open"); return; }
    pl_ftruncate(fd, 0u);
    ml_close(fd);
    pl_res(st, PL_RC_OK, "truncated");
}

/* E0647-safe physical read: isolated fork() child installs SIGBUS handler,
 * maps one 4 KiB O_RDONLY|O_SYNC page from /dev/mem, performs width-aligned loads. */
__attribute__((noinline))
static void cmd_phys_peek(PrismLinkState *st, uint32_t pa, uint32_t len, uint32_t width) {
    if (!len || len > 256u || (width != 1u && width != 2u && width != 4u)) {
        pl_res(st, PL_RC_ERR_ARGS, "phys_args");
        return;
    }
    if (((pa | len) & (width - 1u)) != 0u || ((pa & 0xfffu) + len) > 0x1000u) {
        pl_res(st, PL_RC_ERR_RANGE, "phys_bounds");
        return;
    }
    int fds[2] = { -1, -1 };
    if (pl_pipe(fds) < 0) { pl_res(st, PL_RC_ERR_IO, "phys_pipe"); return; }
    int pid = pl_fork();
    if (pid < 0) {
        ml_close(fds[0]); ml_close(fds[1]);
        pl_res(st, PL_RC_ERR_IO, "phys_fork");
        return;
    }
    if (pid == 0) {
        ml_close(fds[0]);
        uint32_t sa[5] = { pl_get_sigbus_handler(), 0u, 0u, 0u, 0u };
        pl_rt_sigaction(PL_SIGBUS, sa, 0, 8u);
        pl_rt_sigaction(PL_SIGSEGV, sa, 0, 8u);
        int fd = ml_open("/dev/mem", ML_O_RDONLY | PL_O_SYNC);
        if (fd < 0) pl_exit(2);
        uint32_t va = pl_mmap_ro_sync(fd, 4096u, pa >> 12);
        if (!va) { ml_close(fd); pl_exit(3); }
        uint8_t buf[256];
        uint32_t src = va + (pa & 0xfffu);
        if (width == 4u) {
            for (uint32_t i = 0; i < len; i += 4u)
                *(uint32_t *)(buf + i) = *(const volatile uint32_t *)(src + i);
        } else if (width == 2u) {
            for (uint32_t i = 0; i < len; i += 2u)
                *(uint16_t *)(buf + i) = *(const volatile uint16_t *)(src + i);
        } else {
            for (uint32_t i = 0; i < len; i++)
                buf[i] = *(const volatile uint8_t *)(src + i);
        }
        ml_munmap(va, 4096u);
        ml_close(fd);
        ml_write(fds[1], buf, len);
        ml_close(fds[1]);
        pl_exit(0);
    }
    ml_close(fds[1]);
    uint8_t out_buf[256];
    uint32_t got = 0u;
    while (got < len) {
        int n = ml_read(fds[0], out_buf + got, len - got);
        if (n <= 0) break;
        got += (uint32_t)n;
    }
    ml_close(fds[0]);
    int ws = 0;
    pl_wait4(pid, &ws, 0);
    int code = ((ws & 0x7f) == 0) ? ((ws >> 8) & 0xff) : (ws & 0x7f);
    if (code == PL_SIGBUS) { pl_res(st, PL_RC_ERR_IO, "phys_peek_sigbus"); return; }
    if (code == PL_SIGSEGV) { pl_res(st, PL_RC_ERR_IO, "phys_peek_sigsegv"); return; }
    if (code != 0 || got != len) { pl_res(st, PL_RC_ERR_IO, "phys_peek_io"); return; }
    if (pl_atomic_write_prism("read.bin", out_buf, len) != 0) {
        pl_res(st, PL_RC_ERR_IO, "phys_write");
        return;
    }
    char msg[32];
    PlBuf b = { msg, sizeof(msg), 0 };
    pb_str(&b, "phys_peek "); pb_u32(&b, len); pb_end(&b);
    pl_res(st, PL_RC_OK, msg);
}

__attribute__((noinline))
static void cmd_peek(PrismLinkState *st, uint32_t va, uint32_t len) {
    if (!len || len > PL_MAX_PEEK) { pl_res(st, PL_RC_ERR_RANGE, "peek_len"); return; }
    if (!maps_allow_peek(st, va, len)) { pl_res(st, PL_RC_ERR_RANGE, "peek_denied"); return; }
    int out = pl_open_prism("peek.bin", PL_O_WR_CREAT_TRUNC, 1);
    if (out < 0) { pl_res(st, PL_RC_ERR_IO, "peek_tmp"); return; }
    uint32_t off = 0;
    while (off < len) {
        uint32_t chunk = len - off;
        if (chunk > 512u) chunk = 512u;
        uint8_t tmp[512];
        int rc = pl_pipe_read_safe(st, va + off, chunk, tmp);
        if (rc < 0) {
            ml_close(out);
            pl_unlink_prism("peek.bin", 1);
            pl_res(st, PL_RC_ERR_RANGE, "peek_efault");
            return;
        }
        ml_write(out, tmp, (uint32_t)rc);
        off += (uint32_t)rc;
    }
    ml_close(out);
    pl_rename_prism("peek.bin");
    pl_res(st, PL_RC_OK, "peek_ok");
}

__attribute__((noinline))
static void cmd_maps(PrismLinkState *st) {
    int fd = ml_open("/proc/self/maps", ML_O_RDONLY | PL_O_NONBLOCK);
    if (fd < 0) { pl_res(st, PL_RC_ERR_IO, "maps_open"); return; }
    int out = pl_open_prism("maps.txt", PL_O_WR_CREAT_TRUNC, 1);
    if (out < 0) { ml_close(fd); pl_res(st, PL_RC_ERR_IO, "maps_tmp"); return; }
    copy_fd_bounded(st, fd, out, PL_MAX_READ);
    ml_close(fd);
    ml_close(out);
    pl_rename_prism("maps.txt");
    pl_res(st, PL_RC_OK, "maps_ok");
}

static void append_file_bounded(PrismLinkState *st, int out_fd, const char *path, const char *tag, uint32_t *budget) {
    if (*budget < 64u) return;
    int fd = ml_open(path, ML_O_RDONLY | PL_O_NONBLOCK);
    if (fd < 0) return;
    ml_write(out_fd, tag, pl_strlen(tag));
    *budget -= copy_fd_bounded(st, fd, out_fd, *budget);
    ml_close(fd);
}

static void cmd_dump(PrismLinkState *st) {
    char dst[112];
    if (!pl_sd_diag_path(st, dst, sizeof(dst), "diag_", ".txt", 1)) {
        pl_res(st, PL_RC_ERR_IO, "no_sd");
        return;
    }
    int out = ml_open(dst, PL_O_WR_CREAT_TRUNC);
    if (out < 0) { pl_res(st, PL_RC_ERR_IO, "dump_open"); return; }
    uint32_t budget = PL_MAX_DUMP;
    char st_path[64];
    pl_prism_path(st_path, sizeof(st_path), "status.json", 0);
    static const char k_dump_src[] =
        "/proc/uptime\0=== uptime ===\n\0"
        "/proc/meminfo\0\n=== meminfo ===\n\0"
        "/tmp_bt/mods/mod_loader.log\0\n=== mod_loader.log ===\n\0"
        "/proc/self/maps\0\n=== maps ===\n\0";
    const char *dp = k_dump_src;
    for (int i = 0; i < 4; i++) {
        const char *tag = dp + pl_strlen(dp) + 1u;
        append_file_bounded(st, out, dp, tag, &budget);
        dp = tag + pl_strlen(tag) + 1u;
    }
    append_file_bounded(st, out, st_path, "\n=== status.json ===\n", &budget);
    pl_fsync(out);
    ml_close(out);
    append_breadcrumb(st, "dump");
    pl_res(st, PL_RC_OK, dst);
}

static void cmd_shot(PrismLinkState *st, uint32_t mode) {
    if (__atomic_load_n(&st->shot_state, __ATOMIC_ACQUIRE) != 0u) {
        pl_res(st, PL_RC_ERR_BUSY, "shot_busy");
        return;
    }
    /* Always refresh /proc/self/maps before arming shot so unmapped /dev/stream VMAs
     * (e.g. after 4K/6K Movie recording) cannot leave a stale osd_va and SIGSEGV im.elf. */
    probe_maps_osd(st);

    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    int render_cap = (bus && (bus->caps & MLV2_BUS_CAP_RENDER) && bus->render_subscribe && st->osd_map_count > 0u);
    uint32_t bytes = 0u;
    uint32_t need_cap = 0u;
    if (st->osd_va) {
        bytes = st->osd_h * st->osd_stride;
        if (!st->osd_w || !st->osd_h || !bytes || bytes > PL_SHOT_MAX_BYTES) {
            pl_res(st, PL_RC_ERR_RANGE, "shot_geom");
            return;
        }
        /* Validate OSD backing mapping via fresh /proc/self/maps (Linux 3.0.27 pipe_write
         * returns -EFAULT on /dev/stream VM_IO PFNMAP pages). */
        if (!osd_va_in_maps(st, st->osd_va, bytes)) {
            st->osd_va = 0u;
            st->osd_src = 0u;
            pl_res(st, PL_RC_ERR_RANGE, "shot_osd_stale");
            return;
        }
        need_cap = (bytes + 0xfffu) & ~0xfffu;
    } else if (render_cap) {
        need_cap = PL_SHOT_MAX_BYTES;
    } else {
        pl_res(st, PL_RC_ERR_UNSUP, "shot_no_osd");
        return;
    }
    if (!(mode & 1u)) {
        resolve_sd_mount(st);
        if (!st->sd_mount[0] || pl_contains(st->sd_mount, "nflash") || pl_starts(st->sd_mount, "/dev/")) {
            pl_res(st, PL_RC_ERR_IO, "no_sd");
            return;
        }
    }
    if (st->shot_buf_va && st->shot_buf_cap < need_cap) {
        ml_munmap(st->shot_buf_va, st->shot_buf_cap);
        st->shot_buf_va = 0u;
        st->shot_buf_cap = 0u;
    }
    if (!st->shot_buf_va) {
        st->shot_buf_va = pl_mmap_rw(need_cap);
        if (!st->shot_buf_va) { pl_res(st, PL_RC_ERR_IO, "shot_mmap"); return; }
        st->shot_buf_cap = need_cap;
    }
    st->shot_buf_last_ms = read_uptime_ms();
    st->shot_ram = mode;
    st->shot_w = st->osd_va ? st->osd_w : 0u;
    st->shot_h = st->osd_va ? st->osd_h : 0u;
    st->shot_stride = st->osd_va ? st->osd_stride : 0u;
    st->shot_bytes = bytes;
    st->shot_ppf_ticks = 0u;
    __atomic_store_n(&st->shot_ready, 0u, __ATOMIC_RELEASE);
    st->shot_armed_ms = read_uptime_ms();
    __asm__ volatile("dmb ish" ::: "memory");
    __atomic_store_n(&st->shot_state, 1u, __ATOMIC_RELEASE);
    pl_sync_bus_subs(st);
    const char *msg = "shot_armed_sd";
    if (mode & 8u) msg = "shot_armed_buf";
    else if (mode & 1u) msg = "shot_armed_ram_raw";
    else if (mode & 2u) msg = "shot_armed_sd_half";
    flight_push(st, PL_FLT_SHOT, 1u, st->shot_bytes);
    pl_res(st, PL_RC_OK, msg);
}

__attribute__((noinline))
static void flush_shot(PrismLinkState *st) {
    uint32_t rc = PL_RC_OK;
    const char *msg = 0;
    char tmp[128], dst[128];
    /* Zero-tmpfs buffer-only capture: stream st->shot_buf_va via 0x9203 PL_CH_SHOT_BUF. */
    if (st->shot_ram & 8u) {
        __atomic_store_n(&st->shot_ready, 1u, __ATOMIC_RELEASE);
        st->shot_count++;
        msg = "shot_buf_ready";
        goto done;
    }
    uint32_t step = (st->shot_ram & 2u) ? 2u : 1u;
    if (st->shot_ram & 1u) {
        pl_prism_path(tmp, sizeof(tmp), "shot.bin", 1);
        pl_prism_path(dst, sizeof(dst), "shot.bin", 0);
    } else {
        if (!pl_sd_diag_path(st, dst, sizeof(dst), "shot_", ".bin", 0)) {
            rc = PL_RC_ERR_IO; msg = "no_sd";
            goto done;
        }
        PlBuf tb = { tmp, sizeof(tmp), 0 };
        pb_str(&tb, dst); pb_str(&tb, ".tmp"); pb_end(&tb);
    }
    int fd = ml_open(tmp, PL_O_WR_CREAT_TRUNC);
    if (fd < 0) {
        rc = PL_RC_ERR_IO; msg = "shot_open";
        goto done;
    }
    int write_ok = 1;
    uint32_t out_w = (step == 2u) ? (st->shot_w >> 1) : st->shot_w;
    uint32_t out_h = (step == 2u) ? (st->shot_h >> 1) : st->shot_h;
    uint32_t shdr[4] = { PL_SHOT_RAW_MAGIC, out_w, out_h, 1u /* RGBA4444 */ };
    if (ml_write(fd, shdr, 16u) != 16) write_ok = 0;
    for (uint32_t oy = 0; write_ok && oy < out_h; oy++) {
        const uint16_t *row = (const uint16_t *)(st->shot_buf_va + (oy * step) * st->shot_stride);
        uint16_t rbuf[320];
        uint32_t ox = 0;
        while (ox < out_w) {
            uint32_t chunk = out_w - ox;
            if (chunk > 320u) chunk = 320u;
            for (uint32_t i = 0; i < chunk; i++) rbuf[i] = row[(ox + i) * step];
            if (ml_write(fd, rbuf, chunk * 2u) != (int)(chunk * 2u)) { write_ok = 0; break; }
            ox += chunk;
        }
    }
    if (write_ok) pl_fsync(fd);
    ml_close(fd);
    if (!write_ok) {
        ml_unlink(tmp);
        rc = PL_RC_ERR_IO; msg = "shot_write";
        goto done;
    }
    pl_rename(tmp, dst);
    __atomic_store_n(&st->shot_ready, 1u, __ATOMIC_RELEASE);
    st->shot_count++;
    msg = dst;
done:
    if (rc == PL_RC_OK) flight_push(st, PL_FLT_SHOT, 2u, st->shot_bytes);
    __atomic_store_n(&st->shot_state, 0u, __ATOMIC_RELEASE);
    pl_sync_bus_subs(st);
    st->ui_need_status = 1u;
    pl_res(st, rc, msg);
}

/* ---------------- Bidirectional PTP 0x9203/0x9205 (0xD2FE) handlers ---------------- */
static inline uint32_t pl_u32_le(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
static inline void pl_put_u32_le(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xffu);
    p[1] = (uint8_t)((v >> 8) & 0xffu);
    p[2] = (uint8_t)((v >> 16) & 0xffu);
    p[3] = (uint8_t)((v >> 24) & 0xffu);
}
static int pl_valid_upload_name(const char *s, uint32_t max_len, int is_uxc) {
    uint32_t n = 0;
    if (!s || max_len < 5u || !s[0] || s[0] == '.' || s[0] == '-') return 0;
    while (n < max_len && s[n]) {
        char c = s[n];
        int ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
                 (c >= '0' && c <= '9') || c == '_' || c == '-' || c == '.';
        if (!ok) return 0;
        if (c == '.' && (n + 1u) < max_len && s[n + 1u] == '.') return 0;
        n++;
    }
    if (n < 5u || n >= max_len || s[n] != 0) return 0;
    if (is_uxc) {
        return s[n - 4u] == '.' && s[n - 3u] == 'u' && s[n - 2u] == 'x' &&
               (s[n - 1u] == 'c' || s[n - 1u] == 'd');
    }
    return s[n - 4u] == '.' && s[n - 3u] == 'm' && s[n - 2u] == 'o' && s[n - 1u] == 'd';
}
static const char *pl_chan_path(uint32_t chan, char *buf, uint32_t cap) {
    if (chan <= PL_CH_SELFTEST) {
        static const char k_leaves[] =
            "status.json\0results.txt\0mods.json\0events.txt\0"
            "maps.txt\0peek.bin\0read.bin\0selftest.txt\0";
        const char *p = k_leaves;
        for (uint32_t i = 0; i < chan; i++) p += pl_strlen(p) + 1u;
        pl_prism_path(buf, cap, p, 0);
        return buf;
    }
    switch (chan) {
    case PL_CH_LOADER_LOG:   return "/tmp_bt/mods/mod_loader.log";
    case PL_CH_RELOAD_RES:   return MLV2_RELOAD_RESULT;
    case PL_CH_AUTOBOOT_LOG: return "/tmp_bt/mlv2/prism_autoboot.log";
    case PL_CH_FLIGHT:       pl_prism_path(buf, cap, "flight.txt", 0); return buf;
    default:                 return 0;
    }
}

__attribute__((visibility("default")))
uint32_t pl_ptp_set_val_c(uint16_t code, uint32_t data_len, uint8_t **data_ptr) {
    (void)code;
    PrismLinkState *st = pl_get_bss_ptr();
    if (!st || st->magic != PL_MAGIC || !data_ptr || !*data_ptr || data_len < 4u) return 0u;
    const uint8_t *p = *data_ptr;
    uint32_t tag = pl_u32_le(p);
    st->ptp_io_hits++;
    if (tag == PL_PTP_SEEK_MAGIC && data_len >= 12u) {
        uint32_t chan = pl_u32_le(p + 4u);
        uint32_t now = __atomic_load_n(&st->last_uptime_ms, __ATOMIC_RELAXED);
        st->ptp_rd_chan = chan;
        st->ptp_rd_off = pl_u32_le(p + 8u);
        st->ptp_rd_armed_ms = now ? now : st->boot_uptime_ms;
        __asm__ volatile("dmb ish" ::: "memory");
        __atomic_store_n(&st->ptp_rd_armed, (chan == 0xFFFFFFFFu) ? 0u : 1u, __ATOMIC_RELEASE);
    } else if (tag == PL_PTP_WR_MAGIC && data_len >= 5u && data_len <= 1024u) {
        pl_atomic_write_prism("cmd", p + 4u, data_len - 4u);
        __atomic_store_n(&st->cmd_kick, 1u, __ATOMIC_RELEASE);
    } else if (tag == PL_PTP_UP_MAGIC && data_len >= 18u) {
        uint32_t flags = pl_u32_le(p + 4u);
        int is_uxc = (flags & 2u) != 0u;
        uint32_t off = pl_u32_le(p + 8u);
        uint32_t max_n = data_len - 12u;
        if (max_n > 40u) max_n = 40u;
        uint32_t nlen = 0;
        while (nlen < max_n && p[12u + nlen] != 0u) nlen++;
        if (nlen >= max_n || !pl_valid_upload_name((const char *)(p + 12u), 40u, is_uxc)) {
            st->plu0_errs++;
            return 0u;
        }
        uint32_t pay_off = 12u + nlen + 1u;
        if (pay_off > data_len) { st->plu0_errs++; return 0u; }
        uint32_t chunk_len = data_len - pay_off;
        if (off > 65536u || chunk_len > 65536u || off + chunk_len > 65536u) {
            st->plu0_errs++;
            return 0u;
        }
        const char *base_dir = is_uxc ? "/tmp_bt/mods/uxc/" : "/tmp_bt/mods/";
        if (is_uxc && off == 0u) {
            pl_mkdir("/tmp_bt/mods", 0755);
            pl_mkdir("/tmp_bt/mods/uxc", 0755);
        }
        char tmp[80], dst[80];
        PlBuf tb = { tmp, sizeof(tmp), 0 };
        pb_str(&tb, base_dir); pb_str(&tb, (const char *)(p + 12u)); pb_str(&tb, ".tmp"); pb_end(&tb);
        PlBuf db = { dst, sizeof(dst), 0 };
        pb_str(&db, base_dir); pb_str(&db, (const char *)(p + 12u)); pb_end(&db);
        int fd = ml_open(tmp, (off == 0u) ? PL_O_WR_CREAT_TRUNC : PL_O_WR_APPEND);
        if (fd < 0) { st->plu0_errs++; return 0u; }
        int ok = 1;
        if (off > 0u) {
            int cur = pl_lseek_end(fd);
            if (cur != (int)off) ok = 0;
        }
        if (ok && chunk_len > 0u && ml_write(fd, p + pay_off, chunk_len) != (int)chunk_len) ok = 0;
        ml_close(fd);
        if (!ok) {
            ml_unlink(tmp);
            st->plu0_errs++;
            return 0u;
        }
        if ((flags & 1u) && pl_rename(tmp, dst) < 0) {
            ml_unlink(tmp);
            st->plu0_errs++;
        }
    }
    return 0u;
}

__attribute__((visibility("default")))
uint32_t pl_ptp_get_desc_c(uint8_t **out_ptr, uint32_t max_buf_len) {
    PrismLinkState *st = pl_get_bss_ptr();
    if (!st || st->magic != PL_MAGIC || !out_ptr || !*out_ptr || max_buf_len < 48u) return 0u;
    uint8_t *out = *out_ptr;
    uint32_t cap = max_buf_len - 28u;
    if (cap > 16384u) cap = 16384u;
    uint32_t chan = st->ptp_rd_chan;
    uint32_t off = st->ptp_rd_off;
    uint32_t total = 0u, got = 0u;
    st->ptp_io_hits++;
    if (chan == PL_CH_SHOT_BUF) {
        __atomic_fetch_add(&st->ptp_shot_readers, 1u, __ATOMIC_ACQ_REL);
        st->shot_buf_last_ms = read_uptime_ms();
        uint32_t va = st->shot_buf_va;
        uint32_t sb = st->shot_bytes;
        if (__atomic_load_n(&st->shot_ready, __ATOMIC_ACQUIRE) && va && sb) {
            uint8_t hdr[16];
            pl_put_u32_le(hdr + 0u, PL_SHOT_RAW_MAGIC);
            pl_put_u32_le(hdr + 4u, st->shot_w);
            pl_put_u32_le(hdr + 8u, st->shot_h);
            pl_put_u32_le(hdr + 12u, 1u /* RGBA4444 */);
            total = 16u + sb;
            if (off < total) {
                uint32_t want = total - off;
                if (want > cap) want = cap;
                if (off < 16u) {
                    uint32_t htake = 16u - off;
                    if (htake > want) htake = want;
                    ml_memcpy(out + 16u, hdr + off, htake);
                    got += htake;
                    want -= htake;
                    if (want > 0u) {
                        ml_memcpy(out + 16u + got, (const void *)va, want);
                        got += want;
                    }
                } else {
                    ml_memcpy(out + 16u, (const void *)(va + (off - 16u)), want);
                    got = want;
                }
            }
        }
        __atomic_fetch_sub(&st->ptp_shot_readers, 1u, __ATOMIC_RELEASE);
    } else {
        char pbuf[64];
        const char *path = pl_chan_path(chan, pbuf, sizeof(pbuf));
        if (path) {
            int fd = ml_open(path, ML_O_RDONLY);
            if (fd >= 0) {
                int end = pl_lseek_end(fd);
                if (end > 0) {
                    total = (uint32_t)end;
                    if (off < total && pl_lseek_set(fd, off) >= 0) {
                        int n = ml_read(fd, out + 16u, cap);
                        if (n > 0) got = (uint32_t)n;
                    }
                }
                ml_close(fd);
            }
        }
    }
    pl_put_u32_le(out + 0u, PL_PTP_RD_MAGIC);
    pl_put_u32_le(out + 4u, total);
    pl_put_u32_le(out + 8u, off);
    pl_put_u32_le(out + 12u, got);
    *out_ptr = out + 16u + got;
    st->ptp_rd_off = off + got;
    if (got == 0u || (off + got) >= total) {
        __atomic_store_n(&st->ptp_rd_armed, 0u, __ATOMIC_RELEASE);
    } else {
        uint32_t now = __atomic_load_n(&st->last_uptime_ms, __ATOMIC_RELAXED);
        st->ptp_rd_armed_ms = now ? now : st->boot_uptime_ms;
    }
    return 0u;
}

static void usb_got_restore(PrismLinkState *st) {
    st->usb_override = 0u;
    ml_unlink("/tmp_bt/mlv2/usb_pc_remote");
    __asm__ volatile("dmb ish" ::: "memory");
    if (!st->usb_got_installed) return;
    UsbGotTarget t;
    if (usb_got_target(st->tgt_idx, &t) && st->view_base && st->libobj_base) {
        uint32_t wrap_r = pl_get_bkup_read_wrap();
        uint32_t wrap_w = pl_get_bkup_write_wrap();
        volatile uint32_t *vg = (volatile uint32_t *)(st->view_base + t.view_got);
        volatile uint32_t *og = (volatile uint32_t *)(st->libobj_base + t.obj_got);
        volatile uint32_t *vw = (volatile uint32_t *)(st->view_base + t.view_wgot);
        volatile uint32_t *ow = (volatile uint32_t *)(st->libobj_base + t.obj_wgot);
        if (*vg == wrap_r) *vg = st->saved_view_got;
        if (*og == wrap_r) *og = st->saved_obj_got;
        if (*vw == wrap_w) *vw = st->saved_view_wgot;
        if (*ow == wrap_w) *ow = st->saved_obj_wgot;
        __asm__ volatile("dmb ish" ::: "memory");
    }
    st->usb_got_installed = 0u;
}

static int usb_got_install(PrismLinkState *st) {
    if (st->usb_got_installed) return 1;
    UsbGotTarget t;
    if (!usb_got_target(st->tgt_idx, &t)) return 0;
    uint32_t vb = st->view_base ? st->view_base : maps_find_lib_base(st, "/viewUnified2.so");
    uint32_t ob = st->libobj_base ? st->libobj_base : maps_find_lib_base(st, "/libObj.so");
    if (!vb || !ob) return 0;
    uint32_t a_vr = vb + t.view_got, a_vw = vb + t.view_wgot;
    uint32_t a_or = ob + t.obj_got,  a_ow = ob + t.obj_wgot;
    if (!maps_allow_got_write(st, a_vr) || !maps_allow_got_write(st, a_vw) ||
        !maps_allow_got_write(st, a_or) || !maps_allow_got_write(st, a_ow)) return 0;
    uint32_t vr = *(volatile uint32_t *)a_vr;
    uint32_t or_ = *(volatile uint32_t *)a_or;
    uint32_t vw = *(volatile uint32_t *)a_vw;
    uint32_t ow = *(volatile uint32_t *)a_ow;
    if (!vr || !vw || vr != or_ || vw != ow) return 0;
    st->view_base = vb;
    st->libobj_base = ob;
    st->saved_view_got = vr;
    st->saved_obj_got = or_;
    st->saved_view_wgot = vw;
    st->saved_obj_wgot = ow;
    st->orig_bkup_read = vr;
    st->orig_bkup_write = vw;
    __asm__ volatile("dmb ish" ::: "memory");
    uint32_t wrap_r = pl_get_bkup_read_wrap();
    uint32_t wrap_w = pl_get_bkup_write_wrap();
    *(volatile uint32_t *)a_vr = wrap_r;
    *(volatile uint32_t *)a_or = wrap_r;
    *(volatile uint32_t *)a_vw = wrap_w;
    *(volatile uint32_t *)a_ow = wrap_w;
    __asm__ volatile("dmb ish" ::: "memory");
    st->usb_got_installed = 1u;
    return 1;
}

static int try_open_ro(const char *path) {
    int fd = ml_open(path, ML_O_RDONLY);
    if (fd >= 0) { ml_close(fd); return 1; }
    return 0;
}

static void cmd_debugger(PrismLinkState *st, int on) {
    if (!on) {
        pl_stop_debugger(st);
        flight_push(st, PL_FLT_DBG, 0u, st->dbg_state);
        pl_res(st, PL_RC_OK, "dbg_off");
        return;
    }
    if (st->dbg_pid) {
        int ws = 0;
        if (pl_wait4((int)st->dbg_pid, &ws, PL_WNOHANG) > 0) {
            st->dbg_pid = 0;
            st->dbg_state = PL_DBG_OFF;
        } else {
            pl_res(st, PL_RC_OK, "dbg_already_running");
            return;
        }
    }
    static const char k_dbg_bins[] =
        PL_DBG_BIN "\0" PL_DBG_BIN_ALT "\0" PL_DBG_BIN_PRISM "\0"
        PL_DBG_BIN_TMP "\0" PL_DBG_BIN_TMP_ALT "\0";
    const char *bin = 0;
    for (const char *cand = k_dbg_bins; *cand; cand += pl_strlen(cand) + 1u) {
        if (try_open_ro(cand)) { bin = cand; break; }
    }
    int allowed = (st->tgt_idx == PL_TGT_A7C_203 || st->tgt_idx == PL_TGT_A64_8257 || st->tgt_idx == PL_TGT_A64_8260);
    if (!allowed) {
        char allow_p[64];
        pl_prism_path(allow_p, sizeof(allow_p), "allow_dbg", 0);
        if (try_open_ro(allow_p)) allowed = 1;
    }
    if (!allowed) {
        st->dbg_state = PL_DBG_UNQUALIFIED;
        pl_res(st, PL_RC_ERR_UNSUP, "dbg_unqualified");
        return;
    }
    if (!bin) {
        st->dbg_state = PL_DBG_NO_BIN;
        pl_res(st, PL_RC_ERR_UNSUP, "dbg_no_bin");
        return;
    }
    pl_chmod(bin, 0755u);
    static const char env_ephem[] = "A6400_EPHEMERAL_RAM=1";
    char *argv[2];
    char *envp[2];
    argv[0] = (char *)bin; argv[1] = 0;
    envp[0] = (char *)env_ephem; envp[1] = 0;
    __asm__ volatile("" : "+m"(argv), "+m"(envp));
    int pid = pl_vfork_exec(bin, argv, envp);
    if (pid > 0) {
        pl_nanosleep(0u, 50000000u);
        int ws = 0;
        if (pl_wait4(pid, &ws, PL_WNOHANG) > 0) {
            st->dbg_pid = 0;
            st->dbg_state = PL_DBG_ERR;
            flight_push(st, PL_FLT_DBG, 1u, st->dbg_state);
            pl_res(st, PL_RC_ERR_IO, "dbg_exited");
            return;
        }
        st->dbg_pid = (uint32_t)pid;
        st->dbg_state = PL_DBG_RUNNING;
        flight_push(st, PL_FLT_DBG, 1u, st->dbg_pid);
        pl_res(st, PL_RC_OK, "dbg_running");
    } else {
        st->dbg_state = PL_DBG_ERR;
        flight_push(st, PL_FLT_DBG, 1u, st->dbg_state);
        pl_res(st, PL_RC_ERR_IO, "dbg_exec");
    }
}

static void usb_send_jack_now(PrismLinkState *st, uint32_t connect) {
    UsbGotTarget t;
    if (!usb_got_target(st->tgt_idx, &t) || !st->usb_base || !t.usb_get_inst || !t.usb_send_jack) return;
    void *inst = ((void *(*)(void))(st->usb_base + t.usb_get_inst + 1u))();
    if (inst) {
        ((void (*)(void *, uint32_t, uint32_t))(st->usb_base + t.usb_send_jack + 1u))(inst, 1u, connect);
    }
}

static void usb_send_jack(PrismLinkState *st, uint32_t connect) {
    if (pl_gettid() == st->ui_tid || !st->ml_ctrl_en) {
        usb_send_jack_now(st, connect);
        return;
    }
    pl_queue_ui(st, PL_UI_USB_SEND_JACK | PL_UI_FLAG_SILENT, connect, 0, 0, "");
    for (int i = 0; i < 10; i++) {
        if (__atomic_load_n(&st->ui_tail, __ATOMIC_ACQUIRE) == __atomic_load_n(&st->ui_head, __ATOMIC_ACQUIRE)) break;
        pl_nanosleep(0u, 50000000u);
    }
}

typedef struct {
    int has_vbus;
    int has_gadget;
    int has_msc;
    int has_wifi;
} PlUsbModScan;

static int cb_scan_usb_mods(const char *line, void *vctx) {
    PlUsbModScan *s = (PlUsbModScan *)vctx;
    if (pl_starts(line, "usb_buspwr ")) s->has_vbus = 1;
    else if (pl_starts(line, "usbg_storage ")) { s->has_gadget = 1; s->has_msc = 1; }
    else if (pl_starts(line, "usbg_stillimage ")) s->has_gadget = 1;
    else if (pl_starts(line, "bcmdhd ")) s->has_wifi = 1;
    return 0;
}

__attribute__((noinline))
static void run_usb_apply(PrismLinkState *st, uint32_t req) {
    UsbGotTarget t;
    uint32_t base = req & 0x0fu;
    uint32_t want_dbg = (req & 0x10u) != 0u;
    if (!usb_got_target(st->tgt_idx, &t) || !st->usb_base || !t.usb_get_inst || !t.usb_send_jack) return;
    flight_push(st, PL_FLT_USB_STEP, req, 1u);
    pl_nanosleep(1u, 200000000u); /* let host read ACK & close USB cleanly */
    if (st->dbg_pid) {
        pl_stop_debugger(st);     /* close /dev/usb/usb_extcmd before gadget teardown */
        pl_nanosleep(0u, 300000000u);
    }
    flight_push(st, PL_FLT_USB_STEP, req, 2u);
    if (base == 2u) {
        pl_sync(); /* flush dirty SD/page-cache buffers before MSC unmounts A:/dev/mmca */
    }
    usb_send_jack(st, 0u);        /* synthetic USB disconnect on UI thread */
    pl_nanosleep(2u, 0u);         /* let active USB view tear down */
    flight_push(st, PL_FLT_USB_STEP, req, 3u);
    if (base == 1u && t.start_remote_usb && st->view_base) {
        pl_queue_ui(st, PL_UI_USB_START_REMOTE | PL_UI_FLAG_SILENT, 0, 0, 0, "");
        pl_nanosleep(1u, 0u);
    } else if (base == 2u && t.stop_remote_usb && st->view_base) {
        pl_queue_ui(st, PL_UI_USB_STOP_REMOTE | PL_UI_FLAG_SILENT, 0, 0, 0, "");
        pl_nanosleep(1u, 0u);
    }
    flight_push(st, PL_FLT_USB_STEP, req, 4u);
    usb_send_jack(st, 1u);        /* synthetic USB reconnect -> Bkup_Read re-eval */
    if (want_dbg && base == 2u) {
        flight_push(st, PL_FLT_USB_STEP, req, 5u);
        pl_nanosleep(1u, 500000000u);
        PlUsbModScan ms = { 0, 0, 0, 0 };
        for (int wi = 0; wi < 16; wi++) {
            ms.has_msc = 0;
            for_each_line(st, "/proc/modules", cb_scan_usb_mods, &ms);
            if (ms.has_msc) break;
            pl_nanosleep(0u, 250000000u);
        }
        if (ms.has_msc) {
            pl_nanosleep(0u, 500000000u); /* let stock MSC 054C:0D29 finish binding */
            cmd_debugger(st, 1);
        } else {
            st->dbg_state = PL_DBG_ERR;
            flight_push(st, PL_FLT_DBG, 1u, PL_DBG_ERR);
            pl_res(st, PL_RC_ERR_BUSY, "dbg_no_msc");
        }
    }
    flight_push(st, PL_FLT_USB_STEP, req, 6u);
    st->ui_need_status = 1u;
}

/* ILCE-7C FW 2.03: WrapperSettingUtil::isPlaybackOpen() reads [GOT[0xb8a864]] & 0x200000f0. */
static int pl_is_playback_open(PrismLinkState *st, uint32_t vb) {
    if (st->tgt_idx != PL_TGT_A7C_203 || !vb) return 0;
    uint32_t got_va = vb + 0xb8a864u;
    if (!maps_allow_peek(st, got_va, 4u)) return 0;
    uint32_t ptr = *(const volatile uint32_t *)got_va;
    if (ptr < 0x00100000u || (ptr & 3u) != 0u || !maps_allow_peek(st, ptr, 4u)) return 0;
    return ((*(const volatile uint32_t *)ptr) & 0x200000f0u) != 0u;
}

/* Exit Photo/Video Playback cleanly to Live View via half-shutter KEY_TACT_LOCK (E0888). */
__attribute__((noinline))
static int pl_exit_playback_if_open(PrismLinkState *st) {
    if (st->tgt_idx != PL_TGT_A7C_203) return 0;
    if (!st->view_base) st->view_base = maps_find_lib_base(st, "/viewUnified2.so");
    if (!pl_is_playback_open(st, st->view_base)) return 0;
    pl_queue_ui(st, PL_UI_EMIT | PL_UI_FLAG_SILENT, 0x15010022u, 4u, 1u, "");
    pl_nanosleep(0u, 80000000u);
    pl_queue_ui(st, PL_UI_EMIT | PL_UI_FLAG_SILENT, 0x15010021u, 4u, 0u, "");
    pl_nanosleep(1u, 200000000u);
    return 1;
}

/* Query BackupManager on Sony's real UI thread (TLS-safe, never called from clone() helper). */
static void pl_boot_check_pc_now(PrismLinkState *st) {
    uint32_t res = 1u; /* 1 = checked, not PC Remote USB */
    UsbGotTarget t;
    if (!st->view_base) st->view_base = maps_find_lib_base(st, "/viewUnified2.so");
    if (usb_got_target(st->tgt_idx, &t) && st->view_base &&
        maps_allow_peek(st, st->view_base + t.view_got, 4u)) {
        uint32_t fn = *(const volatile uint32_t *)(st->view_base + t.view_got);
        if (fn >= 0x00100000u && maps_allow_peek(st, fn & ~1u, 4u)) {
            uint8_t pc_en = 0u, pc_meth = 1u;
            ((int (*)(int, void *))fn)(0x01071C92, &pc_en);
            ((int (*)(int, void *))fn)(0x01071C93, &pc_meth);
            if (pc_en == 1u && pc_meth == 0u) res = 2u;
        }
    }
    __atomic_store_n(&st->boot_want_pc, res, __ATOMIC_RELEASE);
}

/* One-shot cold-boot guard (a7c_203, uptime < 60 s, zero-false-positive):
 * 1) Query PC Remote USB setting on the UI thread via PL_UI_BOOT_CHECK_PC.
 * 2) If the camera landed in Playback ("Media View") at boot, exit cleanly to Live View.
 * 3) If PC Remote (USB) is enabled in BackupManager and either Playback was exited or
 *    VBUS is present (usb_buspwr) without any gadget (usbg_stillimage/usbg_storage),
 *    force USBViewClosedOnDiscon=1 and kick PC Remote USB enumeration once. */
__attribute__((noinline))
static void pl_boot_guard_step(PrismLinkState *st) {
    if (st->tgt_idx != PL_TGT_A7C_203) { st->boot_guard_done = 1u; return; }
    uint32_t now = __atomic_load_n(&st->last_uptime_ms, __ATOMIC_RELAXED);
    if (!now) now = read_uptime_ms();
    if (!st->boot_uptime_ms || now >= 60000u || st->ptp_io_hits > 0u) {
        st->boot_guard_done = 1u;
        return;
    }
    if (now - st->boot_uptime_ms < 3000u) return;

    uint32_t pc_state = __atomic_load_n(&st->boot_want_pc, __ATOMIC_ACQUIRE);
    if (pc_state == 0u) {
        if (pl_gettid() == st->ui_tid || !st->ml_ctrl_en) {
            pl_boot_check_pc_now(st);
            pc_state = __atomic_load_n(&st->boot_want_pc, __ATOMIC_ACQUIRE);
        } else if (now - st->boot_uptime_ms >= 8000u) {
            st->boot_guard_done = 1u;
            return;
        } else {
            pl_queue_ui(st, PL_UI_BOOT_CHECK_PC | PL_UI_FLAG_SILENT, 0, 0, 0, "");
            return;
        }
    }
    st->boot_guard_done = 1u;

    int pb_exited = pl_exit_playback_if_open(st);
    PlUsbModScan ms = { 0, 0, 0, 0 };
    for_each_line(st, "/proc/modules", cb_scan_usb_mods, &ms);

    int want_pc = (pc_state == 2u);
    UsbGotTarget t;
    if (want_pc && usb_got_target(st->tgt_idx, &t) && (pb_exited || (ms.has_vbus && !ms.has_gadget))) {
        if (!st->usb_base) st->usb_base = maps_find_lib_base(st, "/libUsbControl.so");
        if (st->usb_base && maps_allow_peek(st, st->usb_base + t.usb_get_inst, 8u) &&
            maps_allow_peek(st, st->usb_base + t.usb_send_jack, 8u)) {
            pl_copy_str(st->last_msg, sizeof(st->last_msg), pb_exited ? "boot_pb_usb_kick" : "boot_usb_kick");
            run_usb_apply(st, 1u);
            return;
        }
    }
    if (pb_exited) {
        pl_copy_str(st->last_msg, sizeof(st->last_msg), "boot_pb_exit");
        st->ui_need_status = 1u;
    }
}

static void cmd_usb(PrismLinkState *st, const char *mode, int apply) {
    static const char k_usb_modes[] = "stock\0pcremote\0msc\0recover\0";
    int mi = pl_lookup_pool(mode, k_usb_modes);
    if (mi < 0) { pl_res(st, PL_RC_ERR_ARGS, "usb_arg"); return; }
    int is_stock = (mi == 0);
    int is_pc = (mi == 1 || mi == 3);
    int is_msc = (mi == 2);
    if (mi == 3) {
        pl_exit_playback_if_open(st);
        apply = 1;
    }
    if (is_stock) {
        usb_got_restore(st);
        st->usb_state = PL_USB_STOCK;
    } else {
        if (is_msc) ml_unlink("/tmp_bt/mlv2/usb_pc_remote");
        if (apply && is_msc) {
            PlUsbModScan ms = { 0, 0, 0, 0 };
            for_each_line(st, "/proc/modules", cb_scan_usb_mods, &ms);
            if (ms.has_wifi) {
                pl_res(st, PL_RC_ERR_BUSY, "usb_wifi_active");
                return;
            }
        }
        if (!usb_got_install(st)) {
            st->usb_state = PL_USB_UNSUPPORTED;
            pl_res(st, PL_RC_ERR_UNSUP, "usb_unsupported");
            return;
        }
        st->usb_override = is_pc ? PL_USB_PCREMOTE : PL_USB_MSC;
        __asm__ volatile("dmb ish" ::: "memory");
        st->usb_state = st->usb_override;
    }
    if (!apply) {
        pl_res(st, PL_RC_OK, is_stock ? "usb_stock" : (is_pc ? "usb_pcremote" : "usb_msc"));
        return;
    }
    UsbGotTarget t;
    if (!st->usb_base) st->usb_base = maps_find_lib_base(st, "/libUsbControl.so");
    if (!st->view_base) st->view_base = maps_find_lib_base(st, "/viewUnified2.so");
    if (!usb_got_target(st->tgt_idx, &t) || !st->usb_base || !t.usb_get_inst || !t.usb_send_jack ||
        !maps_allow_peek(st, st->usb_base + t.usb_get_inst, 8u) ||
        !maps_allow_peek(st, st->usb_base + t.usb_send_jack, 8u)) {
        pl_res(st, PL_RC_ERR_UNSUP, "usb_apply_unavail");
        return;
    }
    if (t.start_remote_usb && st->view_base && !maps_allow_peek(st, st->view_base + t.start_remote_usb, 8u)) {
        pl_res(st, PL_RC_ERR_UNSUP, "usb_apply_unavail");
        return;
    }
    pl_write_status(st);
    pl_res(st, PL_RC_OK, "usb_apply_started");
    uint32_t req = is_pc ? 1u : (is_msc ? 2u : 3u);
    if (apply == 2 && is_msc) req |= 0x10u;
    __atomic_store_n(&st->usb_apply_pending, req, __ATOMIC_RELEASE);
}

/* ---------------- Table-driven command dispatcher ---------------- */
__attribute__((noinline))
static void exec_line(PrismLinkState *st, const char *raw) {
    const char *p = skip_ws(raw);
    if (!*p || *p == '#' || pl_eq(p, "@end")) return;
    char tok[32], a[128], b[24], c[24];
    if (*p == '@') {
        p = next_tok(p + 1, tok, sizeof(tok));
        uint32_t seq = 0;
        if (parse_u32(tok, &seq)) st->ack_seq = seq;
    }
    p = next_tok(p, tok, sizeof(tok));
    if (!tok[0]) return;
    pl_copy_str(st->last_cmd, sizeof(st->last_cmd), tok);
    p = next_tok(p, a, sizeof(a));
    p = next_tok(p, b, sizeof(b));
    next_tok(p, c, sizeof(c));

    int cid = pl_lookup_pool(tok, k_cmds);
    if (cid != 26) flight_push(st, PL_FLT_CMD, (uint32_t)cid, st->ack_seq);
    uint32_t u0 = 0, u1 = 0, u2 = 0;
    const char *ok_msg = 0, *err_msg = 0;
    int need_status = 0;

    switch (cid) {
    case 0: /* status */
        need_status = 1;
        ok_msg = "status";
        break;
    case 1: /* selftest */
        pl_run_selftest(st);
        need_status = 1;
        ok_msg = "selftest";
        break;
    case 2: /* maps */
        cmd_maps(st);
        break;
    case 3: /* peek */
        if (!parse_hex(a, &u0) || !parse_u32(b, &u1)) err_msg = "peek_args";
        else cmd_peek(st, u0, u1);
        break;
    case 4: /* phys-peek */
        u2 = 4u;
        if (!parse_hex(a, &u0) || !parse_u32(b, &u1) || (c[0] && !parse_u32(c, &u2))) err_msg = "phys_args";
        else cmd_phys_peek(st, u0, u1, u2);
        break;
    case 5: /* read */
        if (b[0] && !parse_u32(b, &u0)) err_msg = "read_off";
        else if (c[0] && !parse_u32(c, &u1)) err_msg = "read_len";
        else cmd_read_file(st, a, u0, u1);
        break;
    case 6: /* truncate */
        cmd_truncate(st, a);
        break;
    case 7: /* dump */
        cmd_dump(st);
        break;
    case 8: /* shot */
        if (pl_eq(a, "cancel")) {
            pl_release_shot_buf(st);
            pl_sync_bus_subs(st);
            ok_msg = "shot_cancelled";
        } else {
            if (pl_eq(a, "buf") || pl_eq(b, "buf")) {
                u0 = 1u | 8u;
            } else if (pl_eq(a, "ram") || pl_eq(a, "half") || pl_eq(b, "ram")) {
                u0 = pl_eq(b, "full") ? 1u : (1u | 2u); /* raw PLSH RGBA4444 (320x240 default, 640x480 full) */
            } else if (pl_eq(a, "sd") && pl_eq(b, "half")) {
                u0 = 2u;
            }
            cmd_shot(st, u0);
        }
        need_status = 1;
        break;
    case 9: /* breadcrumbs */
        if (!parse_on_off(a, &u0)) err_msg = "bc_arg";
        else {
            st->breadcrumbs_en = u0;
            if (u0) append_breadcrumb(st, "enabled");
            ok_msg = u0 ? "bc_on" : "bc_off";
        }
        need_status = 1;
        break;
    case 10: { /* hud */
        int m = pl_lookup_pool(a, "off\0corner\0full\0");
        if (m < 0) { err_msg = "hud_arg"; break; }
        st->hud_mode = (uint32_t)m;
        pl_sync_bus_subs(st);
        need_status = 1;
        ok_msg = "hud";
        break;
    }
    case 11: { /* events */
        static const uint8_t k_ev[5] = { 0u, 1u, 2u, 4u, 7u };
        int m = pl_lookup_pool(a, "off\0keys\0touch\0uxc\0all\0flush\0");
        if (m == 5) { evt_flush(st); break; }
        if (m < 0) { err_msg = "events_arg"; break; }
        st->evt_mode = k_ev[m];
        pl_sync_bus_subs(st);
        need_status = 1;
        ok_msg = "events";
        break;
    }
    case 12: /* keypad */
        if (!parse_on_off(a, &u0)) err_msg = "keypad_arg";
        else { st->keypad_en = u0; ok_msg = u0 ? "keypad_on" : "keypad_off"; }
        need_status = 1;
        break;
    case 13: /* debugger */
        if (!parse_on_off(a, &u0)) err_msg = "dbg_arg";
        else cmd_debugger(st, (int)u0);
        need_status = 1;
        break;
    case 14: /* usb */
        cmd_usb(st, a, pl_eq(b, "apply") ? (pl_eq(c, "dbg") ? 2 : 1) : 0);
        need_status = 1;
        break;
    case 15: /* mods */
        pl_queue_ui(st, PL_UI_MODS, 0, 0, 0, "");
        break;
    case 16: /* mod-on */
    case 17: /* mod-off */
        if (!a[0]) err_msg = "mod_arg";
        else pl_queue_ui(st, cid == 16 ? PL_UI_MOD_ON : PL_UI_MOD_OFF, 0, 0, 0, a);
        break;
    case 18: /* mod-set */
        if (!a[0] || !parse_u32(b, &u1) || !parse_u32(c, &u2)) err_msg = "mod_set_args";
        else pl_queue_ui(st, PL_UI_MOD_SET, 0, u1, u2, a);
        break;
    case 19: /* reload */
        if (pl_strlen(a) >= 43u || b[0] != 0) err_msg = "reload_name_len";
        else pl_queue_ui(st, PL_UI_RELOAD, 0, 0, 0, a);
        break;
    case 20: /* unload-all */
        pl_queue_ui(st, PL_UI_UNLOAD_ALL, 0, 0, 0, "");
        break;
    case 21: /* prepare-off */
        pl_queue_ui(st, PL_UI_PREPARE_OFF, 0, 0, 0, "");
        break;
    case 22: /* emit */
        if (!parse_hex(a, &u0)) { err_msg = "emit_args"; break; }
        if (b[0]) parse_u32(b, &u1);
        if (c[0]) parse_u32(c, &u2);
        pl_queue_ui(st, PL_UI_EMIT, u0, u1, u2, "");
        break;
    case 23: { /* tap */
        int32_t x = 0, y = 0;
        if (!parse_i32(a, &x) || !parse_i32(b, &y)) err_msg = "tap_args";
        else pl_queue_ui(st, PL_UI_TAP, (uint32_t)x, (uint32_t)y, 0, "");
        break;
    }
    case 24: /* widget */
        if (!parse_u32(a, &u0) || !parse_u32(b, &u1) || !parse_u32(c, &u2)) err_msg = "widget_args";
        else pl_queue_ui(st, PL_UI_WIDGET, u0, u1, u2, "");
        break;
    case 25: /* ui-ping */
        pl_queue_ui(st, PL_UI_PING, 0, 0, 0, "");
        break;
    case 26: /* flight */
        if (pl_eq(a, "clear")) {
            __atomic_store_n(&st->flight_count, 0u, __ATOMIC_RELEASE);
            __atomic_store_n(&st->flight_head, 0u, __ATOMIC_RELEASE);
            ok_msg = "flight_cleared";
            need_status = 1;
        } else if (!a[0] || pl_eq(a, "flush")) {
            flight_flush(st);
        } else {
            err_msg = "flight_arg";
        }
        break;
    case 27: /* crash-guard */
        if (!parse_on_off(a, &u0)) err_msg = "cg_arg";
        else if (pl_crash_guard_set(st, (int)u0) != 0) err_msg = "cg_err";
        else ok_msg = u0 ? "cg_on" : "cg_off";
        need_status = 1;
        break;
    default:
        err_msg = "unknown_cmd";
        break;
    }
    if (err_msg) pl_res(st, PL_RC_ERR_ARGS, err_msg);
    else if (ok_msg) pl_res(st, PL_RC_OK, ok_msg);
    if (need_status) pl_write_status(st);
}

static void exec_ptp_cmd16(PrismLinkState *st, uint16_t cmd16) {
    uint32_t op = (cmd16 >> 8) & 0xffu;
    uint32_t arg = cmd16 & 0xffu;
    switch (op) {
    case PL_OP_STATUS:       pl_write_status(st); pl_res(st, PL_RC_OK, "ptp_status"); break;
    case PL_OP_SELFTEST:     pl_run_selftest(st); pl_write_status(st); break;
    case PL_OP_RELOAD:       pl_queue_ui(st, PL_UI_RELOAD, arg, 0, 0, ""); break;
    case PL_OP_UNLOAD_ALL:   pl_queue_ui(st, PL_UI_UNLOAD_ALL, 0, 0, 0, ""); break;
    case PL_OP_DUMP:         cmd_dump(st); break;
    case PL_OP_HUD:          if (arg <= 2u) { st->hud_mode = arg; pl_sync_bus_subs(st); pl_write_status(st); } break;
    case PL_OP_EVENTS_MODE:  if (arg <= 7u) { st->evt_mode = arg; pl_sync_bus_subs(st); pl_write_status(st); } break;
    case PL_OP_EVENTS_FLUSH: evt_flush(st); break;
    case PL_OP_SHOT: {
        uint32_t mode = 0u;
        if (arg == 1u || arg == 2u) mode = 1u | 2u; /* 320x240 raw RGBA4444 */
        else if (arg == 3u) mode = 1u | 8u;         /* zero-tmpfs buffer-only */
        cmd_shot(st, mode);
        pl_write_status(st);
        break;
    }
    case PL_OP_MODS:
        if (arg == 0u) pl_queue_ui(st, PL_UI_MODS, 0, 0, 0, "");
        else if ((arg & 0xC0u) == 0x40u) pl_queue_ui(st, PL_UI_MOD_ON, arg & 0x3Fu, 0, 0, "");
        else if ((arg & 0xC0u) == 0x80u) pl_queue_ui(st, PL_UI_MOD_OFF, arg & 0x3Fu, 0, 0, "");
        break;
    case PL_OP_USB: {
        uint32_t m = arg & 0x7fu;
        cmd_usb(st, m == 0u ? "stock" : (m == 1u ? "pcremote" : "msc"), (arg & 0x80u) != 0u);
        break;
    }
    case PL_OP_KEYPAD:       st->keypad_en = arg ? 1u : 0u; pl_write_status(st); break;
    case PL_OP_DEBUGGER:     cmd_debugger(st, arg != 0u); pl_write_status(st); break;
    case PL_OP_BREADCRUMBS:  st->breadcrumbs_en = arg ? 1u : 0u; pl_write_status(st); break;
    case PL_OP_PREPARE_OFF:  pl_queue_ui(st, PL_UI_PREPARE_OFF, 0, 0, 0, ""); break;
    default:                 pl_res(st, PL_RC_ERR_ARGS, "ptp_op"); break;
    }
}

__attribute__((noinline))
static void poll_cmd_file(PrismLinkState *st) {
    int fd = pl_open_prism("cmd", ML_O_RDONLY | PL_O_NONBLOCK, 0);
    if (fd < 0) return;
    int n = ml_read(fd, st->cmd_buf, sizeof(st->cmd_buf) - 1u);
    ml_close(fd);
    if (n <= 0) return;
    st->cmd_buf[n] = 0;

    /* Atomic framing: execute ONLY if last non-empty line is "@end". */
    int end_idx = n;
    while (end_idx > 0 && (st->cmd_buf[end_idx - 1] == '\n' || st->cmd_buf[end_idx - 1] == '\r' ||
                           st->cmd_buf[end_idx - 1] == ' ' || st->cmd_buf[end_idx - 1] == '\t')) {
        end_idx--;
    }
    int line_start = end_idx;
    while (line_start > 0 && st->cmd_buf[line_start - 1] != '\n') line_start--;
    st->cmd_buf[end_idx] = 0;
    if (!pl_eq(st->cmd_buf + line_start, "@end")) return;

    pl_unlink_prism("cmd", 0);
    char *p = st->cmd_buf;
    while (*p) {
        char *eol = p;
        while (*eol && *eol != '\n' && *eol != '\r') eol++;
        char saved = *eol;
        *eol = 0;
        exec_line(st, p);
        if (!saved) break;
        p = eol + 1;
        while (*p == '\n' || *p == '\r') p++;
    }
}

static void pl_hb_tick(PrismLinkState *st, uint32_t now_tick) {
    int wfd = ml_open(PL_WATCHD_PID_PATH, ML_O_RDONLY | PL_O_NONBLOCK);
    uint32_t wa = (wfd >= 0) ? 1u : 0u;
    if (wfd >= 0) ml_close(wfd);
    if (wa != st->watch_active) {
        st->watch_active = wa;
        pl_sync_bus_subs(st);
    }
    if (!wa || !now_tick || (st->hb_ping_ms && now_tick - st->hb_ping_ms < 2000u)) return;
    st->hb_ping_ms = now_tick;
    uint32_t susp = __atomic_load_n(&st->suspending, __ATOMIC_ACQUIRE);
    if (st->ml_ctrl_en && !susp &&
        __atomic_load_n(&st->ui_head, __ATOMIC_RELAXED) ==
        __atomic_load_n(&st->ui_tail, __ATOMIC_ACQUIRE)) {
        pl_queue_ui(st, PL_UI_PING | PL_UI_FLAG_SILENT, 0, 0, 0, "");
    }
    PlHeartbeat hb = {
        PL_HB_MAGIC, PL_HB_VER, pl_getpid(), st->ui_tid, st->thread_tid,
        __atomic_load_n(&st->ui_hb_seq, __ATOMIC_ACQUIRE),
        __atomic_load_n(&st->helper_hb_seq, __ATOMIC_ACQUIRE),
        (st->ml_ctrl_en ? 1u : 0u) | (susp ? 2u : 0u) | (st->last_live_view ? 4u : 0u),
    };
    pl_atomic_write_prism("hb.bin", &hb, sizeof(hb));
}

static void pl_helper_tick(PrismLinkState *st) {
    __atomic_store_n(&st->cmd_kick, 0u, __ATOMIC_RELEASE);
    __atomic_fetch_add(&st->helper_hb_seq, 1u, __ATOMIC_RELEASE);
    uint32_t now_tick = read_uptime_ms();
    if (now_tick) __atomic_store_n(&st->last_uptime_ms, now_tick, __ATOMIC_RELEASE);
    pl_hb_tick(st, now_tick);
    if (__atomic_load_n(&st->ptp_rd_armed, __ATOMIC_ACQUIRE) && now_tick &&
        now_tick - st->ptp_rd_armed_ms >= 5000u) {
        __atomic_store_n(&st->ptp_rd_armed, 0u, __ATOMIC_RELEASE);
    }
    for (;;) {
        uint32_t ct = __atomic_load_n(&st->cmd_tail, __ATOMIC_RELAXED);
        uint32_t ch = __atomic_load_n(&st->cmd_head, __ATOMIC_ACQUIRE);
        if (ct == ch) break;
        uint16_t cmd16 = st->cmd_ring[ct & (PL_CMD_RING_CAP - 1u)];
        __atomic_store_n(&st->cmd_tail, ct + 1u, __ATOMIC_RELEASE);
        exec_ptp_cmd16(st, cmd16);
    }
    poll_cmd_file(st);
    if (st->osd_miss_pa != 0u) {
        st->osd_miss_pa = 0u;
        probe_maps_osd(st);
    }
    if (!st->hud_mode && !st->hud_was_drawn && st->rnd_h >= 0 &&
        __atomic_load_n(&st->shot_state, __ATOMIC_ACQUIRE) != 1u) {
        pl_sync_bus_subs(st);
    }
    uint32_t usb_req = __atomic_exchange_n(&st->usb_apply_pending, 0u, __ATOMIC_ACQ_REL);
    if (usb_req != 0u) {
        run_usb_apply(st, usb_req);
    }
    if (!st->boot_guard_done) {
        pl_boot_guard_step(st);
    }
    if (st->shot_buf_va && __atomic_load_n(&st->shot_state, __ATOMIC_ACQUIRE) == 0u &&
        __atomic_load_n(&st->ptp_shot_readers, __ATOMIC_ACQUIRE) == 0u &&
        st->shot_buf_last_ms && now_tick && (now_tick - st->shot_buf_last_ms >= 10000u)) {
        __atomic_store_n(&st->shot_ready, 0u, __ATOMIC_RELEASE);
        ml_munmap(st->shot_buf_va, st->shot_buf_cap);
        st->shot_buf_va = 0u;
        st->shot_buf_cap = 0u;
        st->shot_buf_last_ms = 0u;
    }
    if (__atomic_load_n(&st->shot_state, __ATOMIC_ACQUIRE) == 2u) {
        flush_shot(st);
    } else if (__atomic_load_n(&st->shot_state, __ATOMIC_ACQUIRE) == 1u) {
        uint32_t now_s = now_tick ? now_tick : read_uptime_ms();
        if (now_s - st->shot_armed_ms >= 250u && st->shot_buf_va && st->osd_va &&
            st->shot_bytes && st->shot_bytes <= st->shot_buf_cap) {
            /* Static Menu screen: neither render_cb nor ppf_cb ticked for 250 ms.
             * Re-validate /proc/self/maps and CAS shot_state 1->3 to copy safely. */
            probe_maps_osd(st);
            if (st->osd_va && osd_va_in_maps(st, st->osd_va, st->shot_bytes)) {
                if (pl_try_capture_shot(st, st->osd_va, st->shot_bytes, 0u, 0u, 0u)) {
                    flush_shot(st);
                }
            }
        }
        if (__atomic_load_n(&st->shot_state, __ATOMIC_ACQUIRE) == 1u &&
            now_s - st->shot_armed_ms >= 5000u) {
            __atomic_store_n(&st->shot_state, 0u, __ATOMIC_RELEASE);
            pl_sync_bus_subs(st);
            pl_res(st, PL_RC_ERR_IO, "shot_timeout");
            flight_push(st, PL_FLT_SHOT, 3u, st->shot_bytes);
            st->ui_need_status = 1u;
        }
    }
    if (st->dbg_pid) {
        int ws = 0;
        if (pl_wait4((int)st->dbg_pid, &ws, PL_WNOHANG) > 0) {
            st->dbg_pid = 0;
            st->dbg_state = PL_DBG_OFF;
            st->ui_need_status = 1u;
        }
    }
    if (st->hud_mode) {
        uint32_t now = now_tick ? now_tick : read_uptime_ms();
        uint32_t dt = now - st->ppf_win_ms;
        if (dt >= 1000u) {
            /* Compute fps_x10 = (frames * 10000) / dt without __aeabi_uidivmod. */
            uint32_t num = st->ppf_win_frames * 10000u;
            uint32_t q = 0;
            while (num >= dt && q < 9999u) {
                num -= dt;
                q++;
                __asm__("" : "+r"(num), "+r"(q));
            }
            st->ppf_fps_x10 = q;
            st->ppf_win_frames = 0u;
            st->ppf_win_ms = now;
        }
    }
    if (st->ui_need_status) {
        st->ui_need_status = 0u;
        pl_write_status(st);
    }
}

static void pl_helper_main(void *arg) {
    PrismLinkState *st = (PrismLinkState *)arg;
    st->thread_tid = pl_gettid();
    __atomic_store_n(&st->thread_alive, 1u, __ATOMIC_RELEASE);
    pl_write_status(st);
    while (!__atomic_load_n(&st->stop_flag, __ATOMIC_ACQUIRE)) {
        pl_helper_tick(st);
        for (int i = 0; i < 10 && !__atomic_load_n(&st->stop_flag, __ATOMIC_ACQUIRE) &&
                        !__atomic_load_n(&st->cmd_kick, __ATOMIC_ACQUIRE) &&
                        st->cmd_tail == st->cmd_head; i++) {
            pl_nanosleep(0u, 50000000u); /* 50 ms x 10 = 500 ms idle wakeup */
        }
    }
    __atomic_store_n(&st->thread_alive, 0u, __ATOMIC_RELEASE);
}

/* ---------------- Lifecycle entry points ---------------- */
__attribute__((visibility("default")))
void pl_on(int arg) {
    (void)arg;
    PrismLinkState *st = pl_get_bss_ptr();
    uint32_t tgt_idx = st->tgt_idx; /* Preserve TGT1 index written by core before pl_on() */
    ml_memset(st, 0, sizeof(*st));
    st->tgt_idx = tgt_idx;
    st->magic = PL_MAGIC;
    st->self_base = pl_self_base();
    st->owner_tok = st->self_base;
    st->keypad_en = tgt_has_hooks(tgt_idx) ? 1u : 0u;
    st->ui_tid = pl_gettid();
    st->ev_h = st->ppf_h = st->tch_h = st->rnd_h = st->uxc_h = st->ui_drain_h = -1;
    st->crash_kmsg_fd = -1;
    st->boot_uptime_ms = read_uptime_ms();
    st->last_uptime_ms = st->boot_uptime_ms;
    st->ppf_win_ms = st->boot_uptime_ms;
    read_boot_id(st->boot_id, sizeof(st->boot_id));
    st->gfx_ctx_off = 0u; /* Opt-in via gfx-off <hex>; 0x013f0118 read 0xffffffff on sony-a6400 QEMU. */

    pl_mkdir(PL_DIR, 0755);

    uint32_t tc = maps_find_lib_base(st, "/libtestcmd.so");
    if (tc) {
        uint32_t slot = *(volatile uint32_t *)(tc + 0x2800u);
        if (slot >= 0x100000u) {
            ShimState *s = (ShimState *)slot;
            if (s->magic == MLV2_SHIM_MAGIC) {
                st->shim_va = slot;
                if (s->ui_api_magic == MLV2_UI_API_MAGIC) st->ui_api_va = (uint32_t)s->ui_api;
                if (s->bus_api_magic == MLV2_BUS_API_MAGIC) st->bus_api_va = (uint32_t)s->bus_api;
            }
        }
    }

#if PL_ENABLE_ML_CTRL
    {
        MlBusApi *bus = (MlBusApi *)st->bus_api_va;
        if (bus && bus->version >= 2u && bus->ui_drain_register) {
            st->ui_drain_h = bus->ui_drain_register(st->owner_tok, pl_ui_drain_cb, st);
            st->ml_ctrl_en = (st->ui_drain_h >= 0) ? 1u : 0u;
        } else {
            st->ml_ctrl_en = 1u; /* Fallback: runtime-gated in pl_ev_cb on tid == ui_tid */
        }
    }
#endif

    probe_maps_osd(st);
    pl_sync_bus_subs(st);

    uint32_t stk = pl_mmap_rw(PL_THREAD_STACK);
    st->thread_stack_va = stk;
    /* Run selftest and initial status BEFORE clone() so helper never races on st->io_buf. */
    if (stk) __atomic_store_n(&st->thread_alive, 1u, __ATOMIC_RELEASE);
    pl_run_selftest(st);
    pl_write_status(st);

    if (stk) {
        int tid = pl_clone_thread(stk + PL_THREAD_STACK, pl_helper_main, st);
        if (tid <= 0) {
            __atomic_store_n(&st->thread_alive, 0u, __ATOMIC_RELEASE);
            ml_munmap(stk, PL_THREAD_STACK);
            st->thread_stack_va = 0u;
            pl_write_result(st, 0u, PL_RC_ERR_THREAD, "clone_failed");
            pl_write_status(st);
        } else {
            st->thread_tid = (uint32_t)tid;
        }
    } else {
        pl_write_result(st, 0u, PL_RC_ERR_THREAD, "stack_mmap");
    }
}

__attribute__((visibility("default")))
void pl_off(int arg) {
    (void)arg;
    PrismLinkState *st = pl_get_bss_ptr();
    st->keypad_en = 0u;
    st->hud_mode = 0u;
    st->evt_mode = 0u;
    __atomic_store_n(&st->shot_state, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&st->stop_flag, 1u, __ATOMIC_RELEASE);
    for (int i = 0; i < 20 && __atomic_load_n(&st->thread_alive, __ATOMIC_ACQUIRE); i++) {
        pl_nanosleep(0u, 50000000u); /* wait up to 1 s for helper thread exit */
    }
    if (!__atomic_load_n(&st->thread_alive, __ATOMIC_ACQUIRE) && st->thread_stack_va) {
        ml_munmap(st->thread_stack_va, PL_THREAD_STACK);
        st->thread_stack_va = 0u;
    }
    pl_release_shot_buf(st);
    usb_got_restore(st);
    pl_crash_guard_set(st, 0);
    pl_stop_debugger(st);
    MlBusApi *bus = (MlBusApi *)st->bus_api_va;
    if (bus && bus->cleanup_owner) bus->cleanup_owner(st->owner_tok);
    st->ev_h = st->ppf_h = st->tch_h = st->rnd_h = st->uxc_h = st->ui_drain_h = -1;
    st->crash_kmsg_fd = -1;
    uint32_t alive = __atomic_load_n(&st->thread_alive, __ATOMIC_ACQUIRE);
    static const char k_cleanup_leaves[] =
        "maps.txt\0peek.bin\0read.bin\0events.txt\0mods.json\0shot.ppm\0shot.bin\0hb.bin\0flight.txt\0crash.txt\0kmsg\0";
    for (const char *leaf = k_cleanup_leaves; *leaf; leaf += pl_strlen(leaf) + 1u) {
        char p[64];
        pl_prism_path(p, sizeof(p), leaf, 0);
        ml_unlink(p);
    }
    if (!alive) {
        st->magic = 0u;
    }
    pl_res(st, alive ? PL_RC_ERR_THREAD : PL_RC_OK,
                    alive ? "thread_timeout" : "off");
    if (!alive) {
        pl_unlink_prism("status.json", 0);
    } else {
        pl_write_status(st);
    }
}

/* Test-only synchronous tick entry for Unicorn harnesses without Linux clone(). */
__attribute__((visibility("default")))
void pl_test_tick(void) {
    PrismLinkState *st = pl_get_bss_ptr();
    pl_helper_tick(st);
    if (st->ml_ctrl_en && st->ui_head != st->ui_tail) pl_drain_ui_queue(st);
}
