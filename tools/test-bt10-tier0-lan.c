/* ASan + UBSan unit test directly exercising the real production
 * bt10_init_tier0_net() implementation in asuswrt/release/src/router/rc/lan.c.
 *
 * Build & run:
 *   cc -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer \
 *      -Wall -Wextra -Werror tools/test-bt10-tier0-lan.c -o /tmp/test_lan && /tmp/test_lan
 */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

static char g_root[192];
static char g_lock_path[256];
static char g_sys_mod[256];
static char g_avail_cc[256];
static char g_cur_cc[256];

static int g_modprobe_rc[3];
static int g_insmod_rc[3];
static int g_modprobe_calls[3];
static int g_insmod_calls[3];
static int g_log_count;
static char g_last_log[256];

static int g_inject_open_eintr;
static int g_inject_flock_ex_eintr;
static int g_inject_flock_un_eintr;
static int g_inject_flock_fail;
static int g_inject_read_eintr;
static int g_inject_write_eintr;
static int g_inject_cc_write_fail;
static int g_inject_cc_readback_mismatch;
static int g_open_lock_flags;
static int g_cc_write_count;
static int g_flock_ex_count;
static int g_flock_un_count;

static int mod_idx(const char *name)
{
	if (strcmp(name, "tcp_bbr3") == 0)
		return 0;
	if (strcmp(name, "tcp_roccet") == 0)
		return 1;
	if (strcmp(name, "sch_cake") == 0)
		return 2;
	return -1;
}

static int path_mod_idx(const char *path)
{
	if (strstr(path, "tcp_bbr3.ko"))
		return 0;
	if (strstr(path, "tcp_roccet.ko"))
		return 1;
	if (strstr(path, "sch_cake.ko"))
		return 2;
	return -1;
}

static void mock_logmessage(const char *tag, const char *fmt, ...)
{
	va_list ap;
	char msg[192];

	va_start(ap, fmt);
	vsnprintf(msg, sizeof(msg), fmt, ap);
	va_end(ap);
	snprintf(g_last_log, sizeof(g_last_log), "%s: %s", tag, msg);
	g_log_count++;
}

static int mock_modprobe(const char *name)
{
	int idx = mod_idx(name);
	assert(idx >= 0);
	g_modprobe_calls[idx]++;
	return g_modprobe_rc[idx];
}

static int mock_insmod(const char *path)
{
	int idx = path_mod_idx(path);
	assert(idx >= 0);
	g_insmod_calls[idx]++;
	return g_insmod_rc[idx];
}

static int mock_open(const char *path, int flags, ...)
{
	mode_t mode = 0;

	if (flags & O_CREAT) {
		va_list ap;
		va_start(ap, flags);
		mode = (mode_t)va_arg(ap, int);
		va_end(ap);
	}
	if (strcmp(path, g_lock_path) == 0)
		g_open_lock_flags = flags;
	if (g_inject_open_eintr > 0) {
		g_inject_open_eintr--;
		errno = EINTR;
		return -1;
	}
	if (g_inject_cc_write_fail && strcmp(path, g_cur_cc) == 0 && (flags & O_WRONLY)) {
		g_inject_cc_write_fail = 0;
		errno = EPERM;
		return -1;
	}
	if (flags & O_CREAT)
		return open(path, flags, mode);
	if (strcmp(path, g_cur_cc) == 0 && (flags & O_WRONLY)) {
		g_cc_write_count++;
		return open(path, flags | O_TRUNC, 0600);
	}
	return open(path, flags);
}

static int mock_flock(int fd, int op)
{
	if (op == LOCK_EX) {
		if (g_inject_flock_ex_eintr > 0) {
			g_inject_flock_ex_eintr--;
			errno = EINTR;
			return -1;
		}
		if (g_inject_flock_fail) {
			errno = ENOLCK;
			return -1;
		}
		g_flock_ex_count++;
	} else if (op == LOCK_UN) {
		if (g_inject_flock_un_eintr > 0) {
			g_inject_flock_un_eintr--;
			errno = EINTR;
			return -1;
		}
		g_flock_un_count++;
	}
	return flock(fd, op);
}

static ssize_t mock_read(int fd, void *buf, size_t cnt)
{
	if (g_inject_read_eintr > 0) {
		g_inject_read_eintr--;
		errno = EINTR;
		return -1;
	}
	return read(fd, buf, cnt);
}

static ssize_t mock_write(int fd, const void *buf, size_t cnt)
{
	if (g_inject_write_eintr > 0) {
		g_inject_write_eintr--;
		errno = EINTR;
		return -1;
	}
	if (g_inject_cc_readback_mismatch && cnt == 5 && memcmp(buf, "bbr3\n", 5) == 0) {
		/* Simulate kernel silently keeping "cubic\n" on write */
		g_inject_cc_readback_mismatch = 0;
		const char *kept = "cubic\n";
		(void)write(fd, kept, strlen(kept));
		return (ssize_t)cnt;
	}
	return write(fd, buf, cnt);
}

#define BT10 1
#define BT10_TIER0_LAN_ONLY 1
#define BT10_TIER0_LOCK_PATH g_lock_path
#define BT10_TIER0_SYS_MOD g_sys_mod
#define BT10_TIER0_MOD_BASE "/lib/modules/4.19.294"
#define BT10_TIER0_PROC_AVAIL_CC g_avail_cc
#define BT10_TIER0_PROC_CC g_cur_cc
#define BT10_TIER0_MODPROBE(name) mock_modprobe(name)
#define BT10_TIER0_INSMOD(path) mock_insmod(path)
#define logmessage mock_logmessage
#define open mock_open
#define flock mock_flock
#define read mock_read
#define write mock_write

#include "../asuswrt/release/src/router/rc/lan.c"

#undef open
#undef flock
#undef read
#undef write
#undef logmessage

static int count_open_fds(void)
{
	int count = 0;
	for (int fd = 0; fd < 256; fd++) {
		if (fcntl(fd, F_GETFD) != -1)
			count++;
	}
	return count;
}

static void write_text(const char *path, const char *body)
{
	int fd = open(path, O_CREAT | O_WRONLY | O_TRUNC, 0600);
	assert(fd >= 0);
	size_t n = strlen(body);
	assert(write(fd, body, n) == (ssize_t)n);
	assert(close(fd) == 0);
}

static void read_text(const char *path, char *buf, size_t cap)
{
	int fd = open(path, O_RDONLY);
	assert(fd >= 0);
	ssize_t n = read(fd, buf, cap - 1);
	assert(n >= 0);
	buf[n] = '\0';
	assert(close(fd) == 0);
}

static void reset_env(void)
{
	char cmd_path[300];
	memset(g_modprobe_rc, 0, sizeof(g_modprobe_rc));
	memset(g_insmod_rc, 0, sizeof(g_insmod_rc));
	memset(g_modprobe_calls, 0, sizeof(g_modprobe_calls));
	memset(g_insmod_calls, 0, sizeof(g_insmod_calls));
	g_log_count = 0;
	g_last_log[0] = '\0';
	g_inject_open_eintr = 0;
	g_inject_flock_ex_eintr = 0;
	g_inject_flock_un_eintr = 0;
	g_inject_flock_fail = 0;
	g_inject_read_eintr = 0;
	g_inject_write_eintr = 0;
	g_inject_cc_write_fail = 0;
	g_inject_cc_readback_mismatch = 0;
	g_open_lock_flags = 0;
	g_cc_write_count = 0;
	g_flock_ex_count = 0;
	g_flock_un_count = 0;

	snprintf(g_lock_path, sizeof(g_lock_path), "%s/bt10-tier0.lock", g_root);
	snprintf(g_sys_mod, sizeof(g_sys_mod), "%s/sys_module", g_root);
	snprintf(g_avail_cc, sizeof(g_avail_cc), "%s/tcp_avail_cc", g_root);
	snprintf(g_cur_cc, sizeof(g_cur_cc), "%s/tcp_cc", g_root);
	(void)mkdir(g_sys_mod, 0700);
	snprintf(cmd_path, sizeof(cmd_path), "%s/tcp_bbr3", g_sys_mod);
	(void)unlink(cmd_path);
	snprintf(cmd_path, sizeof(cmd_path), "%s/tcp_roccet", g_sys_mod);
	(void)unlink(cmd_path);
	snprintf(cmd_path, sizeof(cmd_path), "%s/sch_cake", g_sys_mod);
	(void)unlink(cmd_path);
	(void)unlink(g_lock_path);
}

static void test_word_boundary_token_match(void)
{
	assert(bt10_has_token("bbr3", "bbr3") == 1);
	assert(bt10_has_token("reno cubic bbr bbr3 roccet\n", "bbr3") == 1);
	assert(bt10_has_token("\t  bbr3\r\n", "bbr3") == 1);
	assert(bt10_has_token("bbr3_foo", "bbr3") == 0);
	assert(bt10_has_token("mybbr3", "bbr3") == 0);
	assert(bt10_has_token("reno bbr30 bbr3_test xbbr3\n", "bbr3") == 0);
	assert(bt10_has_token("reno cubic bbr\n", "bbr3") == 0);
	assert(bt10_has_token("", "bbr3") == 0);
	assert(bt10_has_token(NULL, "bbr3") == 0);
	assert(bt10_has_token("bbr3", "") == 0);
	puts("[PASS] test_word_boundary_token_match");
}

static void test_happy_path_and_eintr_zero_fd_leak(void)
{
	char cc[32];
	int fd_before = count_open_fds();

	reset_env();
	write_text(g_avail_cc, "reno cubic bbr bbr3 roccet\n");
	write_text(g_cur_cc, "bbr\n");
	g_inject_open_eintr = 2;
	g_inject_flock_ex_eintr = 2;
	g_inject_flock_un_eintr = 2;
	g_inject_read_eintr = 2;
	g_inject_write_eintr = 2;

	bt10_init_tier0_net();

	assert((g_open_lock_flags & (O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW)) ==
	       (O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW));
	assert(g_flock_ex_count == 1 && g_flock_un_count == 1);
	assert(g_modprobe_calls[0] == 1 && g_modprobe_calls[1] == 1 && g_modprobe_calls[2] == 1);
	assert(g_insmod_calls[0] == 0 && g_insmod_calls[1] == 0 && g_insmod_calls[2] == 0);
	assert(g_log_count == 0);
	read_text(g_cur_cc, cc, sizeof(cc));
	assert(strcmp(cc, "bbr3\n") == 0);
	assert(count_open_fds() == fd_before);

	/* Second call: all modules loaded + cc already bbr3 -> 0 modprobe/insmod/writes */
	char mod_marker[300];
	snprintf(mod_marker, sizeof(mod_marker), "%s/tcp_bbr3", g_sys_mod);
	write_text(mod_marker, "");
	snprintf(mod_marker, sizeof(mod_marker), "%s/tcp_roccet", g_sys_mod);
	write_text(mod_marker, "");
	snprintf(mod_marker, sizeof(mod_marker), "%s/sch_cake", g_sys_mod);
	write_text(mod_marker, "");
	g_modprobe_calls[0] = g_modprobe_calls[1] = g_modprobe_calls[2] = 0;
	g_cc_write_count = 0;

	bt10_init_tier0_net();

	assert(g_modprobe_calls[0] == 0 && g_modprobe_calls[1] == 0 && g_modprobe_calls[2] == 0);
	assert(g_insmod_calls[0] == 0 && g_insmod_calls[1] == 0 && g_insmod_calls[2] == 0);
	assert(g_cc_write_count == 0);
	assert(count_open_fds() == fd_before);
	puts("[PASS] test_happy_path_and_eintr_zero_fd_leak");
}

static void test_modprobe_insmod_fallback_and_nonblocking_failure(void)
{
	int fd_before = count_open_fds();

	reset_env();
	write_text(g_avail_cc, "reno cubic bbr bbr3\n");
	write_text(g_cur_cc, "bbr\n");
	/* tcp_bbr3: modprobe fails -> insmod succeeds;
	 * tcp_roccet: both fail -> logs & continues;
	 * sch_cake: modprobe succeeds. */
	g_modprobe_rc[0] = 1;
	g_insmod_rc[0] = 0;
	g_modprobe_rc[1] = 1;
	g_insmod_rc[1] = 1;
	g_modprobe_rc[2] = 0;

	bt10_init_tier0_net();

	assert(g_modprobe_calls[0] == 1 && g_insmod_calls[0] == 1);
	assert(g_modprobe_calls[1] == 1 && g_insmod_calls[1] == 1);
	assert(g_modprobe_calls[2] == 1 && g_insmod_calls[2] == 0);
	assert(g_log_count == 1 && strstr(g_last_log, "tcp_roccet") != NULL);
	assert(count_open_fds() == fd_before);
	puts("[PASS] test_modprobe_insmod_fallback_and_nonblocking_failure");
}

static void test_cc_fallback_and_lockless_degradation(void)
{
	char cc[32];
	int fd_before = count_open_fds();

	/* Case A: only false substring "bbr3_foo" available, current="cubic" -> restore "bbr\n" */
	reset_env();
	write_text(g_avail_cc, "reno cubic bbr bbr3_foo xbbr3\n");
	write_text(g_cur_cc, "cubic\n");
	g_inject_flock_fail = 1; /* Also test lock failure -> closes fd, degrades lockless! */

	bt10_init_tier0_net();

	read_text(g_cur_cc, cc, sizeof(cc));
	assert(strcmp(cc, "bbr\n") == 0);
	assert(g_log_count >= 1 && strstr(g_last_log, "bbr3 unavailable") != NULL);
	assert(count_open_fds() == fd_before);

	/* Case B: write "bbr3\n" fails with EPERM -> falls back to "bbr\n" */
	reset_env();
	write_text(g_avail_cc, "reno cubic bbr bbr3\n");
	write_text(g_cur_cc, "cubic\n");
	g_inject_cc_write_fail = 1;

	bt10_init_tier0_net();

	read_text(g_cur_cc, cc, sizeof(cc));
	assert(strcmp(cc, "bbr\n") == 0);
	assert(g_log_count >= 1 && strstr(g_last_log, "bbr3 unavailable") != NULL);
	assert(count_open_fds() == fd_before);

	/* Case C: write "bbr3\n" succeeds but readback != "bbr3" -> restores "bbr\n" */
	reset_env();
	write_text(g_avail_cc, "reno cubic bbr bbr3\n");
	write_text(g_cur_cc, "cubic\n");
	g_inject_cc_readback_mismatch = 1;
	/* Also test unopenable lock directory -> degrades lockless */
	snprintf(g_lock_path, sizeof(g_lock_path), "%s/nonexistent_dir/bt10-tier0.lock", g_root);

	bt10_init_tier0_net();

	read_text(g_cur_cc, cc, sizeof(cc));
	assert(strcmp(cc, "bbr\n") == 0);
	assert(g_log_count >= 1 && strstr(g_last_log, "bbr3 unavailable") != NULL);
	assert(count_open_fds() == fd_before);
	puts("[PASS] test_cc_fallback_and_lockless_degradation");
}

int main(void)
{
	char tmpl[] = "/tmp/bt10_tier0_lan_XXXXXX";
	char *d = mkdtemp(tmpl);
	assert(d != NULL);
	snprintf(g_root, sizeof(g_root), "%s", d);

	test_word_boundary_token_match();
	test_happy_path_and_eintr_zero_fd_leak();
	test_modprobe_insmod_fallback_and_nonblocking_failure();
	test_cc_fallback_and_lockless_degradation();

	/* Cleanup temp files */
	reset_env();
	(void)unlink(g_avail_cc);
	(void)unlink(g_cur_cc);
	(void)rmdir(g_sys_mod);
	(void)rmdir(g_root);

	puts("ALL TIER0 LAN.C UNIT TESTS PASSED (ASan+UBSan clean, zero fd leaks)");
	return 0;
}
