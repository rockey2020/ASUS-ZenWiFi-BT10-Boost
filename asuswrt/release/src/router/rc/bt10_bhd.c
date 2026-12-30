/* One controller per proven wireless TX queue. The radio and WAN schedulers
 * keep ownership of TID selection, packet marks, acceleration and WAN QoS. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <arpa/inet.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <net/if.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <syslog.h>
#include <time.h>
#include <unistd.h>
#ifdef __linux__
#include <linux/netlink.h>
#include <linux/rtnetlink.h>
#endif
#include "bt10_bh_control.h"
#include "bt10_bh_topology.h"
#include "bt10_bh_queue.h"

#ifndef BH_STATE
#define BH_STATE "/var/run/bt10-backhaul-qos"
#define BH_SYS "/sys/class/net"
#endif
#ifndef BH_PKTFWD_DHD
#define BH_PKTFWD_DHD "/proc/pktfwd_dhd/enable"
#define BH_PKTFWD_WL "/proc/pktfwd_wl/enable"
#endif
#ifndef BH_EBTABLES
#define BH_EBTABLES "/usr/sbin/ebtables"
#define BH_FC "/bin/fc"
#endif
#define BH_SKIP_CHAIN "BT10_BH_SKIP"
#define PERIOD 2000
#define BH_ACCEL_HEAL_INTERVAL_US 30000000LL
#define BH_IDLE_MIN_ROUNDS 3U
#define BH_IDLE_BW_KBIT 512U
#define BH_IDLE_BACKOFF_US 18000000LL
#define BH_IDLE_RTT_GAP_US (BH_IDLE_BACKOFF_US + 6000000LL)
#define BH_IDLE_RTT_WIN_US (5LL * BH_IDLE_BACKOFF_US + 30000000LL)
#define BH_NETLINK_MIN_WAKE_US 1000000LL
#define BH_NETLINK_DRAIN_MAX 256
#define PID_PATH BH_STATE ".auto.pid"
#define REPORT BH_STATE ".status"
#define RECOVERY BH_STATE ".recover"
#define ACCEL_STATE BH_STATE ".accel"
extern char *nvram_get(const char *);

static volatile sig_atomic_t done;
static void halt(int sig) { (void)sig; done = 1; }
static int64_t now_us(void)
{
	struct timespec t;
	if (clock_gettime(CLOCK_MONOTONIC, &t)) _exit(2);
	return (int64_t)t.tv_sec * 1000000 + t.tv_nsec / 1000;
}

static int one(const char *name)
{
	char *s = nvram_get(name);
	return s && !strcmp(s, "1");
}

static int running(void)
{
	unsigned pid = 0;
	FILE *f;
	if (done || !one("bt10_bh_qos") || one("no_service") ||
	    !access(BH_STATE ".paused", F_OK) || !access(BH_STATE ".suspend", F_OK))
		return 0;
	f = fopen(PID_PATH, "r");
	if (!f) return 0;
	if (fscanf(f, "%u", &pid) != 1) pid = 0;
	fclose(f);
	return pid == (unsigned)getpid();
}

/* Collect a bounded, simultaneous echo sample for each distinct LAN peer.
 * Require source, echo nonce and monotonic time to match. No external DNS
 * or packet-mark changes. A probe failure is never a low-latency sample. */
struct echo {
	uint8_t type, code;
	uint16_t sum, id, seq;
	uint32_t cookie[2];
};
static uint16_t checksum(const void *data, size_t len)
{
	const uint8_t *p = data;
	uint32_t sum = 0;
	for (; len >= 2; len -= 2, p += 2)
		sum += ((unsigned)p[0] << 8) + p[1];
	while (sum >> 16) sum = (sum & 65535) + (sum >> 16);
	return htons((uint16_t)~sum);
}
static int local_peer(const char *s, struct in_addr *a)
{
	uint32_t v;
	if (inet_pton(AF_INET, s, a) != 1) return 0;
	v = ntohl(a->s_addr);
	return v >> 24 == 10 || v >> 20 == 0xac1 || v >> 16 == 0xc0a8;
}
static __attribute__((noinline)) void sample_peers(const struct bh_port *p, int n, int *delay)
{
	int i, j, waiting = 0, fd, packets = 0;
	struct pollfd poller;
	struct in_addr ip[BH_PORTS] = {{0}};
	int64_t start[BH_PORTS] = {0}, end, now;
	struct echo req = { .type = 8, .id = htons(getpid()) };
	uint8_t buf[256];

	if (n <= 0) return;
	for (i = 0; i < n && i < BH_PORTS; ++i) delay[i] = -1;
	fd = socket(AF_INET, SOCK_RAW | SOCK_NONBLOCK | SOCK_CLOEXEC, IPPROTO_ICMP);
	if (fd < 0) return;
	if (setsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE, "br0", 4)) goto out;
	end = now_us() + 400000;
	req.cookie[0] = (uint32_t)end;
	req.cookie[1] = (uint32_t)(end >> 32);
	for (i = 0; i < n && i < BH_PORTS; ++i) {
		struct sockaddr_in to = { .sin_family = AF_INET };
		if (!local_peer(p[i].peer, &ip[i])) continue;
		for (j = 0; j < i; ++j)
			if (ip[i].s_addr == ip[j].s_addr) break;
		if (j < i) continue;
		to.sin_addr = ip[i];
		req.seq = htons(i);
		req.sum = 0;
		req.sum = checksum(&req, sizeof(req));
		now = now_us();
		if (sendto(fd, &req, sizeof(req), 0, (void *)&to, sizeof(to)) == sizeof(req)) {
			start[i] = now;
			waiting++;
		}
	}
	poller.fd = fd;
	poller.events = POLLIN;
	while (waiting && !done && (now = now_us()) < end && packets++ < 256) {
		struct echo rep;
		unsigned off;
		int got;
		if (poll(&poller, 1, (int)((end-now+999)/1000)) <= 0) break;
		got = recv(fd, buf, sizeof(buf), 0);
		if (got < 20 || buf[0] >> 4 != 4) continue;
		off = (buf[0] & 15) * 4;
		if (off < 20 || (size_t)got != off + sizeof(rep)) continue;
		memcpy(&rep, buf + off, sizeof(rep));
		i = ntohs(rep.seq);
		if ((unsigned)i >= (unsigned)n || (unsigned)i >= BH_PORTS || !start[i] || rep.type || rep.code || rep.id != req.id ||
		    memcmp(&ip[i], buf + 12, 4) || memcmp(req.cookie, rep.cookie, sizeof(rep.cookie)) ||
		    checksum(&rep, sizeof(rep))) continue;
		delay[i] = (int)(now_us() - start[i]);
		start[i] = 0;
		waiting--;
	}
	for (i = 1; i < n && i < BH_PORTS; ++i)
		for (j = 0; j < i; ++j)
			if (ip[j].s_addr == ip[i].s_addr) { delay[i] = delay[j]; break; }
out:
	close(fd);
}

/* Count only continuously owned, measured TX windows in a single
 * installation. Keep raw bytes: averaging rounded percentages is biased. */
#define COV_DEPTH 16
struct coverage {
	struct { int64_t at; uint64_t tx, q; } win[COV_DEPTH];
	unsigned pos, streak;
	int percent, count;
};
struct link {
	struct coverage cov;
	struct bh_port port;
	struct bh_ctrl ctrl;
	int64_t last;
	uint64_t tx, rx, sent;
	unsigned drops, rate, direct, flush_grace;
	int coverage, local_busy;
	long long tx_bytes, q_bytes, bypass;
};
static struct link links[BH_PORTS];

/* Mode B on-demand acceleration coexistence:
 * - While observing (no link has rate > 0 and no residual .accel state), keep
 *   Archer/FlowCache/PKTFWD 100% untouched (never blind-write /proc/pktfwd_*).
 * - NEVER read /proc/pktfwd_{dhd,wl}/enable: Broadcom dhd.ko/wl.ko
 *   pktfwd_enable_file_read_proc() calls sprintf() directly on a __user
 *   pointer under CONFIG_CPU_SW_DOMAIN_PAN=y -> instant kernel Panic.
 * - Determine baseline orig via access(W_OK) + NVRAM ({dhd,wl}_pktfwd=="0"?0:1)
 *   and write 3-byte NUL-terminated {'0'|'1','\n','\0'} via O_WRONLY so
 *   pktfwd_enable_file_write_proc()'s unzeroed input[64] stack buffer is
 *   guaranteed NUL-terminated before sscanf().
 * - On first transition into congestion shaping, save original pktfwd_{dhd,wl}
 *   values atomically to BH_STATE.accel, disable only switches that were 1,
 *   install private ebtables nat chain BT10_BH_SKIP (-P RETURN, -o <dev> -j
 *   SKIPLOG, 0 skb->mark bits -> zero sing-box conflict), and flush FlowCache
 *   only for <bh_dev>.
 * - While active, adding/removing shaped ports updates ebtables + per-dev fc
 *   flush without re-writing pktfwd=0 (avoiding global D3LUT flushes).
 * - Self-heal POSTROUTING -> BT10_BH_SKIP and chain rules/policy (and retry
 *   pending .accel restores when idle) without ever reading /proc/pktfwd_*.
 * - Restore saved original pktfwd values and remove .accel + BT10_BH_SKIP on
 *   idle return, exit, or crash recovery. */
static int accel_bypass_active;
static int accel_orig_dhd = -1;
static int accel_orig_wl = -1;
static int64_t accel_heal_next_us;

static int valid_bh_dev(const char *dev)
{
	if (!dev || !*dev || strlen(dev) >= 16) return 0;
	if (!strncmp(dev, "wl", 2))
		return dev[2] >= '0' && dev[2] <= '2' && !dev[3];
	if (!strncmp(dev, "wds", 3)) {
		const char *p = dev + 3;
		for (;;) {
			size_t n = strspn(p, "0123456789");
			if (!n) return 0;
			p += n;
			if (!*p) return 1;
			if (*p++ != '.') return 0;
		}
	}
	return 0;
}

static void close_extra_fds(void)
{
	long maxfd = sysconf(_SC_OPEN_MAX);
	if (maxfd < 256) maxfd = 256;
	if (maxfd > 4096) maxfd = 4096;
	for (int fd = 3; fd < (int)maxfd; fd++)
		close(fd);
}

static int exec_tool(char *const argv[])
{
	pid_t pid = fork();
	int status = 0;
	if (pid < 0) return -1;
	if (!pid) {
		int nullfd = open("/dev/null", O_RDWR);
		if (nullfd >= 0) {
			if (nullfd != STDIN_FILENO) dup2(nullfd, STDIN_FILENO);
			if (nullfd != STDOUT_FILENO) dup2(nullfd, STDOUT_FILENO);
			if (nullfd != STDERR_FILENO) dup2(nullfd, STDERR_FILENO);
			if (nullfd > 2) close(nullfd);
		}
		close_extra_fds();
		execv(argv[0], argv);
		_exit(127);
	}
	while (waitpid(pid, &status, 0) < 0)
		if (errno != EINTR) return -1;
	return WIFEXITED(status) && WEXITSTATUS(status) == 0 ? 0 : -1;
}

static int ebt_list_chain(const char *chain, void (*cb)(const char *, void *), void *ctx)
{
	int pfd[2], status = 0;
	pid_t pid;
	char chunk[1024], line[512];
	size_t lused = 0;
	int overflow = 0;
	if (pipe2(pfd, O_CLOEXEC)) return -1;
	pid = fork();
	if (pid < 0) { close(pfd[0]); close(pfd[1]); return -1; }
	if (!pid) {
		/* Safely bind pipe write end to STDOUT_FILENO even if pfd[0]/pfd[1]
		 * landed on 0/1/2 (and clear FD_CLOEXEC when pfd[1] == STDOUT_FILENO). */
		if (pfd[1] == STDOUT_FILENO) {
			if (fcntl(STDOUT_FILENO, F_SETFD, 0) < 0) _exit(127);
		} else {
			if (dup2(pfd[1], STDOUT_FILENO) < 0) _exit(127);
		}
		if (pfd[0] != STDOUT_FILENO) close(pfd[0]);
		if (pfd[1] != STDOUT_FILENO) close(pfd[1]);
		int nullfd = open("/dev/null", O_RDWR);
		if (nullfd >= 0) {
			if (nullfd != STDIN_FILENO) dup2(nullfd, STDIN_FILENO);
			if (nullfd != STDERR_FILENO) dup2(nullfd, STDERR_FILENO);
			if (nullfd > 2) close(nullfd);
		}
		close_extra_fds();
		char *argv[] = { BH_EBTABLES, "-t", "nat", "-L", (char *)chain, NULL };
		execv(argv[0], argv);
		_exit(127);
	}
	close(pfd[1]);
	for (;;) {
		ssize_t n = read(pfd[0], chunk, sizeof(chunk));
		if (n < 0 && errno == EINTR) continue;
		if (n <= 0) break;
		for (ssize_t i = 0; i < n; i++) {
			if (chunk[i] == '\n') {
				size_t u = lused < sizeof(line) ? lused : sizeof(line) - 1;
				line[u] = 0;
				cb(line, ctx);
				lused = 0;
				overflow = 0;
			} else if (!overflow) {
				if (lused < sizeof(line) - 1)
					line[lused++] = chunk[i];
				else
					overflow = 1;
			}
		}
	}
	if (lused) {
		size_t u = lused < sizeof(line) ? lused : sizeof(line) - 1;
		line[u] = 0;
		cb(line, ctx);
	}
	close(pfd[0]);
	while (waitpid(pid, &status, 0) < 0) {
		if (errno != EINTR)
			return -1;
	}
	return WIFEXITED(status) && WEXITSTATUS(status) == 0 ? 0 : -1;
}

static int has_token_seq(const char *line, const char *needle)
{
	size_t nlen = strlen(needle);
	for (const char *p = line; (p = strstr(p, needle)) != NULL; p += nlen) {
		int left_ok = (p == line || p[-1] == ' ' || p[-1] == '\t');
		char end = p[nlen];
		int right_ok = (!end || end == ' ' || end == '\t' || end == '\r');
		if (left_ok && right_ok) return 1;
	}
	return 0;
}

static void ebt_jump_cb(const char *line, void *ctx)
{
	int *found = ctx;
	if (!*found && has_token_seq(line, "-j " BH_SKIP_CHAIN))
		*found = 1;
}

static int ebt_check_jump(int *found_out)
{
	int found = 0;
	if (ebt_list_chain("POSTROUTING", ebt_jump_cb, &found))
		return -1;
	*found_out = found;
	return 0;
}

static int ebt_has_jump(void)
{
	int found = 0;
	return ebt_check_jump(&found) == 0 && found;
}

struct ebt_chain_chk {
	const char *const *devs;
	int ndev;
	unsigned char seen[BH_PORTS];
	int bad_policy;
};

static void ebt_chain_cb(const char *line, void *ctx)
{
	struct ebt_chain_chk *c = ctx;
	if (strstr(line, "policy:") && !strstr(line, "policy: RETURN"))
		c->bad_policy = 1;
	if (!has_token_seq(line, "-j SKIPLOG"))
		return;
	for (int i = 0; i < c->ndev; i++) {
		char want[32];
		snprintf(want, sizeof(want), "-o %s", c->devs[i]);
		if (has_token_seq(line, want))
			c->seen[i] = 1;
	}
}

static int ebt_chain_intact(const char *const devs[], int ndev)
{
	struct ebt_chain_chk c = { .devs = devs, .ndev = ndev };
	if (ndev <= 0 || ndev > BH_PORTS) return 0;
	if (ebt_list_chain(BH_SKIP_CHAIN, ebt_chain_cb, &c) || c.bad_policy)
		return 0;
	for (int i = 0; i < ndev; i++)
		if (!c.seen[i]) return 0;
	return 1;
}

/* PAN-safe pktfwd baseline inference: NEVER open(O_RDONLY|O_RDWR) or read()
 * /proc/pktfwd_{dhd,wl}/enable! Use access(W_OK) (inode check only, no .read
 * callback) + NVRAM switch (driver defaults to 1 unless nvram == "0"). */
static int pktfwd_default_orig(const char *path, const char *nv_key)
{
	if (access(path, W_OK) != 0)
		return -1;
	const char *v = nvram_get(nv_key);
	return (v && !strcmp(v, "0")) ? 0 : 1;
}

static int pktfwd_write(const char *path, int enable)
{
	int fd;
	do {
		fd = open(path, O_WRONLY | O_CLOEXEC | O_NOFOLLOW);
	} while (fd < 0 && errno == EINTR);
	if (fd < 0) return -1;
	/* Write 3 bytes including trailing NUL so Broadcom's unzeroed stack
	 * input[64] in pktfwd_enable_file_write_proc() is strictly NUL-terminated
	 * before sscanf(input, "%d\n", &val32). */
	const char buf[3] = { enable ? '1' : '0', '\n', '\0' };
	ssize_t wr;
	do {
		wr = write(fd, buf, sizeof(buf));
	} while (wr < 0 && errno == EINTR);
	int rc = (wr == (ssize_t)sizeof(buf)) ? 0 : -1;
	if (close(fd)) rc = -1;
	return rc;
}

static int accel_state_save(int dhd, int wl)
{
	char buf[48];
	int len = snprintf(buf, sizeof(buf), "dhd=%d wl=%d\n", dhd, wl);
	if (len <= 0 || (size_t)len >= sizeof(buf)) return -1;
	unlink(ACCEL_STATE ".new");
	int fd = open(ACCEL_STATE ".new", O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
	if (fd < 0) return -1;
	ssize_t wr = write(fd, buf, (size_t)len);
	if (close(fd) || wr != len || rename(ACCEL_STATE ".new", ACCEL_STATE)) {
		unlink(ACCEL_STATE ".new");
		return -1;
	}
	return 0;
}

static int accel_state_load(int *dhd, int *wl)
{
	char buf[64];
	int d = -1, w = -1;
	int fd = open(ACCEL_STATE, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0) return errno == ENOENT ? 0 : -1;
	ssize_t n = read(fd, buf, sizeof(buf) - 1);
	close(fd);
	if (n <= 0) return -1;
	if ((size_t)n >= sizeof(buf)) n = (ssize_t)(sizeof(buf) - 1);
	buf[n] = 0;
	if (sscanf(buf, "dhd=%d wl=%d", &d, &w) != 2 ||
	    d < -1 || d > 1 || w < -1 || w > 1)
		return -1;
	*dhd = d;
	*wl = w;
	return 1;
}

static void fc_flush_if(const char *dev)
{
	if (!valid_bh_dev(dev)) return;
	char *argv[] = { BH_FC, "flush", "--if", (char *)dev, NULL };
	(void)exec_tool(argv);
}

static void ebt_teardown(void)
{
	char *del[] = { BH_EBTABLES, "-t", "nat", "-D", "POSTROUTING", "-j", BH_SKIP_CHAIN, NULL };
	char *fl[] = { BH_EBTABLES, "-t", "nat", "-F", BH_SKIP_CHAIN, NULL };
	char *rm[] = { BH_EBTABLES, "-t", "nat", "-X", BH_SKIP_CHAIN, NULL };
	for (int i = 0; i < 8; i++)
		if (exec_tool(del)) break;
	(void)exec_tool(fl);
	(void)exec_tool(rm);
}

static int ebt_apply_rules(const char *const devs[], int ndev)
{
	char *mk[] = { BH_EBTABLES, "-t", "nat", "-N", BH_SKIP_CHAIN, "-P", "RETURN", NULL };
	char *pol[] = { BH_EBTABLES, "-t", "nat", "-P", BH_SKIP_CHAIN, "RETURN", NULL };
	char *fl[] = { BH_EBTABLES, "-t", "nat", "-F", BH_SKIP_CHAIN, NULL };
	char *ins[] = { BH_EBTABLES, "-t", "nat", "-I", "POSTROUTING", "1", "-j", BH_SKIP_CHAIN, NULL };
	int valid = 0, has_jump = 0;

	if (ndev <= 0 || ndev > BH_PORTS)
		return -1;
	(void)exec_tool(mk); /* fails harmlessly if chain already exists */
	if (exec_tool(pol)) goto fail;
	if (exec_tool(fl)) goto fail;
	for (int i = 0; i < ndev; i++) {
		if (!valid_bh_dev(devs[i])) continue;
		char *add[] = { BH_EBTABLES, "-t", "nat", "-A", BH_SKIP_CHAIN,
				"-o", (char *)devs[i], "-j", "SKIPLOG", NULL };
		if (exec_tool(add)) goto fail;
		valid++;
	}
	if (!valid) goto fail;
	if (ebt_check_jump(&has_jump)) goto fail;
	if (!has_jump && exec_tool(ins)) goto fail;
	return 0;
fail:
	ebt_teardown();
	return -1;
}

static void bh_accel_cleanup(void)
{
	int file_dhd = -1, file_wl = -1;
	int had_file = accel_state_load(&file_dhd, &file_wl);
	if (!accel_bypass_active && !had_file && accel_orig_dhd < 0 && accel_orig_wl < 0) {
		if (ebt_has_jump())
			ebt_teardown();
		return;
	}
	ebt_teardown();
	int dhd = (accel_bypass_active || accel_orig_dhd >= 0) ? accel_orig_dhd : (had_file > 0 ? file_dhd : -1);
	int wl = (accel_bypass_active || accel_orig_wl >= 0) ? accel_orig_wl : (had_file > 0 ? file_wl : -1);
	int restore_err = 0;
	/* Restore only switches whose saved baseline was 1 (never read /proc/pktfwd_*). */
	if (dhd == 1 && access(BH_PKTFWD_DHD, W_OK) == 0) {
		if (pktfwd_write(BH_PKTFWD_DHD, 1))
			restore_err = 1;
	}
	if (wl == 1 && access(BH_PKTFWD_WL, W_OK) == 0) {
		if (pktfwd_write(BH_PKTFWD_WL, 1))
			restore_err = 1;
	}
	accel_bypass_active = 0;
	accel_heal_next_us = 0;
	if (!restore_err) {
		unlink(ACCEL_STATE);
		accel_orig_dhd = -1;
		accel_orig_wl = -1;
	} else {
		accel_orig_dhd = dhd;
		accel_orig_wl = wl;
		if (had_file <= 0 && (dhd >= 0 || wl >= 0))
			(void)accel_state_save(dhd, wl);
	}
}

static int collect_active_devs(const char *devs[BH_PORTS])
{
	int ndev = 0;
	for (int i = 0; i < BH_PORTS; i++) {
		if (!links[i].rate || !valid_bh_dev(links[i].port.dev)) continue;
		int dup = 0;
		for (int j = 0; j < ndev; j++)
			if (!strcmp(devs[j], links[i].port.dev)) { dup = 1; break; }
		if (!dup) devs[ndev++] = links[i].port.dev;
	}
	return ndev;
}

static int bh_accel_sync(const char *flush_dev)
{
	const char *devs[BH_PORTS];
	int ndev = collect_active_devs(devs);
	if (!ndev) {
		if (accel_bypass_active || accel_orig_dhd >= 0 || accel_orig_wl >= 0 ||
		    !access(ACCEL_STATE, F_OK))
			bh_accel_cleanup();
		return 0;
	}
	if (!accel_bypass_active) {
		int dhd = -1, wl = -1, from_saved = 0;
		if (accel_state_load(&dhd, &wl) > 0) {
			from_saved = 1;
		} else if (accel_orig_dhd >= 0 || accel_orig_wl >= 0) {
			dhd = accel_orig_dhd;
			wl = accel_orig_wl;
			from_saved = 1;
			if (accel_state_save(dhd, wl))
				return -1;
		} else {
			dhd = pktfwd_default_orig(BH_PKTFWD_DHD, "dhd_pktfwd");
			wl = pktfwd_default_orig(BH_PKTFWD_WL, "wl_pktfwd");
			/* 1. Save original pktfwd state before touching ebtables or pktfwd. */
			if (accel_state_save(dhd, wl))
				return -1;
		}
		/* 2. Apply ebtables nat rules atomically (rolls back on any error). */
		if (ebt_apply_rules(devs, ndev)) {
			if (!from_saved)
				unlink(ACCEL_STATE);
			return -1;
		}
		/* 3. Disable only enabled & writable pktfwd switches; restore all state on error. */
		int wrote_dhd = 0;
		if (dhd == 1 && access(BH_PKTFWD_DHD, W_OK) == 0) {
			if (pktfwd_write(BH_PKTFWD_DHD, 0)) {
				ebt_teardown();
				if (!from_saved)
					unlink(ACCEL_STATE);
				return -1;
			}
			wrote_dhd = 1;
		}
		if (wl == 1 && access(BH_PKTFWD_WL, W_OK) == 0) {
			if (pktfwd_write(BH_PKTFWD_WL, 0)) {
				int restore_ok = 1;
				if (wrote_dhd && dhd == 1 && pktfwd_write(BH_PKTFWD_DHD, 1))
					restore_ok = 0;
				ebt_teardown();
				if (!from_saved && restore_ok) {
					unlink(ACCEL_STATE);
				} else {
					accel_orig_dhd = dhd;
					accel_orig_wl = wl;
				}
				return -1;
			}
		}
		/* 4. Commit active bypass state before FlowCache flush. */
		accel_orig_dhd = dhd;
		accel_orig_wl = wl;
		accel_bypass_active = 1;
	} else {
		if (ebt_apply_rules(devs, ndev)) {
			bh_accel_cleanup();
			return -1;
		}
	}
	accel_heal_next_us = now_us() + BH_ACCEL_HEAL_INTERVAL_US;
	if (flush_dev && valid_bh_dev(flush_dev))
		fc_flush_if(flush_dev);
	return 0;
}

static int bh_accel_heal(void)
{
	const char *devs[BH_PORTS];
	int ndev;
	if (!accel_bypass_active) {
		if (accel_orig_dhd >= 0 || accel_orig_wl >= 0 || !access(ACCEL_STATE, F_OK))
			bh_accel_cleanup();
		return 0;
	}
	ndev = collect_active_devs(devs);
	if (!ndev) {
		bh_accel_cleanup();
		return 0;
	}
	accel_heal_next_us = now_us() + BH_ACCEL_HEAL_INTERVAL_US;
	/* Never read /proc/pktfwd_* (PAN Panic) and never re-write pktfwd=0
	 * periodically while active; self-heal ebtables rules/jump only. */
	if (ebt_has_jump() && ebt_chain_intact(devs, ndev))
		return 0;
	if (ebt_apply_rules(devs, ndev)) {
		bh_accel_cleanup();
		return -1;
	}
	for (int i = 0; i < BH_PORTS; i++) {
		if (!links[i].rate || !valid_bh_dev(links[i].port.dev)) continue;
		fc_flush_if(links[i].port.dev);
		links[i].flush_grace = 1;
	}
	return 0;
}
static int same_group(const struct bh_port *a, const struct bh_port *b)
{
	return a->down == b->down && a->links == b->links && a->active_mask == b->active_mask &&
		!memcmp(a->station, b->station, sizeof(a->station)) &&
		!memcmp(a->aid, b->aid, sizeof(a->aid)) &&
		!memcmp(a->members, b->members, sizeof(a->members)) &&
		!memcmp(a->bssid, b->bssid, sizeof(a->bssid)) &&
		!strcmp(a->peer, b->peer) && !strcmp(a->group, b->group);
}
/* Reassociation may reuse the same AID and MAC. A backwards station age
 * invalidates every sibling window and trial, even on an aggregate port. */
static int continuous(const struct bh_port *old, const struct bh_port *now)
{
	for (int i = 0; i < 3; i++) if (old->age[i] > now->age[i]) return 0;
	return same_group(old, now);
}
static int same(const struct bh_port *a, const struct bh_port *b)
{
	return a->index && a->index == b->index && !strcmp(a->dev, b->dev) && continuous(a,b);
}

/* Each echo belongs to a peer, not each of its interfaces. Keep no more
 * than 30 seconds, reset on reassociation or a gap, and never synthesize a
 * current measurement from the tail of an old series. */
#define RTT_DEPTH 15
struct rtt_series {
	struct bh_port key;
	int64_t time[RTT_DEPTH], last;
	int delay[RTT_DEPTH], pos;
};
static struct rtt_series series[BH_PORTS];
static int bh_idle_wake_active;

static __attribute__((noinline)) int rtt_tail(const struct bh_port *p, int delay, int64_t now, int *count)
{
	int i, j, slot = 0, v[RTT_DEPTH], n = 0;
	int64_t gap_lim = bh_idle_wake_active ? BH_IDLE_RTT_GAP_US : 6000000LL;
	int64_t win_lim = bh_idle_wake_active ? BH_IDLE_RTT_WIN_US : 30000000LL;
	struct rtt_series *r;
	for (i = 0; i < BH_PORTS; i++) {
		if (series[i].last && continuous(&series[i].key, p)) { slot = i; break; }
		if (series[i].last < series[slot].last) slot = i;
	}
	r = &series[slot];
	if (i == BH_PORTS || r->last > now || now - r->last > gap_lim) {
		memset(r, 0, sizeof(*r));
	}
	r->key = *p;
	if (r->last != now && delay > 0 && delay <= 400000) {
		r->time[r->pos] = now;
		r->delay[r->pos] = delay;
		r->pos = (r->pos+1) % RTT_DEPTH;
	}
	r->last = now;
	for (i = 0; i < RTT_DEPTH && n < RTT_DEPTH; i++) {
		if (!r->time[i] || now-r->time[i] > win_lim) continue;
		for (j=n; j && j<RTT_DEPTH && v[j-1]>r->delay[i]; j--) v[j] = v[j-1];
		if ((unsigned)j < RTT_DEPTH) v[j] = r->delay[i];
		n++;
	}
	*count = n;
	if (n < 5 || delay <= 0 || delay > 400000) return -1;
	i = 95*(n-1);
	return v[i/100] + (v[i/100+1]-v[i/100])*(i%100)/100;
}
static int parse_u64_line(const char *path, uint64_t *out)
{
	char buf[64];
	char *end = NULL;
	unsigned long long v;
	FILE *f = fopen(path, "r");
	if (!f) return -1;
	if (!fgets(buf, sizeof(buf), f)) { fclose(f); return -1; }
	fclose(f);
	if (!isdigit((unsigned char)buf[0])) return -1;
	errno = 0;
	v = strtoull(buf, &end, 10);
	if (errno || !end || end == buf) return -1;
	while (*end == ' ' || *end == '\t' || *end == '\r' || *end == '\n')
		end++;
	if (*end != '\0') return -1;
	*out = (uint64_t)v;
	return 0;
}
static int counters(const struct bh_port *p, uint64_t *tx, uint64_t *rx)
{
	int i;
	if (if_nametoindex(p->dev) != p->index) return -1;
	for (i = 0; i <= 1; ++i) {
		uint64_t v = 0;
		char path[160];
		int len = snprintf(path, sizeof(path), BH_SYS "/%s/statistics/%cx_bytes", p->dev, i ? 'r' : 't');
		if (len <= 0 || (size_t)len >= sizeof(path)) return -1;
		if (parse_u64_line(path, &v) != 0) return -1;
		if (i) *rx = v; else *tx = v;
	}
	return 0;
}
static unsigned speed(uint64_t a, uint64_t b, unsigned ms)
{
	if (b < a || !ms || (b-a) > 2500000ULL*ms) return UINT_MAX;
	return (unsigned)((b-a)*8/ms);
}
static int withdraw_all_shaped(const char *reason)
{
	for (int i = 0; i < BH_PORTS; i++) {
		if (!links[i].rate) continue;
		if (bh_qdrop(links[i].port.dev, links[i].port.index))
			return -1;
		memset(&links[i].ctrl, 0, sizeof(links[i].ctrl));
		links[i].ctrl.reason = reason;
		links[i].ctrl.wait_ms = 60000;
		links[i].last = links[i].rate = links[i].flush_grace = 0;
	}
	return 0;
}

static int drop(struct link *l)
{
	int was_shaped = l->rate != 0;
	if (l->rate && bh_qdrop(l->port.dev, l->port.index)) return -1;
	memset(l, 0, sizeof(*l));
	if (was_shaped && bh_accel_sync(NULL)) {
		syslog(LOG_WARNING, "bt10-bhd: acceleration bypass update failed on drop, withdrawing shaped queues");
		if (withdraw_all_shaped("accel")) return -1;
	}
	return 0;
}
/* Do not admit two unconfirmed trials on the same RTT observation.
 * A confirmed sibling may keep regulating its independent radio. */
static int probing(const struct link *l)
{
	int i;
	for (i = 0; i < BH_PORTS; i++) {
		const struct link *b = &links[i];
		if (b != l && b->rate && (!b->ctrl.confirmed || b->ctrl.safe) &&
		    !strcmp(l->port.peer, b->port.peer)) return 1;
	}
	return 0;
}
static int qos_mode(void)
{
	/* Local configuration only. Neither a WAN activity test nor consent
	 * to modify DPI, classification, packet marks or the WAN hierarchy. */
	const char *v = nvram_get("qos_enable");
	if (v && !strcmp(v, "0")) return 0;
	if (!v || strcmp(v, "1")) return -1;
	v = nvram_get("qos_type");
	if (!v || !*v || v[1] || *v < '0' || *v > '9') return -1;
	return *v == '1' ? 1 : 2;
}

static void coverage(struct link *l, const struct bh_sample *s, int64_t now)
{
	struct coverage *c = &l->cov;
	uint64_t tx = 0, q = 0;
	if (!s->rate || l->tx_bytes < 0 || l->q_bytes < 0 || s->dt_ms > 6000) {
		memset(c, 0, sizeof(*c));
		c->percent = -1;
		return;
	}
	c->streak = l->tx_bytes && !l->ctrl.byte_gap ? (c->streak < 2 ? c->streak+1 : 2) : 0;
	if (l->tx_bytes) {
		c->win[c->pos].at = now;
		c->win[c->pos].tx = l->tx_bytes;
		c->win[c->pos].q = l->q_bytes;
		c->pos = (c->pos+1) % COV_DEPTH;
	}
	c->count = 0;
	for (int i = 0; i < COV_DEPTH; i++) {
		if (!c->win[i].at || c->win[i].at > now || now-c->win[i].at >= 30000000) continue;
		tx += c->win[i].tx;
		q += c->win[i].q;
		c->count++;
	}
	c->percent = !tx ? -1 : q*100 > tx*999 ? 999 : (int)(q*100/tx);
}

static const char *measure(struct link *l, int delay, struct bh_sample *s, int64_t now) __attribute__((noinline));
static const char *measure(struct link *l, int delay, struct bh_sample *s, int64_t now)
{
	struct bh_port *p = &l->port;
	uint64_t tx = 0, rx = 0;
	struct bh_qstat q = {0};
	l->coverage = l->local_busy = -1;
	l->tx_bytes = l->q_bytes = l->bypass = -1;
	l->ctrl.byte_gap = 0;
	if (bh_qread(p->dev, p->index, &q)) return "conflict";
	if (q.owned != !!l->rate || q.rate != l->rate) return "owner-changed";
	if (counters(p, &tx, &rx)) return "interface-changed";
	if (l->flush_grace && q.owned) {
		/* One-window grace after Mode B fc flush: rebase both counters so
		 * already-in-flight hardware flows do not cause a false coverage veto. */
		l->flush_grace = 0;
		s->retry = p->retry;
		s->air_busy = p->air_busy;
		s->rate = q.rate;
		s->rtt_us = delay;
		l->tx = tx; l->rx = rx; l->sent = q.bytes; l->drops = q.drops;
		l->last = now; l->direct = q.direct;
		return "warming";
	}
	if (l->last) {
		s->dt_ms = (unsigned)((now-l->last)/1000);
		s->tx = speed(l->tx, tx, s->dt_ms);
		s->rx = speed(l->rx, rx, s->dt_ms);
		s->qtx = speed(l->sent, q.bytes, s->dt_ms);
		s->drops = q.drops < l->drops ? UINT_MAX : q.drops-l->drops;
		s->backlog = q.backlog;
		s->rate = q.rate;
		s->rtt_us = delay;
		if (q.owned) {
			if (q.direct >= l->direct) l->bypass = q.direct - l->direct;
			/* Even a small direct flow can hide inside byte tolerance.
			 * A reset is not evidence of uninterrupted ownership. */
			if (q.direct != l->direct) l->ctrl.byte_gap = 1;
		}
		if (s->dt_ms >= 500 && s->dt_ms <= 10000 && s->tx != UINT_MAX) {
			l->tx_bytes = tx-l->tx;
			if ((q.counted || q.owned) && s->qtx != UINT_MAX) {
				l->q_bytes = q.bytes-l->sent;
				if (l->tx_bytes > 0) {
					long long pct = l->q_bytes*100/l->tx_bytes;
					l->coverage = pct > 999 ? 999 : (int)pct;
					/* Enforce strict byte coverage only once HTB is owned;
					 * during observing, Archer/PKTFWD offload is expected. */
					if (q.owned)
						l->ctrl.byte_gap |= l->q_bytes*100 < l->tx_bytes*80 ||
							l->q_bytes*100 > l->tx_bytes*125;
				}
				if (s->tx && s->drops != UINT_MAX)
					l->local_busy = (uint64_t)s->backlog*8 >= s->tx ||
						(uint64_t)s->drops*1000 >= s->dt_ms;
			}
		}
	}
	s->retry = p->retry;
	s->air_busy = p->air_busy;
	l->tx = tx; l->rx = rx; l->sent = q.bytes; l->drops = q.drops;
	l->last = now;
	l->direct = q.direct;
	coverage(l,s,now);
	return s->dt_ms ? NULL : "warming";
}

static const char *apply(struct link *l, struct bh_sample *s) __attribute__((noinline));
static const char *apply(struct link *l, struct bh_sample *s)
{
	struct bh_port *p = &l->port;
	unsigned rate;
	l->ctrl.defer = probing(l);
	rate = bh_step(&l->ctrl, s);
	if (rate != l->rate) {
		/* The actual queue counters restart only on install/withdraw.
		 * The live class change must preserve queue history. */
		if (!rate) {
			if (bh_qdrop(p->dev, p->index)) return "withdraw-failed";
			l->last = 0;
			l->flush_grace = 0;
			l->rate = 0;
			if (bh_accel_sync(NULL)) {
				syslog(LOG_WARNING, "bt10-bhd: acceleration bypass update failed on withdraw, rolling back remaining queues");
				if (withdraw_all_shaped("accel")) return "withdraw-failed";
			}
		} else {
			int activating = !l->rate;
			if (!running()) return "apply-failed";
			if (bh_qset(p->dev, p->index, rate)) {
				/* One rejected class must not disable unrelated radios.
				 * Retain the global recovery path for uncertain cleanup. */
				if (bh_qdrop(p->dev, p->index)) return "withdraw-failed";
				memset(&l->ctrl, 0, sizeof(l->ctrl));
				l->ctrl.reason = "queue";
				l->ctrl.wait_ms = 60000;
				l->last = l->rate = l->flush_grace = 0;
				if (!activating && bh_accel_sync(NULL)) {
					syslog(LOG_WARNING, "bt10-bhd: acceleration bypass update failed after queue error, rolling back remaining queues");
					if (withdraw_all_shaped("accel")) return "withdraw-failed";
				}
				return "cooldown";
			}
			l->rate = rate;
			if (activating) {
				/* Activate Mode B bypass (BT10_BH_SKIP + pktfwd=0 + fc flush)
				 * before rebasing counters, plus 1-window flush_grace. */
				if (bh_accel_sync(p->dev)) {
					syslog(LOG_WARNING, "bt10-bhd: acceleration bypass failed on %s, rolling back HTB", p->dev);
					if (withdraw_all_shaped("accel")) return "withdraw-failed";
					return "cooldown";
				}
				struct bh_qstat q = {0};
				if (bh_qread(p->dev,p->index,&q) || !q.owned || q.rate != rate ||
				    counters(p,&l->tx,&l->rx)) {
					if (bh_qdrop(p->dev,p->index)) return "withdraw-failed";
					memset(&l->ctrl,0,sizeof(l->ctrl));
					l->ctrl.reason = "queue";
					l->ctrl.wait_ms = 60000;
					l->last = l->rate = l->flush_grace = 0;
					if (bh_accel_sync(NULL)) {
						syslog(LOG_WARNING, "bt10-bhd: acceleration bypass update failed after qread error, rolling back remaining queues");
						if (withdraw_all_shaped("accel")) return "withdraw-failed";
					}
					return "cooldown";
				}
				l->sent = q.bytes;
				l->drops = q.drops;
				l->direct = q.direct;
				l->flush_grace = 1;
			}
		}
	}
	if (rate) return l->ctrl.confirmed ? "regulating" : "probing";
	if (s->rtt_us <= 0) return "missing-rtt";
	if (l->ctrl.defer) return "sibling-probe";
	return l->ctrl.wait_ms ? "cooldown" : "observing";
}

struct observation {
	struct bh_sample s;
	struct link *l;
	const char *result;
	int delay, samples, tail, share;
	unsigned priority;
};

/* Compare only contemporaneous byte deltas from the same verified group.
 * A single aggregate WDS has one queue. Its share is NOT a radio split. */
static void balance(struct observation *rows, int n, int i)
{
	struct observation *r = rows+i;
	struct bh_ctrl *c = &r->l->ctrl;
	uint64_t total = 0;
	int valid = 1;
	c->multi = c->sibling_tx = c->sibling_rx = c->incomplete = 0;
	c->tail_us = r->tail > 0 ? (unsigned)r->tail : 0;
	for (int j = 0; j < n; j++) {
		struct observation *other = rows+j;
		if (!other->l || !same_group(&r->l->port,&other->l->port)) continue;
		if (i != j) c->multi = 1;
		if (other->result || other->s.dt_ms != r->s.dt_ms ||
		    other->l->tx_bytes < 0 || other->s.tx == UINT_MAX) {
			valid = 0;
			continue;
		}
		total += other->l->tx_bytes;
		if (i != j) {
			c->sibling_tx += other->s.tx;
			if (other->s.rx > 20000000 || other->s.rate) c->incomplete = 1;
			else c->sibling_rx += other->s.rx;
		}
	}
	if (!valid) c->incomplete = 1;
	if (valid && total) r->share = (int)(100*(uint64_t)r->l->tx_bytes/total);
	/* Prioritize local overload and then offered load. A peer-wide RTT
	 * alone cannot choose between radios, nor start simultaneous probes. */
	if (r->s.tx <= 20000000 && !r->l->ctrl.byte_gap)
		r->priority = (r->s.air_busy == 1 ? 4U : 0U) + (r->s.retry >= 15 ? 2U : 0U)
			+ (r->l->local_busy == 1);
	r->priority = r->priority*101 + (r->share > 0 ? (unsigned)r->share : 0);
}

static int coexist(const struct observation *r, const char *reason)
{
	if (!strcmp(reason,"queue") || !strcmp(reason,"accel")) return 0;
	if (r->s.rate && !strcmp(reason,"coverage")) return 4;
	if (!strcmp(reason,"interface")) return -1;
	if (!r->l->rate) return 1;
	return r->l->cov.streak >= 2 ? 2 : 3;
}

struct bh_idle_state {
	int cached_n;
	int active_ports;
	int qos;
	struct bh_port ports[BH_PORTS];
	uint64_t prev_tx[BH_PORTS];
	uint64_t prev_rx[BH_PORTS];
	uint64_t last_tx[BH_PORTS];
	uint64_t last_rx[BH_PORTS];
	int64_t last_delta_tx[BH_PORTS];
	unsigned tx_kbit[BH_PORTS];
	unsigned rx_kbit[BH_PORTS];
	unsigned dt_ms[BH_PORTS];
	int rtt_us[BH_PORTS];
	int rtt_tail[BH_PORTS];
	int rtt_n[BH_PORTS];
	int64_t prev_check_us;
	int64_t last_check_us;
	int64_t last_full_us;
	unsigned stable_rounds;
	int backed_off;
	int dirty;
};
static struct bh_idle_state bh_idle;

static int bh_netlink_open(void) __attribute__((noinline));
static int bh_netlink_open(void)
{
#ifdef __linux__
	struct sockaddr_nl sa;
	int fd = socket(AF_NETLINK, SOCK_RAW | SOCK_NONBLOCK | SOCK_CLOEXEC, NETLINK_ROUTE);
	if (fd < 0)
		return -1;
	memset(&sa, 0, sizeof(sa));
	sa.nl_family = AF_NETLINK;
	sa.nl_groups = RTMGRP_LINK;
	if (bind(fd, (struct sockaddr *)&sa, sizeof(sa)) < 0) {
		close(fd);
		return -1;
	}
	return fd;
#else
	return -1;
#endif
}

static int bh_netlink_drain(int *nl_fd) __attribute__((noinline));
static int bh_netlink_drain(int *nl_fd)
{
	int changed = 0;
#ifdef __linux__
	char buf[256];
	int frames = 0;
	if (!nl_fd || *nl_fd < 0)
		return 0;
	while (frames < BH_NETLINK_DRAIN_MAX) {
		ssize_t n = recv(*nl_fd, buf, sizeof(buf), MSG_DONTWAIT);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			if (errno == EAGAIN || errno == EWOULDBLOCK)
				break;
			if (errno == ENOBUFS) {
				changed = 1;
				frames++;
				continue;
			}
			close(*nl_fd);
			*nl_fd = -1;
			changed = 1;
			break;
		}
		if (n == 0) {
			close(*nl_fd);
			*nl_fd = -1;
			changed = 1;
			break;
		}
		changed = 1;
		frames++;
	}
#else
	(void)nl_fd;
#endif
	return changed;
}

static int bh_idle_same_topo(const struct bh_port *p, int n) __attribute__((noinline));
static int bh_idle_same_topo(const struct bh_port *p, int n)
{
	int i;
	if (n != bh_idle.cached_n)
		return 0;
	for (i = 0; i < n; i++) {
		if (p[i].index != bh_idle.ports[i].index ||
		    p[i].down != bh_idle.ports[i].down ||
		    p[i].links != bh_idle.ports[i].links ||
		    p[i].active_mask != bh_idle.ports[i].active_mask ||
		    strcmp(p[i].dev, bh_idle.ports[i].dev) != 0 ||
		    strcmp(p[i].group, bh_idle.ports[i].group) != 0 ||
		    (p[i].observe != NULL) != (bh_idle.ports[i].observe != NULL) ||
		    (p[i].observe && strcmp(p[i].observe, bh_idle.ports[i].observe) != 0))
			return 0;
	}
	return 1;
}

static void bh_idle_observe_full(const struct bh_port *p, int n, const struct observation *rows,
                                 int ports, int64_t now) __attribute__((noinline));
static void bh_idle_observe_full(const struct bh_port *p, int n, const struct observation *rows,
                                 int ports, int64_t now)
{
	int i, quiet = (!accel_bypass_active && ports > 0);
	uint64_t total_kbit = 0;
	int same_topo = bh_idle_same_topo(p, n);

	for (i = 0; i < BH_PORTS && quiet; i++) {
		if (links[i].port.index &&
		    (links[i].rate != 0 || links[i].ctrl.wait_ms != 0 || links[i].flush_grace != 0 ||
		     links[i].ctrl.count != 0 || links[i].ctrl.evidence != 0))
			quiet = 0;
	}
	for (i = 0; i < n && quiet; i++) {
		const struct observation *r = rows + i;
		if (p[i].observe) {
			if (p[i].down && r->delay > 0 && r->samples < 5) {
				quiet = 0;
				break;
			}
			continue;
		}
		if (!r->l)
			continue;
		if (!r->result || strcmp(r->result, "observing") != 0 ||
		    r->s.tx == UINT_MAX || r->s.rx == UINT_MAX ||
		    r->samples < 5 || r->l->ctrl.idle_count < 3 ||
		    r->l->ctrl.count != 0 || r->l->ctrl.evidence != 0 ||
		    r->l->ctrl.wait_ms != 0 || !r->l->ctrl.reason ||
		    strcmp(r->l->ctrl.reason, "idle") != 0) {
			quiet = 0;
			break;
		}
		total_kbit += (uint64_t)r->s.tx + (uint64_t)r->s.rx;
	}
	if (total_kbit >= BH_IDLE_BW_KBIT)
		quiet = 0;

	bh_idle.cached_n = n;
	bh_idle.active_ports = ports;
	for (i = 0; i < n; i++) {
		uint64_t tx_v = 0, rx_v = 0;
		bh_idle.ports[i] = p[i];
		bh_idle.rtt_us[i] = rows[i].delay;
		bh_idle.rtt_tail[i] = rows[i].tail;
		bh_idle.rtt_n[i] = rows[i].samples;
		bh_idle.tx_kbit[i] = rows[i].s.tx == UINT_MAX ? 0 : rows[i].s.tx;
		bh_idle.rx_kbit[i] = rows[i].s.rx == UINT_MAX ? 0 : rows[i].s.rx;
		bh_idle.dt_ms[i] = rows[i].s.dt_ms ? rows[i].s.dt_ms : PERIOD;
		bh_idle.last_delta_tx[i] = (rows[i].l && rows[i].l->tx_bytes >= 0) ? rows[i].l->tx_bytes : 0;
		if (p[i].index && !p[i].observe) {
			if (rows[i].l && rows[i].l->last > 0) {
				tx_v = rows[i].l->tx;
				rx_v = rows[i].l->rx;
			} else if (counters(&p[i], &tx_v, &rx_v) != 0) {
				quiet = 0;
				tx_v = rx_v = 0;
			}
		}
		bh_idle.prev_tx[i] = tx_v;
		bh_idle.prev_rx[i] = rx_v;
		bh_idle.last_tx[i] = tx_v;
		bh_idle.last_rx[i] = rx_v;
	}
	if (quiet && !bh_idle.dirty) {
		if (same_topo) {
			if (bh_idle.stable_rounds < 1000U)
				bh_idle.stable_rounds++;
		} else {
			bh_idle.stable_rounds = 1U;
		}
	} else {
		bh_idle.stable_rounds = 0U;
	}
	bh_idle.prev_check_us = now;
	bh_idle.last_check_us = now;
	bh_idle.last_full_us = now;
	bh_idle.backed_off = 0;
	bh_idle.dirty = 0;
}

static int bh_idle_check_quiet(int64_t now, int *wrap_detected) __attribute__((noinline));
static int bh_idle_check_quiet(int64_t now, int *wrap_detected)
{
	static uint64_t cur_tx[BH_PORTS], cur_rx[BH_PORTS];
	static unsigned cur_tk[BH_PORTS], cur_rk[BH_PORTS];
	uint64_t total_kbit = 0;
	int64_t dt_us;
	unsigned dt_ms;
	int i;

	if (wrap_detected)
		*wrap_detected = 0;
	if (bh_idle.dirty || bh_idle.stable_rounds < BH_IDLE_MIN_ROUNDS ||
	    accel_bypass_active || bh_idle.active_ports <= 0)
		return 0;
	if (now < bh_idle.last_check_us || now < bh_idle.last_full_us) {
		bh_idle.dirty = 1;
		bh_idle.stable_rounds = 0U;
		return 0;
	}
	for (i = 0; i < BH_PORTS; i++) {
		if (links[i].port.index &&
		    (links[i].rate != 0 || links[i].ctrl.wait_ms != 0 || links[i].flush_grace != 0 ||
		     links[i].ctrl.count != 0 || links[i].ctrl.evidence != 0)) {
			bh_idle.dirty = 1;
			bh_idle.stable_rounds = 0U;
			return 0;
		}
	}
	dt_us = now - bh_idle.last_check_us;
	dt_ms = dt_us >= 1000 ? (unsigned)(dt_us / 1000) : 1U;
	for (i = 0; i < bh_idle.cached_n; i++) {
		const struct bh_port *p = &bh_idle.ports[i];
		unsigned tk, rk;
		cur_tx[i] = cur_rx[i] = 0;
		cur_tk[i] = cur_rk[i] = 0;
		if (!p->index || p->observe)
			continue;
		if (counters(p, &cur_tx[i], &cur_rx[i]) != 0) {
			bh_idle.dirty = 1;
			bh_idle.stable_rounds = 0U;
			return 0;
		}
		if (cur_tx[i] < bh_idle.last_tx[i] || cur_rx[i] < bh_idle.last_rx[i]) {
			if (wrap_detected)
				*wrap_detected = 1;
			bh_idle.dirty = 1;
			bh_idle.stable_rounds = 0U;
			return 0;
		}
		tk = speed(bh_idle.last_tx[i], cur_tx[i], dt_ms);
		rk = speed(bh_idle.last_rx[i], cur_rx[i], dt_ms);
		if (tk == UINT_MAX || rk == UINT_MAX) {
			bh_idle.dirty = 1;
			bh_idle.stable_rounds = 0U;
			return 0;
		}
		cur_tk[i] = tk;
		cur_rk[i] = rk;
		total_kbit += (uint64_t)tk + (uint64_t)rk;
		if (total_kbit >= BH_IDLE_BW_KBIT) {
			bh_idle.dirty = 1;
			bh_idle.stable_rounds = 0U;
			return 0;
		}
	}
	if ((now - bh_idle.last_full_us) >= BH_IDLE_BACKOFF_US)
		return 0; /* clean periodic refresh: keep stable_rounds and last_check_us for 2s rebase */
	for (i = 0; i < bh_idle.cached_n; i++) {
		const struct bh_port *p = &bh_idle.ports[i];
		if (!p->index || p->observe)
			continue;
		bh_idle.prev_tx[i] = bh_idle.last_tx[i];
		bh_idle.prev_rx[i] = bh_idle.last_rx[i];
		bh_idle.last_delta_tx[i] = (int64_t)(cur_tx[i] - bh_idle.last_tx[i]);
		bh_idle.last_tx[i] = cur_tx[i];
		bh_idle.last_rx[i] = cur_rx[i];
		bh_idle.tx_kbit[i] = cur_tk[i];
		bh_idle.rx_kbit[i] = cur_rk[i];
		bh_idle.dt_ms[i] = dt_ms;
	}
	bh_idle.prev_check_us = bh_idle.last_check_us;
	bh_idle.last_check_us = now;
	return 1;
}

static void bh_idle_rebase_links(int64_t now, int was_backed_off, int wrap_detected) __attribute__((noinline));
static void bh_idle_rebase_links(int64_t now, int was_backed_off, int wrap_detected)
{
	int k, i;
	if (!was_backed_off && !wrap_detected)
		return;
	for (k = 0; k < BH_PORTS; k++) {
		struct link *l = &links[k];
		uint64_t cur_tx = 0, cur_rx = 0;
		if (!l->port.index || l->rate)
			continue;
		if (was_backed_off) {
			int matched = -1;
			for (i = 0; i < bh_idle.cached_n; i++) {
				if (bh_idle.ports[i].index == l->port.index &&
				    !bh_idle.ports[i].observe &&
				    strcmp(bh_idle.ports[i].dev, l->port.dev) == 0) {
					matched = i;
					break;
				}
			}
			if (matched >= 0 && counters(&l->port, &cur_tx, &cur_rx) == 0) {
				int64_t dt_last = now - bh_idle.last_check_us;
				int64_t dt_prev = now - bh_idle.prev_check_us;
				if (dt_last >= 500000LL && dt_last <= 6000000LL) {
					if (cur_tx >= bh_idle.last_tx[matched] &&
					    cur_rx >= bh_idle.last_rx[matched]) {
						l->tx = bh_idle.last_tx[matched];
						l->rx = bh_idle.last_rx[matched];
						l->last = bh_idle.last_check_us;
					} else {
						l->last = 0;
					}
				} else if (dt_prev >= 500000LL && dt_prev <= 6000000LL) {
					if (cur_tx >= bh_idle.prev_tx[matched] &&
					    cur_rx >= bh_idle.prev_rx[matched]) {
						l->tx = bh_idle.prev_tx[matched];
						l->rx = bh_idle.prev_rx[matched];
						l->last = bh_idle.prev_check_us;
					} else {
						l->last = 0;
					}
				} else {
					l->last = 0;
				}
			} else {
				l->last = 0;
			}
		} else if (wrap_detected) {
			if (counters(&l->port, &cur_tx, &cur_rx) != 0 ||
			    cur_tx < l->tx || cur_rx < l->rx)
				l->last = 0;
		}
	}
}

static int bh_idle_write_cached_report(FILE *out, int64_t now) __attribute__((noinline));
static int bh_idle_write_cached_report(FILE *out, int64_t now)
{
	int i;
	fprintf(out, "uptime_ms=%llu ports=%d\n", (unsigned long long)(now / 1000), bh_idle.active_ports);
	for (i = 0; i < bh_idle.cached_n; i++) {
		const struct bh_port *p = &bh_idle.ports[i];
		long long out_tx_bytes;
		unsigned out_tk, out_rk;
		if (p->observe) {
			if (p->down) {
				fprintf(out, "node mac=%s reason=%s rtt_us=%d rtt_p95_us=%d rtt_n=%d qos=%d",
					p->group, p->observe, bh_idle.rtt_us[i], bh_idle.rtt_tail[i],
					bh_idle.rtt_n[i], bh_idle.qos);
				if (p->detail) fprintf(out, " detail=%s", p->detail);
				fputc('\n', out);
			} else {
				fprintf(out, "uplink dev=%s reason=%s",
					p->dev[0] ? p->dev : "none", p->observe);
				if (p->detail) fprintf(out, " detail=%s", p->detail);
				fputc('\n', out);
			}
			continue;
		}
		if (!p->index)
			continue;
		out_tx_bytes = bh_idle.last_delta_tx[i] >= 0 ? (long long)bh_idle.last_delta_tx[i] : 0LL;
		out_tk = bh_idle.tx_kbit[i] == UINT_MAX ? 0U : bh_idle.tx_kbit[i];
		out_rk = bh_idle.rx_kbit[i] == UINT_MAX ? 0U : bh_idle.rx_kbit[i];
		fprintf(out, "%s dev=%s links=%u group=%s state=observing tx_kbit=%u rx_kbit=%u "
			"q_kbit=0 rtt_us=%d backlog=0 drops=0 dt_ms=%u retry=-1 prev_kbit=0 rate_kbit=0 air_busy=-1 saved_kbit=0 "
			"coverage_pct=-1 reason=idle active_mask=%u rtt_p95_us=%d rtt_n=%d local_busy=-1 "
			"tx_bytes=%lld q_bytes=-1 air_us=-1 qos=%d coexist=1 cov30=-1 cov_n=0 share_pct=-1 filled=%u direct=-1\n",
			p->down ? "down" : "up", p->dev, p->links, p->group,
			out_tk, out_rk, bh_idle.rtt_us[i],
			bh_idle.dt_ms[i], p->active_mask, bh_idle.rtt_tail[i], bh_idle.rtt_n[i],
			out_tx_bytes, bh_idle.qos, p->filled);
	}
	return ferror(out) ? -1 : 0;
}

struct bh_tick_buf {
	struct bh_port p[BH_PORTS];
	struct observation rows[BH_PORTS];
	int delay[BH_PORTS];
};

static int tick(FILE *out) __attribute__((noinline));
static int tick(FILE *out)
{
	struct bh_tick_buf *tb = calloc(1, sizeof(*tb));
	struct bh_port *p;
	struct observation *rows;
	int *delay;
	int i, j, k, n;
	int64_t now;
	int ports = 0, qos = qos_mode(), rc = -1;
	if (!tb) goto done;
	p = tb->p;
	rows = tb->rows;
	delay = tb->delay;
	n = bh_discover(p, BH_PORTS);
	if (n < 0 || n > BH_PORTS) n = 0;
	for (i = 0; i < n; i++) if (p[i].observe) p[i].index = 0;
	for (i = 0; i < n; i++)
		for (j = i+1; j < n; j++)
			if (p[i].index == p[j].index || !strcmp(p[i].dev, p[j].dev))
				p[i].index = p[j].index = 0;
	for (k = 0; k < BH_PORTS; k++) {
		struct link *l = &links[k];
		if (!l->port.index) continue;
		for (i = 0; i < n; i++) if (same(&l->port, &p[i])) break;
		if (i == n && drop(l)) goto done;
	}
	if ((!accel_bypass_active || now_us() >= accel_heal_next_us) && bh_accel_heal()) {
		syslog(LOG_WARNING, "bt10-bhd: acceleration bypass heal failed, withdrawing shaped queues");
		if (withdraw_all_shaped("accel")) goto done;
	}
	sample_peers(p, n, delay);
	now = now_us();
	for (i = 0; i < n && running(); i++) {
		struct observation *r = rows+i;
		r->delay = delay[i];
		if (!p[i].index && !p[i].observe) continue;
		r->tail = rtt_tail(&p[i], delay[i], now, &r->samples);
		if (p[i].observe) continue;
		for (j = 0; j < BH_PORTS; j++) if (same(&links[j].port, &p[i])) break;
		if (j == BH_PORTS)
			for (j = 0; j < BH_PORTS && links[j].port.index; j++) {}
		if (j == BH_PORTS) goto done;
		ports++;
		r->l = &links[j];
		r->l->port = p[i];
		r->share = r->s.air_busy = r->s.retry = -1;
		r->result = measure(r->l, delay[i], &r->s, now);
		if (r->result && !strcmp(r->result,"owner-changed")) goto done;
	}
	/* Freeze the whole group before any mutation. Keep output order
	 * stable even if priority or rates change on a later window. */
	for (i = 0; i < n; i++) if (rows[i].l) balance(rows,n,i);
	for (;;) {
		struct observation *best = NULL;
		for (i = 0; i < n; i++)
			if (rows[i].l && !rows[i].result && (!best || rows[i].priority > best->priority))
				best = rows+i;
		if (!best) break;
		if (!best->l->rate && best->s.rate) {
			best->result = "cooldown";
			continue;
		}
		best->result = apply(best->l, &best->s);
		if (!strcmp(best->result,"apply-failed") || !strcmp(best->result,"withdraw-failed")) goto done;
	}
	fprintf(out, "uptime_ms=%llu ports=%d\n", (unsigned long long)(now/1000), ports);
	for (i = 0; i < n; i++) {
		struct observation *r = rows+i;
		struct link *l = r->l;
		struct bh_sample s = r->s;
		const char *result = r->result, *reason;
		if (p[i].observe) {
			if (p[i].down) {
				fprintf(out, "node mac=%s reason=%s rtt_us=%d rtt_p95_us=%d rtt_n=%d qos=%d",
					p[i].group, p[i].observe, delay[i], r->tail, r->samples, qos);
				if (p[i].detail) fprintf(out, " detail=%s", p[i].detail);
				fputc('\n',out);
			} else {
				fprintf(out, "uplink dev=%s reason=%s",
					p[i].dev[0] ? p[i].dev : "none", p[i].observe);
				if (p[i].detail) fprintf(out, " detail=%s", p[i].detail);
				fputc('\n',out);
			}
			continue;
		}
		if (!l) continue;
		if (!l->rate && (!strcmp(result, "regulating") || !strcmp(result, "probing") ||
		    (s.rate && !strcmp(result, "warming"))))
			result = "cooldown";
		reason = l->ctrl.reason;
		if (!strcmp(result, "warming")) reason = "warming";
		if (!strcmp(result, "conflict") || !strcmp(result, "interface-changed")) {
			reason = !strcmp(result, "conflict") ? "queue" : "interface";
			if (drop(l)) goto done;
			l->coverage = l->local_busy = l->cov.percent = -1;
			l->tx_bytes = l->q_bytes = l->bypass = -1;
		}
		if (!reason) reason = "invalid";
		fprintf(out, "%s dev=%s links=%u group=%s state=%s tx_kbit=%u rx_kbit=%u "
			"q_kbit=%u rtt_us=%d backlog=%u drops=%u dt_ms=%u retry=%d prev_kbit=%u rate_kbit=%u air_busy=%d saved_kbit=%u "
			"coverage_pct=%d reason=%s active_mask=%u rtt_p95_us=%d rtt_n=%d local_busy=%d "
			"tx_bytes=%lld q_bytes=%lld air_us=%d qos=%d coexist=%d cov30=%d cov_n=%d share_pct=%d filled=%u direct=%lld\n",
			p[i].down ? "down" : "up", p[i].dev, p[i].links, p[i].group,
			result,
			s.tx == UINT_MAX ? 0U : s.tx,
			s.rx == UINT_MAX ? 0U : s.rx,
			s.qtx == UINT_MAX ? 0U : s.qtx,
			delay[i], s.backlog,
			s.drops == UINT_MAX ? 0U : s.drops,
			s.dt_ms, s.retry, s.rate, l->rate,
			s.air_busy, l->ctrl.safe, l->coverage, reason, p[i].active_mask,
			r->tail, r->samples, l->local_busy, l->tx_bytes, l->q_bytes, p[i].air_us,
			qos, coexist(r,reason), l->cov.percent, l->cov.count, r->share, p[i].filled, l->bypass);
	}
	for (i = 0; i < BH_PORTS; i++)
		if (series[i].last != now) series[i].last = 0;
	bh_idle.qos = qos;
	bh_idle_observe_full(p, n, rows, ports, now);
	rc = 0;
done:
	free(tb);
	return rc;
}

static int bh_tick_or_idle(FILE *out, int *nl_fd) __attribute__((noinline));
static int bh_tick_or_idle(FILE *out, int *nl_fd)
{
	int64_t now;
	int was_backed_off = bh_idle.backed_off;
	int wrap_detected = 0;
	int rc;
	if (nl_fd && *nl_fd >= 0 && bh_netlink_drain(nl_fd)) {
		bh_idle.dirty = 1;
		bh_idle.stable_rounds = 0U;
	}
	now = now_us();
	if (bh_idle_check_quiet(now, &wrap_detected)) {
		bh_idle.backed_off = 1;
		return bh_idle_write_cached_report(out, now);
	}
	bh_idle.backed_off = 0;
	bh_idle_rebase_links(now, was_backed_off, wrap_detected);
	bh_idle_wake_active = was_backed_off;
	rc = tick(out);
	bh_idle_wake_active = 0;
	return rc;
}
static int lease(void)
{
	struct stat held, path;
	if (fstat(8, &held) || stat(BH_STATE ".lease", &path) ||
	    !S_ISREG(held.st_mode) || held.st_ino != path.st_ino ||
	    held.st_dev != path.st_dev || flock(8, LOCK_EX|LOCK_NB))
		return 0;
	if (fcntl(8, F_SETFD, FD_CLOEXEC) < 0)
		return 0;
	return 1;
}
int main(int argc, char **argv)
{
	int rc = 0;
	sigset_t unblocked;
	if (argc != 2 || !lease()) return 1;
	umask(077);
	sigemptyset(&unblocked);
	sigprocmask(SIG_SETMASK, &unblocked, NULL);
	signal(SIGALRM, SIG_DFL);
	alarm(12);
	if (!strcmp(argv[1],"cleanup")) {
		bh_accel_cleanup();
		if (bh_qcleanup()) return 1;
		unlink(RECOVERY);
		unlink(PID_PATH);
		unlink(REPORT);
		return 0;
	}
	if (strcmp(argv[1], "run")) return 1;
	(void)setpriority(PRIO_PROCESS, 0, 5);
	/* A stalled worker may die after the shutdown deadline. Retain a
	 * cleanup-only request even if auto was paused during shutdown. */
	int marker = open(RECOVERY, O_CREAT|O_WRONLY|O_NOFOLLOW|O_CLOEXEC, 0600);
	if (marker < 0) return 1;
	close(marker);
	signal(SIGTERM, halt);
	signal(SIGINT, halt);
	signal(SIGHUP, halt);
	bh_accel_cleanup();
	if (bh_qcleanup()) rc = 1;
	int nl_fd = bh_netlink_open();
	while (!rc && running()) {
		int64_t next = now_us() + PERIOD*1000;
		FILE *out;
		alarm(12);
		out = fopen(REPORT ".new", "w");
		if (!out) { rc = 1; break; }
		rc = bh_tick_or_idle(out, &nl_fd);
		if (fclose(out) || rc || rename(REPORT ".new", REPORT)) { rc = 1; break; }
		while (running()) {
			int64_t left = next - now_us();
			int wait_ms;
			if (left <= 0) break;
			wait_ms = left > 400000 ? 400 : (int)(left/1000+1);
			if (nl_fd >= 0) {
				struct pollfd pfd = { .fd = nl_fd, .events = POLLIN };
				int pr = poll(&pfd, 1, wait_ms);
				if (pr > 0) {
					if (pfd.revents & (POLLHUP | POLLNVAL)) {
						close(nl_fd);
						nl_fd = -1;
						bh_idle.dirty = 1;
						bh_idle.stable_rounds = 0U;
					} else if ((pfd.revents & (POLLIN | POLLERR)) &&
					           bh_netlink_drain(&nl_fd)) {
						bh_idle.dirty = 1;
						bh_idle.stable_rounds = 0U;
						if (bh_idle.backed_off &&
						    (now_us() - bh_idle.last_full_us) >= BH_NETLINK_MIN_WAKE_US)
							break;
					}
				}
			} else {
				poll(NULL, 0, wait_ms);
			}
		}
	}
	if (nl_fd >= 0) close(nl_fd);
	alarm(6);
	bh_accel_cleanup();
	if (bh_qcleanup()) rc = 1;
	else unlink(RECOVERY);
	if (rc) syslog(LOG_WARNING,"bt10-bhd: queue or state error, check wireless egress");
	unlink(REPORT);
	unlink(REPORT ".new");
	unlink(PID_PATH);
	return rc;
}
