/* WiFiSync body identity, validated list and run mode (see wifisync_trust.h).
 *
 * Built into the mod with its flags: the tables hold arrays, not pointers
 * (no absolute relocation), there is no switch (no TBB/TBH jump table) and
 * no division (no __aeabi helper).
 */
#include "wifisync_trust.h"

/* ------------------------------------------------------------ the tables */

/* The validated list: one row per (body code, build) pair. system_version is
 * the /version.txt of that firmware's root file system, read offline; it
 * names the build only when /proc/version does not (WS_BUILD_SYSVER). */
typedef struct ws_trust_row_t {
    uint32_t body_code;
    uint32_t trust;
    char     build[WS_ID_BUILD];
    char     system_version[WS_ID_SYSVER];
} ws_trust_row_t;

static const ws_trust_row_t ws_trust_table[] = {
    /* ILCE-6400 2.00 from Sony's public updater: supervised camera sessions. */
    { 38111u, WS_TRUST_CAMERA,  "8.2.5.7", "38111_03.2019052701" },
    /* Profiles verified offline against each firmware's own files. */
    { 38111u, WS_TRUST_OFFLINE, "8.2.6.0", "38111_06.2021081003" },   /* ILCE-6400 2.00 */
    { 38115u, WS_TRUST_OFFLINE, "8.2.6.0", "38115_03.2021040601" },   /* ILCE-6100 */
    { 38117u, WS_TRUST_OFFLINE, "8.2.7.6", "38117_03.2026041003" },   /* ILCE-6400A 1.01 */
    { 37161u, WS_TRUST_OFFLINE, "8.2.6.0", "37161_01.2021032401" },   /* ILCE-7RM3A */
    { 38114u, WS_TRUST_OFFLINE, "8.2.6.0", "38114_02.2020071501" },   /* ILCE-6600 1.10 */
    { 37114u, WS_TRUST_OFFLINE, "8.2.7.6", "37114_13.2026020901" },   /* ILCE-7M3 4.04 */
    /* ILCE-7C 2.03: profile ilce7c-fw203-8276.json verified offline against
     * E0841's files (Fsys family B, /sys/power/state hook 0x00009548,
     * ConPutWriteStill +0x0089D668); resolver shadow_same 0 and the 5 GHz AP,
     * catalog and clean OFF ran physically with allow_untested=1
     * (E2600016, E2600017). Still offline-level: capture/suspend hooks not
     * live-tested on a 7C. */
    { 39119u, WS_TRUST_OFFLINE, "8.2.7.6", "39119_08.2026013101" },
    /* Not listed, so unknown: ILCE-7C 2.00 and the ZV-E10 (Fsys family B,
     * proven offline only; the 7C's WL_REG_ON from factory presets, the
     * ZV-E10's not known). */
};
#define WS_TRUST_ROWS (sizeof(ws_trust_table) / sizeof(ws_trust_table[0]))

/* Display names. 38111, 38114 and 37114 are tied to a model by a Sony
 * updater; the others by the name each dump was given. Shown, never used to
 * decide anything. */
typedef struct ws_body_name_t {
    uint32_t body_code;
    char     name[WS_ID_NAME];
} ws_body_name_t;

static const ws_body_name_t ws_body_names[] = {
    { 38111u, "ILCE-6400" },
    { 38115u, "ILCE-6100" },
    { 38117u, "ILCE-6400A" },
    { 37161u, "ILCE-7RM3A" },
    { 38114u, "ILCE-6600" },
    { 37114u, "ILCE-7M3" },
    { 39119u, "ILCE-7C" },
    { 30110u, "ZV-E10" },
    { 32001u, "ILCE-6700" },
};
#define WS_BODY_NAMES (sizeof(ws_body_names) / sizeof(ws_body_names[0]))

/* ------------------------------------------------------------ helpers */

static int is_digit(char c) { return c >= '0' && c <= '9'; }

/* What a string in /status or the log may hold: letters, digits, '.', '_'
 * and '-', as a bitmap of 16 characters per entry. Not a chain of
 * comparisons: GCC turned that one into a TBB jump table. Every entry is
 * under 0x10000, so no word of it looks like a library address to
 * pack_mod_v2 (as the camera profile table's 16-bit halves). */
static const uint32_t ws_word_map[8] = {
    0x0000u, 0x0000u,           /*   0..31: none */
    0x6000u, 0x03FFu,           /*  32..47: '-' '.';  48..63: '0'..'9' */
    0xFFFEu, 0x87FFu,           /*  64..79: 'A'..'O'; 80..95: 'P'..'Z' '_' */
    0xFFFEu, 0x07FFu,           /* 96..111: 'a'..'o'; 112..127: 'p'..'z' */
};

static int is_word(char c) {
    uint32_t u = (uint8_t)c;
    return u < 128u && ((ws_word_map[u >> 4] >> (u & 15u)) & 1u);
}

/* Copy at most cap - 1 bytes of src (n bytes at most), up to its NUL or its
 * first character that is not a word character, always terminated: nothing
 * else reaches /status or the log. */
static void copy_str(char *dst, uint32_t cap, const char *src, uint32_t n) {
    uint32_t i = 0;
    while (src && i < n && is_word(src[i]) && i + 1u < cap) { dst[i] = src[i]; i++; }
    dst[i] = 0;
}

/* Append src to dst (cap bytes in all), on the same terms. */
static void cat_str(char *dst, uint32_t cap, const char *src) {
    uint32_t i = ws_strlen(dst);
    copy_str(dst + i, cap - i, src, cap);
}

/* ------------------------------------------------------------ identity */

/* /version.txt: its first line (up to '\n', '\r', a NUL or the end). The body
 * code is its 1 to 7 leading digits when '_' follows them (the mod's rule
 * since profiles were keyed by body), and not 0. The whole line is kept only
 * in the shape of every firmware read so far, <code>_<letters, digits, '.',
 * '_', '-'> ("38111_03.2019052701"), shorter than WS_ID_SYSVER; otherwise
 * nothing of it is shown. */
static void parse_system_version(ws_identity *id, const char *b, uint32_t n) {
    uint32_t len = 0, i, digits, code = 0;
    int ok;
    if (!b) { id->sys_state = WS_SYS_MISSING; return; }
    while (len < n && b[len] && b[len] != '\n' && b[len] != '\r') len++;
    id->sys_len = len;
    for (i = 0; i < len && i < 8u && is_digit(b[i]); i++) code = code * 10u + (uint32_t)(b[i] - '0');
    digits = i;
    if (digits >= 1u && digits <= 7u && digits < len && b[digits] == '_' && code) id->body_code = code;
    ok = id->body_code != 0u && len < WS_ID_SYSVER && len > digits + 1u;
    for (i = digits + 1u; ok && i < len; i++)
        if (!is_word(b[i])) ok = 0;
    if (ok) {
        copy_str(id->system_version, sizeof(id->system_version), b, len);
        id->sys_state = WS_SYS_OK;
    } else {
        id->sys_state = WS_SYS_ODD;
    }
}

static const char ws_ce_tag[] = "Sony CE Linux ";
#define WS_CE_TAG_LEN (sizeof(ws_ce_tag) - 1u)

/* The build after each "Sony CE Linux " in b[0..n): 2 to 4 parts of 1 to 3
 * digits joined by '.', then, inside the bytes read, a character that is not
 * a letter, digit, '.', '_' or '-' (')' in every banner seen). A build that
 * runs to the end of the bytes may be cut ("8.2.5" of "8.2.5.7"): refused.
 * Returns 0 with out set, or a WS_KVER_* reason with out "". */
static uint32_t parse_build(const char *b, uint32_t n, char *out) {
    char found[WS_ID_BUILD];
    uint32_t i = 0, k = 0;
    out[0] = 0;
    found[0] = 0;
    if (!b) return WS_KVER_UNREADABLE;
    while (k < n && b[k]) k++;
    n = k;                                   /* a NUL ends the text */
    while (i + WS_CE_TAG_LEN <= n) {
        char tmp[WS_ID_BUILD];
        uint32_t j, t = 0, parts = 1, run = 0;
        for (k = 0; k < WS_CE_TAG_LEN && b[i + k] == ws_ce_tag[k]; k++) {}
        if (k < WS_CE_TAG_LEN) { i++; continue; }
        for (j = i + WS_CE_TAG_LEN; j < n && (is_digit(b[j]) || b[j] == '.'); j++) {
            if (b[j] == '.') {
                if (run == 0u) break;            /* ".." or a leading '.' */
                parts++;
                run = 0;
            } else if (++run > 3u) {
                break;
            }
            if (t + 1u >= sizeof(tmp)) break;
            tmp[t++] = b[j];
        }
        tmp[t] = 0;
        /* j == n: the bytes end inside the build, which may be cut. */
        if (j >= n || run == 0u || parts < 2u || parts > 4u || is_word(b[j])) return WS_KVER_CUT;
        if (found[0] && !ws_streq(found, tmp)) return WS_KVER_CONFLICT;
        copy_str(found, sizeof(found), tmp, t);
        i = j;
    }
    if (!found[0]) return WS_KVER_NO_TAG;
    copy_str(out, WS_ID_BUILD, found, sizeof(found));
    return 0;
}

void ws_identity_parse(ws_identity *id, const char *sys, uint32_t sys_len,
                       const char *kver, uint32_t kver_len) {
    uint32_t r;
    ws_memset(id, 0, sizeof(*id));
    parse_system_version(id, sys, sys_len);
    id->build_why = parse_build(kver, kver_len, id->build);
    if (id->build_why == 0u) {
        id->build_src = WS_BUILD_KERNEL;
    } else if (id->build_why != WS_KVER_CONFLICT && id->sys_state == WS_SYS_OK) {
        /* No build in the banner: a /version.txt that is exactly a listed
         * firmware's names it. Two banners that disagree are not helped. */
        for (r = 0; r < WS_TRUST_ROWS; r++) {
            const ws_trust_row_t *row = &ws_trust_table[r];
            if (row->body_code == id->body_code && ws_streq(row->system_version, id->system_version)) {
                copy_str(id->build, sizeof(id->build), row->build, sizeof(row->build));
                id->build_src = WS_BUILD_SYSVER;
                break;
            }
        }
    }
    copy_str(id->name, sizeof(id->name), ws_body_name(id->body_code), WS_ID_NAME);
}

const char *ws_body_name(uint32_t body_code) {
    uint32_t i;
    if (!body_code) return "";
    for (i = 0; i < WS_BODY_NAMES; i++)
        if (ws_body_names[i].body_code == body_code) return ws_body_names[i].name;
    return "";
}

/* ------------------------------------------------------------ trust */

uint32_t ws_trust_lookup(uint32_t body_code, const char *build) {
    uint32_t i;
    if (!body_code || !build || !build[0]) return WS_TRUST_UNKNOWN;
    for (i = 0; i < WS_TRUST_ROWS; i++)
        if (ws_trust_table[i].body_code == body_code && ws_streq(ws_trust_table[i].build, build))
            return ws_trust_table[i].trust;
    return WS_TRUST_UNKNOWN;
}

uint32_t ws_trust_rows(void) { return (uint32_t)WS_TRUST_ROWS; }

uint32_t ws_trust_row(uint32_t i, uint32_t *body_code, const char **build, const char **system_version) {
    if (i >= WS_TRUST_ROWS) return 0;
    if (body_code) *body_code = ws_trust_table[i].body_code;
    if (build) *build = ws_trust_table[i].build;
    if (system_version) *system_version = ws_trust_table[i].system_version;
    return ws_trust_table[i].trust;
}

/* The decision table, in this order:
 *   unknown, allow_untested not 1        -> dry_run (whatever was resolved)
 *   Fsys, pin or radio file not resolved  -> refused (first missing, in that order)
 *   unknown, allow_untested 1             -> watcher: no code patch, no GOT write
 *   trusted, capture site resolved        -> hooks; suspend hook only if resolved
 *   trusted, capture site not resolved    -> watcher; suspend hook only if resolved */
void ws_trust_mode(ws_trust_decision *d, uint32_t trust, uint32_t allow_untested, uint32_t resolved) {
    ws_memset(d, 0, sizeof(*d));
    d->trust = (trust == WS_TRUST_CAMERA || trust == WS_TRUST_OFFLINE) ? trust : WS_TRUST_UNKNOWN;
    if (d->trust == WS_TRUST_UNKNOWN && allow_untested != 1u) {
        d->mode = WS_MODE_DRY_RUN;
        d->reason = WS_WHY_DRY_RUN;
        return;
    }
    d->mode = WS_MODE_REFUSED;
    if (!(resolved & WS_RES_FSYS)) { d->reason = WS_WHY_FSYS; return; }
    if (!(resolved & WS_RES_PIN))  { d->reason = WS_WHY_PIN; return; }
    if (!(resolved & WS_RES_RADIO)) { d->reason = WS_WHY_RADIO; return; }
    d->on_allowed = 1;
    if (d->trust == WS_TRUST_UNKNOWN) {
        d->mode = WS_MODE_WATCHER;
        d->card_watcher = 1;
        d->reason = WS_WHY_ALLOW_UNTESTED;
        return;
    }
    d->suspend_hook = (resolved & WS_RES_SUSPEND) ? 1u : 0u;
    if (resolved & WS_RES_CAPTURE) {
        d->mode = WS_MODE_HOOKS;
        d->capture_hook = 1;
        d->reason = d->suspend_hook ? WS_WHY_NONE : WS_WHY_NO_SUSPEND_HOOK;
    } else {
        d->mode = WS_MODE_WATCHER;
        d->card_watcher = 1;
        d->reason = WS_WHY_NO_CAPTURE_HOOK;
    }
}

void ws_trust_decide(ws_trust_decision *d, const ws_identity *id, uint32_t allow_untested,
                     uint32_t resolved) {
    ws_trust_mode(d, ws_trust_lookup(id->body_code, id->build), allow_untested, resolved);
}

/* ------------------------------------------------------------ names */

/* The n-th of the NUL-separated names in p. A walk over one string literal,
 * as the core's preview_error_name(): a switch, or an if-chain the compiler
 * turns into one, can become a TBB jump table or a table of pointers. */
static const char *nth_name(const char *p, uint32_t n) {
    while (n--) p += ws_strlen(p) + 1u;
    return p;
}

const char *ws_trust_name(uint32_t trust) {
    return nth_name("unknown\0offline\0camera", trust <= WS_TRUST_CAMERA ? trust : WS_TRUST_UNKNOWN);
}

const char *ws_mode_name(uint32_t mode) {
    return nth_name("refused\0dry_run\0watcher\0hooks", mode <= WS_MODE_HOOKS ? mode : WS_MODE_REFUSED);
}

const char *ws_reason_name(uint32_t reason) {
    return nth_name("\0dry_run\0allow_untested\0no_capture_hook\0no_suspend_hook\0"
                    "fsys_unresolved\0pin_unresolved\0radio_missing",
                    reason <= WS_WHY_RADIO ? reason : WS_WHY_NONE);
}

/* ------------------------------------------------------------ report */

void ws_trust_status_fill(ws_trust_status *st, const ws_identity *id, const ws_trust_decision *d,
                          uint32_t allow_untested) {
    ws_memset(st, 0, sizeof(*st));
    st->body_code = id->body_code;
    st->allow_untested = allow_untested == 1u ? 1u : 0u;
    copy_str(st->body_name, sizeof(st->body_name), id->name, sizeof(id->name));
    copy_str(st->system_version, sizeof(st->system_version), id->system_version,
             sizeof(id->system_version));
    copy_str(st->os_build, sizeof(st->os_build), id->build, sizeof(id->build));
    copy_str(st->trust, sizeof(st->trust), ws_trust_name(d->trust), 8u);
    copy_str(st->mode, sizeof(st->mode), ws_mode_name(d->mode), 8u);
    copy_str(st->mode_reason, sizeof(st->mode_reason), ws_reason_name(d->reason), 16u);
}

void ws_trust_log(const ws_identity *id, const ws_trust_decision *d, uint32_t allow_untested,
                  uint32_t resolved, void (*log)(void *ctx, const char *msg, uint32_t value),
                  void *ctx) {
    char m[48];
    if (!log) return;
    if (id->sys_state == WS_SYS_OK) {
        m[0] = 0;
        cat_str(m, sizeof(m), "sys_");
        cat_str(m, sizeof(m), id->system_version);
        log(ctx, m, id->body_code);
    } else if (id->sys_state == WS_SYS_MISSING) {
        log(ctx, "sys_missing", 0);
    } else {
        log(ctx, "sys_odd", id->sys_len);
    }
    if (id->build_src == WS_BUILD_NONE) log(ctx, "os_build_unknown", id->build_why);
    else if (id->build_src == WS_BUILD_SYSVER) log(ctx, "os_build_from_sys", id->build_why);
    log(ctx, "resolved", resolved);
    log(ctx, "allow_untested", allow_untested == 1u ? 1u : 0u);
    m[0] = 0;
    cat_str(m, sizeof(m), ws_trust_name(d->trust));
    cat_str(m, sizeof(m), "_");
    cat_str(m, sizeof(m), ws_mode_name(d->mode));
    cat_str(m, sizeof(m), "_");
    cat_str(m, sizeof(m), id->build[0] ? id->build : "none");
    log(ctx, m, id->body_code);
    if (d->reason != WS_WHY_NONE) {
        m[0] = 0;
        cat_str(m, sizeof(m), "why_");
        cat_str(m, sizeof(m), ws_reason_name(d->reason));
        log(ctx, m, resolved);
    }
}

uint32_t ws_ble_prov_allowed(uint32_t ble_prov, uint32_t trust) {
    return (ble_prov == 1u && trust == WS_TRUST_CAMERA) ? 1u : 0u;
}
