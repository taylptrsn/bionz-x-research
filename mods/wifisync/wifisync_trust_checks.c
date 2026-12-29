/* WiFiSync identity and trust checks (wifisync_trust.c).
 *
 * Freestanding, like wifisync_checks.c: every check writes one {name, pass}
 * record into the exported table, and a runner prints them
 * (test_trust_host.c on the host). Covers every row of the validated list,
 * every row of the decision table plus a sweep of all inputs against its
 * safety rules, odd /version.txt and /proc/version inputs, the ON log lines
 * and the /status fields.
 */
#include "wifisync_trust.h"

typedef struct ws_check_result {
    const char *name;
    uint32_t pass;
} ws_check_result;

#define WS_MAX_TRUST_CHECKS 192u

ws_check_result g_trust_checks[WS_MAX_TRUST_CHECKS];
uint32_t g_trust_check_count;
uint32_t g_trust_check_fail;

static void chk(const char *name, int cond) {
    if (g_trust_check_count >= WS_MAX_TRUST_CHECKS) { g_trust_check_fail++; return; }
    g_trust_checks[g_trust_check_count].name = name;
    g_trust_checks[g_trust_check_count].pass = cond ? 1u : 0u;
    g_trust_check_count++;
    if (!cond) g_trust_check_fail++;
}

static int contains(const char *hay, const char *needle) {
    uint32_t n = ws_strlen(needle);
    if (!n) return 1;
    while (*hay) {
        if (ws_strneq(hay, needle, n)) return 1;
        hay++;
    }
    return 0;
}

/* Banners in the shape of the real ones (E0707, the retail-200 evidence),
 * with a made-up build host. */
#define BANNER_8257 "Linux version 3.0.27_nl-rt106+ (builder@host) (gcc version 4.5.1 " \
                    "(20170415 (Sony CE Linux 8.2.5.7)) ) #1 SMP PREEMPT RT Mon May 27 14:09:40 JST 2019\n"
#define BANNER_8260 "Linux version 3.0.27_nl-rt106+ (builder@host) (gcc version 4.5.1 " \
                    "(Sony CE Linux 8.2.6.0) ) #1 SMP PREEMPT RT Tue Aug 10 13:03:39 JST 2021\n"
#define BANNER_8276 "Linux version 3.0.27_nl-rt106+ (builder@host) (gcc version 4.5.1 " \
                    "(Sony CE Linux 8.2.7.6) ) #1 SMP PREEMPT RT\n"

static ws_identity g_id;

static void parse(const char *sys, const char *kver) {
    ws_identity_parse(&g_id, sys, sys ? ws_strlen(sys) : 0u, kver, kver ? ws_strlen(kver) : 0u);
}

/* ---------------------------------------------------------- the validated list */

static void run_table_checks(void) {
    uint32_t i, code = 0, ok_shape = 1, ok_names = 1, ok_unique = 1, ok_fallback = 1;
    const char *build = 0, *sysver = 0;

    chk("table_eight_rows", ws_trust_rows() == 8u);
    chk("table_6400_8257_camera", ws_trust_lookup(38111u, "8.2.5.7") == WS_TRUST_CAMERA);
    chk("table_6400_8260_offline", ws_trust_lookup(38111u, "8.2.6.0") == WS_TRUST_OFFLINE);
    chk("table_6100_8260_offline", ws_trust_lookup(38115u, "8.2.6.0") == WS_TRUST_OFFLINE);
    chk("table_6400a_8276_offline", ws_trust_lookup(38117u, "8.2.7.6") == WS_TRUST_OFFLINE);
    chk("table_7rm3a_8260_offline", ws_trust_lookup(37161u, "8.2.6.0") == WS_TRUST_OFFLINE);
    chk("table_6600_8260_offline", ws_trust_lookup(38114u, "8.2.6.0") == WS_TRUST_OFFLINE);
    chk("table_7m3_8276_offline", ws_trust_lookup(37114u, "8.2.7.6") == WS_TRUST_OFFLINE);
    chk("table_7c_8276_offline", ws_trust_lookup(39119u, "8.2.7.6") == WS_TRUST_OFFLINE);
    chk("table_only_one_camera_pair",
        ws_trust_row(0, 0, 0, 0) == WS_TRUST_CAMERA && ws_trust_row(1, 0, 0, 0) == WS_TRUST_OFFLINE &&
        ws_trust_row(2, 0, 0, 0) == WS_TRUST_OFFLINE && ws_trust_row(3, 0, 0, 0) == WS_TRUST_OFFLINE &&
        ws_trust_row(4, 0, 0, 0) == WS_TRUST_OFFLINE && ws_trust_row(5, 0, 0, 0) == WS_TRUST_OFFLINE &&
        ws_trust_row(6, 0, 0, 0) == WS_TRUST_OFFLINE && ws_trust_row(7, 0, 0, 0) == WS_TRUST_OFFLINE);
    chk("table_row_past_end", ws_trust_row(8, &code, &build, &sysver) == 0u);

    /* Unlisted pairs: other bodies, other builds, crossed pairs, near misses. */
    chk("table_7c_unknown", ws_trust_lookup(39119u, "8.2.6.0") == WS_TRUST_UNKNOWN);
    chk("table_zve10_unknown", ws_trust_lookup(30110u, "8.2.7.6") == WS_TRUST_UNKNOWN);
    chk("table_6700_unknown", ws_trust_lookup(32001u, "14.0.1.0") == WS_TRUST_UNKNOWN);
    chk("table_6400_new_build_unknown", ws_trust_lookup(38111u, "8.2.7.6") == WS_TRUST_UNKNOWN);
    chk("table_6100_other_build_unknown", ws_trust_lookup(38115u, "8.2.5.7") == WS_TRUST_UNKNOWN);
    chk("table_6400a_on_6400_build_unknown", ws_trust_lookup(38117u, "8.2.6.0") == WS_TRUST_UNKNOWN);
    chk("table_build_prefix_unknown", ws_trust_lookup(38111u, "8.2.5") == WS_TRUST_UNKNOWN &&
                                      ws_trust_lookup(38111u, "8.2.5.70") == WS_TRUST_UNKNOWN);
    chk("table_no_body_or_build_unknown", ws_trust_lookup(0u, "8.2.5.7") == WS_TRUST_UNKNOWN &&
                                          ws_trust_lookup(38111u, "") == WS_TRUST_UNKNOWN &&
                                          ws_trust_lookup(38111u, 0) == WS_TRUST_UNKNOWN);

    /* Every row: its /version.txt starts with its body code and "_", parses
     * as WS_SYS_OK, names the row's build on its own (the fallback), has a
     * display name, and no two rows share a pair. */
    for (i = 0; ws_trust_row(i, &code, &build, &sysver); i++) {
        uint32_t j, c2 = 0;
        const char *b2 = 0;
        ws_identity_parse(&g_id, sysver, ws_strlen(sysver), 0, 0);
        if (g_id.sys_state != WS_SYS_OK || g_id.body_code != code) ok_shape = 0;
        if (g_id.build_src != WS_BUILD_SYSVER || !ws_streq(g_id.build, build)) ok_fallback = 0;
        if (!ws_body_name(code)[0] || !ws_streq(g_id.name, ws_body_name(code))) ok_names = 0;
        for (j = i + 1u; ws_trust_row(j, &c2, &b2, 0); j++)
            if (c2 == code && ws_streq(b2, build)) ok_unique = 0;
    }
    chk("table_rows_version_shape", ok_shape);
    chk("table_rows_version_names_build", ok_fallback);
    chk("table_rows_have_names", ok_names);
    chk("table_rows_unique", ok_unique);

    chk("names_known_codes", ws_streq(ws_body_name(38111u), "ILCE-6400") &&
                             ws_streq(ws_body_name(38115u), "ILCE-6100") &&
                             ws_streq(ws_body_name(38117u), "ILCE-6400A") &&
                             ws_streq(ws_body_name(37161u), "ILCE-7RM3A") &&
                             ws_streq(ws_body_name(38114u), "ILCE-6600") &&
                             ws_streq(ws_body_name(37114u), "ILCE-7M3") &&
                             ws_streq(ws_body_name(39119u), "ILCE-7C") &&
                             ws_streq(ws_body_name(30110u), "ZV-E10") &&
                             ws_streq(ws_body_name(32001u), "ILCE-6700"));
    chk("names_unknown_code_empty", ws_body_name(0u)[0] == 0 && ws_body_name(12345u)[0] == 0);
}

/* ---------------------------------------------------------- /version.txt */

static void run_sysver_checks(void) {
    parse("38111_03.2019052701", BANNER_8257);
    chk("sys_plain", g_id.sys_state == WS_SYS_OK && g_id.body_code == 38111u &&
                     ws_streq(g_id.system_version, "38111_03.2019052701") && g_id.sys_len == 19u &&
                     ws_streq(g_id.name, "ILCE-6400"));
    parse("38117_03.2026041003\n", 0);
    chk("sys_newline", g_id.sys_state == WS_SYS_OK && g_id.body_code == 38117u &&
                       ws_streq(g_id.system_version, "38117_03.2026041003"));
    parse("38115_03.2021040601\r\nsecond line\n", 0);
    chk("sys_crlf_second_line_ignored", g_id.sys_state == WS_SYS_OK && g_id.body_code == 38115u &&
                                        ws_streq(g_id.system_version, "38115_03.2021040601"));
    parse(0, 0);
    chk("sys_missing", g_id.sys_state == WS_SYS_MISSING && g_id.body_code == 0u &&
                       g_id.system_version[0] == 0 && g_id.name[0] == 0);
    parse("", 0);
    chk("sys_empty_file", g_id.sys_state == WS_SYS_ODD && g_id.body_code == 0u && g_id.sys_len == 0u);
    parse("\n38111_03.2019052701", 0);
    chk("sys_leading_blank_line", g_id.sys_state == WS_SYS_ODD && g_id.body_code == 0u);
    parse("garbage", 0);
    chk("sys_garbage", g_id.sys_state == WS_SYS_ODD && g_id.body_code == 0u && g_id.system_version[0] == 0);
    parse("_03.2019052701", 0);
    chk("sys_no_digits", g_id.sys_state == WS_SYS_ODD && g_id.body_code == 0u);
    parse("38111", 0);
    chk("sys_no_underscore", g_id.sys_state == WS_SYS_ODD && g_id.body_code == 0u);
    parse("00000_03.2019052701", 0);
    chk("sys_code_zero", g_id.sys_state == WS_SYS_ODD && g_id.body_code == 0u);
    parse("12345678_03.2019", 0);
    chk("sys_eight_digits", g_id.sys_state == WS_SYS_ODD && g_id.body_code == 0u);
    /* The body code keeps the mod's rule (digits then '_'), the line is not shown. */
    parse("38111_", 0);
    chk("sys_nothing_after_underscore", g_id.sys_state == WS_SYS_ODD && g_id.body_code == 38111u &&
                                        g_id.system_version[0] == 0);
    parse("38111_03.2019052701 extra", 0);
    chk("sys_space_not_shown", g_id.sys_state == WS_SYS_ODD && g_id.body_code == 38111u &&
                               g_id.system_version[0] == 0 && g_id.sys_len == 25u);
    parse("38111_03\"},\"x\":\"", 0);
    chk("sys_quote_not_shown", g_id.sys_state == WS_SYS_ODD && g_id.system_version[0] == 0);
    parse("38111_03.20190527011234567", 0);
    chk("sys_too_long_not_shown", g_id.sys_state == WS_SYS_ODD && g_id.body_code == 38111u &&
                                  g_id.system_version[0] == 0);
    parse("\xff\xfe" "38111_03.2019052701", 0);
    chk("sys_binary_prefix", g_id.sys_state == WS_SYS_ODD && g_id.body_code == 0u);
    /* The given length bounds the read, and a NUL ends the line. */
    ws_identity_parse(&g_id, "38111_03.2019052701", 5u, 0, 0);
    chk("sys_length_bound", g_id.sys_state == WS_SYS_ODD && g_id.body_code == 0u && g_id.sys_len == 5u);
    ws_identity_parse(&g_id, "38111_03\0junk", 13u, 0, 0);
    chk("sys_nul_ends_line", g_id.sys_state == WS_SYS_OK && ws_streq(g_id.system_version, "38111_03"));
    {
        /* Every byte after "38111_0": kept exactly for letters, digits, '.',
         * '_' and '-' (the set /status and the log may hold). */
        char b[9];
        uint32_t c, ok = 1;
        b[0] = '3'; b[1] = '8'; b[2] = '1'; b[3] = '1'; b[4] = '1'; b[5] = '_'; b[6] = '0';
        for (c = 1; c < 256u; c++) {
            int word = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                       c == '.' || c == '_' || c == '-';
            int line_end = c == '\n' || c == '\r';
            b[7] = (char)c;
            b[8] = 0;
            ws_identity_parse(&g_id, b, 8u, 0, 0);
            if (line_end) {
                if (g_id.sys_state != WS_SYS_OK || g_id.sys_len != 7u) ok = 0;
            } else if ((g_id.sys_state == WS_SYS_OK) != word || (word && g_id.system_version[7] != (char)c)) {
                ok = 0;
            }
        }
        chk("sys_every_byte_classified", ok);
    }
}

/* ---------------------------------------------------------- /proc/version */

static void run_kver_checks(void) {
    parse("38111_03.2019052701", BANNER_8257);
    chk("kver_8257", ws_streq(g_id.build, "8.2.5.7") && g_id.build_src == WS_BUILD_KERNEL && g_id.build_why == 0u);
    parse("38111_06.2021081003", BANNER_8260);
    chk("kver_8260", ws_streq(g_id.build, "8.2.6.0") && g_id.build_src == WS_BUILD_KERNEL);
    parse(0, 0);
    chk("kver_unreadable", g_id.build[0] == 0 && g_id.build_src == WS_BUILD_NONE &&
                           g_id.build_why == WS_KVER_UNREADABLE);
    /* The 23 characters the mod keeps for "fw" stop before the build. */
    parse(0, "Linux version 3.0.27_nl");
    chk("kver_23_chars_no_tag", g_id.build[0] == 0 && g_id.build_why == WS_KVER_NO_TAG);
    parse(0, "Linux version 3.0.27 #1 SMP\n");
    chk("kver_no_tag", g_id.build[0] == 0 && g_id.build_why == WS_KVER_NO_TAG);
    /* Cut inside the build: never "8.2.5" for 8.2.5.7. */
    parse(0, "Linux version 3.0.27 (gcc (20170415 (Sony CE Linux 8.2.5");
    chk("kver_cut_in_build", g_id.build[0] == 0 && g_id.build_why == WS_KVER_CUT);
    parse(0, "Linux version 3.0.27 (gcc (20170415 (Sony CE Linux ");
    chk("kver_cut_after_tag", g_id.build[0] == 0 && g_id.build_why == WS_KVER_CUT);
    {
        const char *b = BANNER_8257;
        uint32_t at = 0;
        while (b[at] && !ws_strneq(b + at, "8.2.5.7)", 8)) at++;
        ws_identity_parse(&g_id, 0, 0, b, at + 7u);   /* ends right after "8.2.5.7" */
        chk("kver_length_bound_cut", g_id.build[0] == 0 && g_id.build_why == WS_KVER_CUT);
        ws_identity_parse(&g_id, 0, 0, b, at + 8u);   /* ")" read too */
        chk("kver_length_bound_whole", ws_streq(g_id.build, "8.2.5.7"));
    }
    parse(0, "(Sony CE Linux 8.2.5.7a)");
    chk("kver_letter_after", g_id.build[0] == 0 && g_id.build_why == WS_KVER_CUT);
    parse(0, "(Sony CE Linux 8..2)");
    chk("kver_double_dot", g_id.build[0] == 0 && g_id.build_why == WS_KVER_CUT);
    parse(0, "(Sony CE Linux .8.2)");
    chk("kver_leading_dot", g_id.build[0] == 0 && g_id.build_why == WS_KVER_CUT);
    parse(0, "(Sony CE Linux 8.2.)");
    chk("kver_trailing_dot", g_id.build[0] == 0 && g_id.build_why == WS_KVER_CUT);
    parse(0, "(Sony CE Linux 8)");
    chk("kver_one_part", g_id.build[0] == 0 && g_id.build_why == WS_KVER_CUT);
    parse(0, "(Sony CE Linux 8.2.5.7.1)");
    chk("kver_five_parts", g_id.build[0] == 0 && g_id.build_why == WS_KVER_CUT);
    parse(0, "(Sony CE Linux 8.2.5555.7)");
    chk("kver_four_digit_part", g_id.build[0] == 0 && g_id.build_why == WS_KVER_CUT);
    parse(0, "(Sony CE Linux 255.255.255.255)");
    chk("kver_widest", ws_streq(g_id.build, "255.255.255.255"));
    parse(0, "(Sony CE Linux 14.0.1.0) ");
    chk("kver_two_digit_part", ws_streq(g_id.build, "14.0.1.0"));
    parse(0, "gcc (Sony CE Linux 8.2.6.0) kernel (Sony CE Linux 8.2.6.0)");
    chk("kver_two_tags_agree", ws_streq(g_id.build, "8.2.6.0") && g_id.build_why == 0u);
    parse(0, "gcc (Sony CE Linux 8.2.5.7) kernel (Sony CE Linux 8.2.6.0)");
    chk("kver_two_tags_conflict", g_id.build[0] == 0 && g_id.build_why == WS_KVER_CONFLICT);
    ws_identity_parse(&g_id, 0, 0, "Linux\0(Sony CE Linux 8.2.5.7)", 30u);
    chk("kver_nul_ends_text", g_id.build[0] == 0 && g_id.build_why == WS_KVER_NO_TAG);

    /* No build in the banner: a listed firmware's exact /version.txt names it. */
    parse("38111_03.2019052701", 0);
    chk("kver_fallback_listed_sysver", ws_streq(g_id.build, "8.2.5.7") && g_id.build_src == WS_BUILD_SYSVER &&
                                       g_id.build_why == WS_KVER_UNREADABLE);
    parse("38111_03.2019052701", "Linux version 3.0.27_nl");
    chk("kver_fallback_after_cut", ws_streq(g_id.build, "8.2.5.7") && g_id.build_src == WS_BUILD_SYSVER);
    parse("39119_05.2021111501", 0);
    chk("kver_no_fallback_unlisted", g_id.build[0] == 0 && g_id.build_src == WS_BUILD_NONE &&
                                     g_id.body_code == 39119u);
    parse("38115_03.2019052701", 0);    /* a listed date under another body code */
    chk("kver_no_fallback_other_body", g_id.build[0] == 0 && g_id.build_src == WS_BUILD_NONE);
    parse("38111_03.2019052701", "(Sony CE Linux 8.2.5.7) (Sony CE Linux 8.2.6.0)");
    chk("kver_no_fallback_on_conflict", g_id.build[0] == 0 && g_id.build_src == WS_BUILD_NONE);
    /* The banner wins over /version.txt: the build is what the kernel says. */
    parse("38111_03.2019052701", BANNER_8260);
    chk("kver_banner_wins", ws_streq(g_id.build, "8.2.6.0") && g_id.build_src == WS_BUILD_KERNEL);
}

/* ---------------------------------------------------------- the decision table */

#define ALL (WS_RES_FSYS | WS_RES_CAPTURE | WS_RES_SUSPEND | WS_RES_PIN | WS_RES_RADIO)

static int is(const ws_trust_decision *d, uint32_t mode, uint32_t reason, uint32_t on,
              uint32_t cap, uint32_t sus, uint32_t watch) {
    return d->mode == mode && d->reason == reason && d->on_allowed == on && d->capture_hook == cap &&
           d->suspend_hook == sus && d->card_watcher == watch;
}

static void run_decision_checks(void) {
    ws_trust_decision d;
    uint32_t t, a, r;
    uint32_t i1 = 1, i2 = 1, i3 = 1, i4 = 1, i5 = 1, i6 = 1, i7 = 1, i8 = 1, i9 = 1, i10 = 1;

    /* Every row of the table, as the header and the README state it. */
    ws_trust_mode(&d, WS_TRUST_UNKNOWN, 0, ALL);
    chk("decide_unknown_dry_run", is(&d, WS_MODE_DRY_RUN, WS_WHY_DRY_RUN, 0, 0, 0, 0) &&
                                  d.trust == WS_TRUST_UNKNOWN);
    ws_trust_mode(&d, WS_TRUST_UNKNOWN, 0, 0);
    chk("decide_unknown_dry_run_nothing_resolved", is(&d, WS_MODE_DRY_RUN, WS_WHY_DRY_RUN, 0, 0, 0, 0));
    ws_trust_mode(&d, WS_TRUST_UNKNOWN, 2u, ALL);
    chk("decide_unknown_allow_2_is_dry_run", is(&d, WS_MODE_DRY_RUN, WS_WHY_DRY_RUN, 0, 0, 0, 0));
    ws_trust_mode(&d, WS_TRUST_UNKNOWN, 1u, ALL);
    chk("decide_unknown_allowed_watcher", is(&d, WS_MODE_WATCHER, WS_WHY_ALLOW_UNTESTED, 1, 0, 0, 1));
    ws_trust_mode(&d, WS_TRUST_UNKNOWN, 1u, WS_RES_NEEDED);
    chk("decide_unknown_allowed_needed_only", is(&d, WS_MODE_WATCHER, WS_WHY_ALLOW_UNTESTED, 1, 0, 0, 1));
    ws_trust_mode(&d, WS_TRUST_UNKNOWN, 1u, ALL & ~WS_RES_FSYS);
    chk("decide_unknown_allowed_no_fsys", is(&d, WS_MODE_REFUSED, WS_WHY_FSYS, 0, 0, 0, 0));
    ws_trust_mode(&d, WS_TRUST_UNKNOWN, 1u, ALL & ~WS_RES_PIN);
    chk("decide_unknown_allowed_no_pin", is(&d, WS_MODE_REFUSED, WS_WHY_PIN, 0, 0, 0, 0));
    ws_trust_mode(&d, WS_TRUST_UNKNOWN, 1u, ALL & ~WS_RES_RADIO);
    chk("decide_unknown_allowed_no_radio", is(&d, WS_MODE_REFUSED, WS_WHY_RADIO, 0, 0, 0, 0));
    ws_trust_mode(&d, WS_TRUST_OFFLINE, 0, ALL);
    chk("decide_offline_hooks", is(&d, WS_MODE_HOOKS, WS_WHY_NONE, 1, 1, 1, 0) && d.trust == WS_TRUST_OFFLINE);
    ws_trust_mode(&d, WS_TRUST_OFFLINE, 0, ALL & ~WS_RES_SUSPEND);
    chk("decide_offline_no_suspend", is(&d, WS_MODE_HOOKS, WS_WHY_NO_SUSPEND_HOOK, 1, 1, 0, 0));
    ws_trust_mode(&d, WS_TRUST_OFFLINE, 0, ALL & ~WS_RES_CAPTURE);
    chk("decide_offline_no_capture_watcher", is(&d, WS_MODE_WATCHER, WS_WHY_NO_CAPTURE_HOOK, 1, 0, 1, 1));
    ws_trust_mode(&d, WS_TRUST_OFFLINE, 0, WS_RES_NEEDED);
    chk("decide_offline_needed_only", is(&d, WS_MODE_WATCHER, WS_WHY_NO_CAPTURE_HOOK, 1, 0, 0, 1));
    ws_trust_mode(&d, WS_TRUST_OFFLINE, 0, ALL & ~WS_RES_FSYS);
    chk("decide_offline_no_fsys", is(&d, WS_MODE_REFUSED, WS_WHY_FSYS, 0, 0, 0, 0));
    ws_trust_mode(&d, WS_TRUST_OFFLINE, 0, ALL & ~WS_RES_PIN);
    chk("decide_offline_no_pin", is(&d, WS_MODE_REFUSED, WS_WHY_PIN, 0, 0, 0, 0));
    ws_trust_mode(&d, WS_TRUST_OFFLINE, 0, ALL & ~WS_RES_RADIO);
    chk("decide_offline_no_radio", is(&d, WS_MODE_REFUSED, WS_WHY_RADIO, 0, 0, 0, 0));
    ws_trust_mode(&d, WS_TRUST_OFFLINE, 0, WS_RES_CAPTURE | WS_RES_SUSPEND);
    chk("decide_refusal_order_fsys_first", is(&d, WS_MODE_REFUSED, WS_WHY_FSYS, 0, 0, 0, 0));
    ws_trust_mode(&d, WS_TRUST_OFFLINE, 0, WS_RES_FSYS | WS_RES_RADIO);
    chk("decide_refusal_order_pin_before_radio", is(&d, WS_MODE_REFUSED, WS_WHY_PIN, 0, 0, 0, 0));
    ws_trust_mode(&d, WS_TRUST_CAMERA, 0, ALL);
    chk("decide_camera_hooks", is(&d, WS_MODE_HOOKS, WS_WHY_NONE, 1, 1, 1, 0) && d.trust == WS_TRUST_CAMERA);
    ws_trust_mode(&d, WS_TRUST_CAMERA, 0, ALL & ~WS_RES_CAPTURE);
    chk("decide_camera_no_capture_watcher", is(&d, WS_MODE_WATCHER, WS_WHY_NO_CAPTURE_HOOK, 1, 0, 1, 1));
    ws_trust_mode(&d, WS_TRUST_CAMERA, 1u, ALL);
    chk("decide_trusted_ignores_allow", is(&d, WS_MODE_HOOKS, WS_WHY_NONE, 1, 1, 1, 0));
    ws_trust_mode(&d, 7u, 0, ALL);
    chk("decide_bad_level_is_unknown", d.trust == WS_TRUST_UNKNOWN && d.mode == WS_MODE_DRY_RUN);

    /* Every input against the rules that make the table safe. */
    for (t = 0; t < 4u; t++) {
        uint32_t level = t < 3u ? t : 7u;
        int trusted = level == WS_TRUST_CAMERA || level == WS_TRUST_OFFLINE;
        for (a = 0; a < 3u; a++) {
            for (r = 0; r < 32u; r++) {
                int needed = (r & WS_RES_NEEDED) == WS_RES_NEEDED;
                ws_trust_mode(&d, level, a, r);
                /* 1: an unknown pair without allow_untested=1 is a dry run, nothing allowed. */
                if (!trusted && a != 1u && !is(&d, WS_MODE_DRY_RUN, WS_WHY_DRY_RUN, 0, 0, 0, 0)) i1 = 0;
                /* 2: ON only with Fsys, the pin and a radio file. */
                if (d.on_allowed && !needed) i2 = 0;
                /* 3: no ON, no writes and no watcher. */
                if (!d.on_allowed && (d.capture_hook || d.suspend_hook || d.card_watcher)) i3 = 0;
                /* 4, 5: code patch and GOT write only on a trusted pair, only resolved. */
                if (d.capture_hook && !(trusted && (r & WS_RES_CAPTURE))) i4 = 0;
                if (d.suspend_hook && !(trusted && (r & WS_RES_SUSPEND) && d.on_allowed)) i5 = 0;
                /* 6: once ON, exactly one way to see new photos. */
                if (d.on_allowed && d.card_watcher == d.capture_hook) i6 = 0;
                /* 7: a trusted pair with what ON needs always starts (no regression). */
                if (trusted && needed && !d.on_allowed) i7 = 0;
                /* 8: the mode says what the flags say. */
                if ((d.mode == WS_MODE_HOOKS) != (d.capture_hook == 1u) ||
                    (d.mode == WS_MODE_WATCHER) != (d.card_watcher == 1u) ||
                    (d.mode == WS_MODE_REFUSED) != (!d.on_allowed && d.mode != WS_MODE_DRY_RUN)) i8 = 0;
                /* 9: a reason exactly when ON is refused or degraded. */
                if ((d.reason == WS_WHY_NONE) != (d.mode == WS_MODE_HOOKS && d.suspend_hook)) i9 = 0;
                /* 10: the level reported is the one given, or unknown. */
                if (d.trust != (trusted ? level : WS_TRUST_UNKNOWN)) i10 = 0;
            }
        }
    }
    chk("sweep_unknown_not_allowed_is_dry_run", i1);
    chk("sweep_on_needs_fsys_pin_radio", i2);
    chk("sweep_refused_writes_nothing", i3);
    chk("sweep_code_patch_only_trusted_resolved", i4);
    chk("sweep_got_write_only_trusted_resolved", i5);
    chk("sweep_one_capture_path", i6);
    chk("sweep_trusted_never_regresses", i7);
    chk("sweep_mode_matches_flags", i8);
    chk("sweep_reason_iff_degraded", i9);
    chk("sweep_level_reported", i10);

    /* From the identity read at ON. */
    parse("38111_03.2019052701", BANNER_8257);
    ws_trust_decide(&d, &g_id, 0, ALL);
    chk("decide_id_6400_8257", d.trust == WS_TRUST_CAMERA && d.mode == WS_MODE_HOOKS);
    parse("38115_03.2021040601", BANNER_8260);
    ws_trust_decide(&d, &g_id, 0, ALL);
    chk("decide_id_6100_is_6100", d.trust == WS_TRUST_OFFLINE && ws_streq(g_id.name, "ILCE-6100"));
    parse("39119_05.2021111501", BANNER_8260);
    ws_trust_decide(&d, &g_id, 0, ALL);
    chk("decide_id_7c_dry_run", d.trust == WS_TRUST_UNKNOWN && d.mode == WS_MODE_DRY_RUN);
    ws_trust_decide(&d, &g_id, 1u, ALL);
    chk("decide_id_7c_allowed_watcher", d.mode == WS_MODE_WATCHER && !d.capture_hook && !d.suspend_hook);
    parse("39119_08.2026013101", BANNER_8276);
    ws_trust_decide(&d, &g_id, 0, ALL);
    chk("decide_id_7c_203_hooks", d.trust == WS_TRUST_OFFLINE && d.mode == WS_MODE_HOOKS &&
                                  d.on_allowed && d.capture_hook && d.suspend_hook && !d.card_watcher &&
                                  ws_streq(g_id.name, "ILCE-7C"));
    ws_trust_decide(&d, &g_id, 0, WS_RES_NEEDED);
    chk("decide_id_7c_203_needed_watcher", d.trust == WS_TRUST_OFFLINE && d.mode == WS_MODE_WATCHER &&
                                           d.on_allowed && !d.capture_hook && !d.suspend_hook && d.card_watcher);
    parse(0, BANNER_8257);
    ws_trust_decide(&d, &g_id, 0, ALL);
    chk("decide_id_no_version_txt_dry_run", d.trust == WS_TRUST_UNKNOWN && d.mode == WS_MODE_DRY_RUN);
    parse("38117_03.2026041003", 0);
    ws_trust_decide(&d, &g_id, 0, ALL);
    chk("decide_id_6400a_from_sysver", d.trust == WS_TRUST_OFFLINE && d.mode == WS_MODE_HOOKS);

    chk("names_trust", ws_streq(ws_trust_name(WS_TRUST_CAMERA), "camera") &&
                       ws_streq(ws_trust_name(WS_TRUST_OFFLINE), "offline") &&
                       ws_streq(ws_trust_name(WS_TRUST_UNKNOWN), "unknown") &&
                       ws_streq(ws_trust_name(9u), "unknown"));
    chk("names_mode", ws_streq(ws_mode_name(WS_MODE_HOOKS), "hooks") &&
                      ws_streq(ws_mode_name(WS_MODE_WATCHER), "watcher") &&
                      ws_streq(ws_mode_name(WS_MODE_DRY_RUN), "dry_run") &&
                      ws_streq(ws_mode_name(WS_MODE_REFUSED), "refused") &&
                      ws_streq(ws_mode_name(9u), "refused"));
    chk("names_reason", ws_reason_name(WS_WHY_NONE)[0] == 0 &&
                        ws_streq(ws_reason_name(WS_WHY_DRY_RUN), "dry_run") &&
                        ws_streq(ws_reason_name(WS_WHY_ALLOW_UNTESTED), "allow_untested") &&
                        ws_streq(ws_reason_name(WS_WHY_NO_CAPTURE_HOOK), "no_capture_hook") &&
                        ws_streq(ws_reason_name(WS_WHY_NO_SUSPEND_HOOK), "no_suspend_hook") &&
                        ws_streq(ws_reason_name(WS_WHY_FSYS), "fsys_unresolved") &&
                        ws_streq(ws_reason_name(WS_WHY_PIN), "pin_unresolved") &&
                        ws_streq(ws_reason_name(WS_WHY_RADIO), "radio_missing") &&
                        ws_reason_name(99u)[0] == 0);
}

/* ---------------------------------------------------------- the ON log */

#define LOG_MAX 12u
static struct { char msg[64]; uint32_t value; } g_log[LOG_MAX];
static uint32_t g_log_n;

static void log_reset(void) {
    ws_memset(g_log, 0, sizeof(g_log));
    g_log_n = 0;
}

static void log_cb(void *ctx, const char *msg, uint32_t value) {
    uint32_t i = 0;
    (void)ctx;
    if (g_log_n >= LOG_MAX) return;
    while (msg[i] && i + 1u < sizeof(g_log[0].msg)) { g_log[g_log_n].msg[i] = msg[i]; i++; }
    g_log[g_log_n].value = value;
    g_log_n++;
}

static int line(uint32_t i, const char *msg, uint32_t value) {
    return i < g_log_n && ws_streq(g_log[i].msg, msg) && g_log[i].value == value;
}

/* Every logged message: word characters only, and short enough for the
 * RAM ring (/log keeps WS_LOG_MSG - 1 characters). */
static int log_clean(void) {
    uint32_t i, k;
    for (i = 0; i < g_log_n; i++) {
        const char *m = g_log[i].msg;
        if (ws_strlen(m) + 1u > WS_LOG_MSG) return 0;
        for (k = 0; m[k]; k++) {
            char c = m[k];
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
                  c == '.' || c == '_' || c == '-')) return 0;
        }
    }
    return 1;
}

static void run_log_checks(void) {
    ws_trust_decision d;
    uint32_t i, all_fit = 1;

    /* An unknown body, the default: the dry-run report. */
    parse("39119_05.2021111501", BANNER_8260);
    ws_trust_decide(&d, &g_id, 0, ALL);
    log_reset();
    ws_trust_log(&g_id, &d, 0, ALL, log_cb, 0);
    chk("log_dry_run_lines", g_log_n == 5u && line(0, "sys_39119_05.2021111501", 39119u) &&
                             line(1, "resolved", ALL) && line(2, "allow_untested", 0) &&
                             line(3, "unknown_dry_run_8.2.6.0", 39119u) && line(4, "why_dry_run", ALL));
    chk("log_dry_run_clean", log_clean());

    /* A listed pair with everything resolved: no reason line. */
    parse("38111_06.2021081003", BANNER_8260);
    ws_trust_decide(&d, &g_id, 0, ALL);
    log_reset();
    ws_trust_log(&g_id, &d, 0, ALL, log_cb, 0);
    chk("log_offline_hooks_lines", g_log_n == 4u && line(0, "sys_38111_06.2021081003", 38111u) &&
                                   line(3, "offline_hooks_8.2.6.0", 38111u));

    /* allow_untested=1 on an unknown body. */
    parse("30110_05.2025031501", BANNER_8276);
    ws_trust_decide(&d, &g_id, 1u, WS_RES_NEEDED);
    log_reset();
    ws_trust_log(&g_id, &d, 1u, WS_RES_NEEDED, log_cb, 0);
    chk("log_watcher_lines", g_log_n == 5u && line(2, "allow_untested", 1u) &&
                             line(3, "unknown_watcher_8.2.7.6", 30110u) &&
                             line(4, "why_allow_untested", WS_RES_NEEDED));

    /* Nothing readable. */
    parse(0, 0);
    ws_trust_decide(&d, &g_id, 0, 0);
    log_reset();
    ws_trust_log(&g_id, &d, 0, 0, log_cb, 0);
    chk("log_nothing_readable", g_log_n == 6u && line(0, "sys_missing", 0) &&
                                line(1, "os_build_unknown", WS_KVER_UNREADABLE) &&
                                line(4, "unknown_dry_run_none", 0) && line(5, "why_dry_run", 0));

    /* An odd /version.txt: its length, none of its bytes. */
    parse("38111_03\"},\"x\":\"", BANNER_8257);
    ws_trust_decide(&d, &g_id, 0, ALL);
    log_reset();
    ws_trust_log(&g_id, &d, 0, ALL, log_cb, 0);
    chk("log_odd_sysver_length_only", line(0, "sys_odd", 16u) && line(3, "camera_hooks_8.2.5.7", 38111u) &&
                                      log_clean());

    /* The build from /version.txt is said so. */
    parse("38117_03.2026041003", "Linux version 3.0.27_nl");
    ws_trust_decide(&d, &g_id, 0, ALL);
    log_reset();
    ws_trust_log(&g_id, &d, 0, ALL, log_cb, 0);
    chk("log_build_from_sys", line(1, "os_build_from_sys", WS_KVER_NO_TAG) &&
                              line(4, "offline_hooks_8.2.7.6", 38117u));

    /* A refusal names its reason. */
    parse("38117_03.2026041003", BANNER_8276);
    ws_trust_decide(&d, &g_id, 0, ALL & ~WS_RES_PIN);
    log_reset();
    ws_trust_log(&g_id, &d, 0, ALL & ~WS_RES_PIN, log_cb, 0);
    chk("log_refused_reason", line(3, "offline_refused_8.2.7.6", 38117u) &&
                              line(4, "why_pin_unresolved", ALL & ~WS_RES_PIN));

    /* Each listed firmware's lines fit the RAM ring whole, in every mode. */
    for (i = 0; ws_trust_row(i, 0, 0, 0); i++) {
        uint32_t code = 0, r;
        const char *build = 0, *sysver = 0;
        (void)ws_trust_row(i, &code, &build, &sysver);
        for (r = 0; r < 32u; r++) {
            ws_identity_parse(&g_id, sysver, ws_strlen(sysver), 0, 0);
            ws_trust_decide(&d, &g_id, 0, r);
            log_reset();
            ws_trust_log(&g_id, &d, 0, r, log_cb, 0);
            if (!log_clean()) all_fit = 0;
        }
    }
    {
        static const char *const unlisted[] = { "39119_05.2021111501", "30110_05.2025031501",
                                                "32001_06.2025052401" };
        uint32_t a, r;
        for (i = 0; i < 3u; i++) {
            for (a = 0; a < 2u; a++) {
                for (r = 0; r < 32u; r++) {
                    parse(unlisted[i], BANNER_8276);
                    ws_trust_decide(&d, &g_id, a, r);
                    log_reset();
                    ws_trust_log(&g_id, &d, a, r, log_cb, 0);
                    if (!log_clean()) all_fit = 0;
                }
            }
        }
    }
    chk("log_lines_fit_ring", all_fit);
    log_reset();
    ws_trust_log(&g_id, &d, 0, 0, 0, 0);
    chk("log_without_logger", g_log_n == 0u);
}

/* ---------------------------------------------------------- /status */

static ws_server g_srv;
static struct { const char *req; uint32_t pos; char resp[4096]; uint32_t len; } g_conn;

static int fc_recv(void *ctx, void *buf, uint32_t len) {
    uint32_t n = ws_strlen(g_conn.req) - g_conn.pos, i;
    (void)ctx;
    if (n > len) n = len;
    for (i = 0; i < n; i++) ((char *)buf)[i] = g_conn.req[g_conn.pos + i];
    g_conn.pos += n;
    return (int)n;
}

static int fc_send(void *ctx, const void *buf, uint32_t len) {
    uint32_t i;
    (void)ctx;
    for (i = 0; i < len && g_conn.len + 1u < sizeof(g_conn.resp); i++) g_conn.resp[g_conn.len++] = ((const char *)buf)[i];
    g_conn.resp[g_conn.len] = 0;
    return i == len ? 0 : -1;
}

static int fc_wait(void *ctx, uint32_t ms) { (void)ctx; (void)ms; return 1; }
static uint32_t fake_now(void *ctx) { (void)ctx; return 1000u; }

static int serve_status(void) {
    ws_conn k;
    ws_memset(&g_conn, 0, sizeof(g_conn));
    g_conn.req = "GET /status HTTP/1.1\r\n\r\n";
    k.ctx = 0; k.recv = fc_recv; k.send = fc_send; k.wait = fc_wait; k.idle = 0; k.gone = 0;
    return ws_http_serve(&g_srv, &k);
}

static void run_status_checks(void) {
    ws_config cfg;
    ws_fs_ops fs;
    ws_platform plat;
    ws_trust_decision d;
    static uint8_t io[64];
    ws_memset(&cfg, 0, sizeof(cfg));
    ws_memset(&fs, 0, sizeof(fs));
    ws_memset(&plat, 0, sizeof(plat));
    plat.now_ms = fake_now;
    ws_init(&g_srv, &cfg, &fs, &plat, io, sizeof(io));

    chk("status_before_fill_empty", serve_status() == 0 &&
        contains(g_conn.resp, "\"body_code\":0,\"body_name\":\"\",\"system_version\":\"\",\"os_build\":\"\","
                              "\"trust\":\"\",\"mode\":\"\",\"mode_reason\":\"\",\"allow_untested\":0,"));

    parse("38117_03.2026041003", BANNER_8276);
    ws_trust_decide(&d, &g_id, 0, ALL);
    ws_trust_status_fill(&g_srv.ident, &g_id, &d, 0);
    chk("status_offline_hooks", serve_status() == 0 &&
        contains(g_conn.resp, "\"body_code\":38117,\"body_name\":\"ILCE-6400A\","
                              "\"system_version\":\"38117_03.2026041003\",\"os_build\":\"8.2.7.6\","
                              "\"trust\":\"offline\",\"mode\":\"hooks\",\"mode_reason\":\"\","
                              "\"allow_untested\":0,"));

    parse("39119_05.2021111501", BANNER_8260);
    ws_trust_decide(&d, &g_id, 1u, WS_RES_NEEDED | WS_RES_SUSPEND);
    ws_trust_status_fill(&g_srv.ident, &g_id, &d, 1u);
    chk("status_unknown_watcher", serve_status() == 0 &&
        contains(g_conn.resp, "\"body_code\":39119,\"body_name\":\"ILCE-7C\","
                              "\"system_version\":\"39119_05.2021111501\",\"os_build\":\"8.2.6.0\","
                              "\"trust\":\"unknown\",\"mode\":\"watcher\",\"mode_reason\":\"allow_untested\","
                              "\"allow_untested\":1,"));

    ws_trust_decide(&d, &g_id, 0, ALL);
    ws_trust_status_fill(&g_srv.ident, &g_id, &d, 2u);
    chk("status_dry_run_reason", serve_status() == 0 &&
        contains(g_conn.resp, "\"mode\":\"dry_run\",\"mode_reason\":\"dry_run\",\"allow_untested\":0,"));

    parse("39119_08.2026013101", BANNER_8276);
    ws_trust_decide(&d, &g_id, 0, ALL);
    ws_trust_status_fill(&g_srv.ident, &g_id, &d, 0);
    chk("status_7c_203_offline_hooks", serve_status() == 0 &&
        contains(g_conn.resp, "\"body_code\":39119,\"body_name\":\"ILCE-7C\","
                              "\"system_version\":\"39119_08.2026013101\",\"os_build\":\"8.2.7.6\","
                              "\"trust\":\"offline\",\"mode\":\"hooks\",\"mode_reason\":\"\","
                              "\"allow_untested\":0,"));

    parse("38111_03\"},\"x\":\"", "(Sony CE Linux 8.2.5.7)");
    ws_trust_decide(&d, &g_id, 0, ALL);
    ws_trust_status_fill(&g_srv.ident, &g_id, &d, 0);
    chk("status_odd_sysver_not_echoed", serve_status() == 0 && !contains(g_conn.resp, "\"x\"") &&
        contains(g_conn.resp, "\"body_code\":38111,\"body_name\":\"ILCE-6400\",\"system_version\":\"\","));
}

/* BLE provisioning: ble_prov=1 and a pair validated on a real camera, both. */
static void run_ble_checks(void) {
    ws_config c;
    chk("ble_off_by_default", ws_ble_prov_allowed(0u, WS_TRUST_CAMERA) == 0u);
    chk("ble_on_camera_pair", ws_ble_prov_allowed(1u, WS_TRUST_CAMERA) == 1u);
    chk("ble_refused_offline_pair", ws_ble_prov_allowed(1u, WS_TRUST_OFFLINE) == 0u);
    chk("ble_refused_unknown_pair", ws_ble_prov_allowed(1u, WS_TRUST_UNKNOWN) == 0u);
    chk("ble_refused_odd_value", ws_ble_prov_allowed(2u, WS_TRUST_CAMERA) == 0u);
    chk("ble_6400_8257_is_the_camera_pair",
        ws_ble_prov_allowed(1u, ws_trust_lookup(38111u, "8.2.5.7")) == 1u &&
        ws_ble_prov_allowed(1u, ws_trust_lookup(38111u, "8.2.6.0")) == 0u);
    /* wifisync.cfg: absent = off; only "1" or "0" changes it. */
    ws_memset(&c, 0, sizeof(c));
    (void)ws_parse_cfg(&c, "channel=40\n");
    chk("cfg_ble_prov_default_off", c.ble_prov == 0u);
    (void)ws_parse_cfg(&c, "ble_prov=1\n");
    chk("cfg_ble_prov_set", c.ble_prov == 1u);
    (void)ws_parse_cfg(&c, "ble_prov=yes\n#ble_prov=0\n");
    chk("cfg_ble_prov_garbage_keeps_value", c.ble_prov == 1u);
    (void)ws_parse_cfg(&c, "ble_prov=0\n");
    chk("cfg_ble_prov_cleared", c.ble_prov == 0u);
}

int ws_run_trust_checks(void);

int ws_run_trust_checks(void) {
    g_trust_check_count = 0;
    g_trust_check_fail = 0;
    run_table_checks();
    run_sysver_checks();
    run_kver_checks();
    run_decision_checks();
    run_log_checks();
    run_status_checks();
    run_ble_checks();
    return (int)g_trust_check_fail;
}
