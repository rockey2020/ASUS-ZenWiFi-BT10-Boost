/* One controller per proven wireless TX queue. The radio and WAN schedulers
 * keep ownership of TID selection, packet marks, acceleration and WAN QoS. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <arpa/inet.h>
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
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <syslog.h>
#include <time.h>
#include <unistd.h>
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
#define PID_PATH BH_STATE ".auto.pid"
#define REPORT BH_STATE ".status"
#define RECOVERY BH_STATE ".recover"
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
static void sample_peers(const struct bh_port *p, int n, int *delay)
{
	int i, j, waiting = 0, fd, packets = 0;
	struct pollfd poller;
	struct in_addr ip[BH_PORTS] = {{0}};
	int64_t start[BH_PORTS] = {0}, end, now;
	struct echo req = { .type = 8, .id = htons(getpid()) };
	uint8_t buf[256];

	for (i = 0; i < n; ++i) delay[i] = -1;
	if (!n) return;
	fd = socket(AF_INET, SOCK_RAW | SOCK_NONBLOCK | SOCK_CLOEXEC, IPPROTO_ICMP);
	if (fd < 0) return;
	if (setsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE, "br0", 4)) goto out;
	end = now_us() + 400000;
	req.cookie[0] = (uint32_t)end;
	req.cookie[1] = (uint32_t)(end >> 32);
	for (i = 0; i < n; ++i) {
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
		if (i >= n || !start[i] || rep.type || rep.code || rep.id != req.id ||
		    memcmp(&ip[i], buf + 12, 4) || memcmp(req.cookie, rep.cookie, sizeof(rep.cookie)) ||
		    checksum(&rep, sizeof(rep))) continue;
		delay[i] = (int)(now_us() - start[i]);
		start[i] = 0;
		waiting--;
	}
	for (i = 1; i < n; ++i)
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
 * - While observing (no link has rate > 0), keep Archer/FlowCache/PKTFWD 100% enabled.
 * - When congestion shaping activates on <bh_dev>, insert private ebtables nat chain
 *   BT10_BH_SKIP (-o <bh_dev> -j SKIPLOG, 0 skb->mark bits -> zero sing-box conflict),
 *   set /proc/pktfwd_{dhd,wl}/enable = 0, and flush FlowCache only for <bh_dev>.
 * - Self-heal POSTROUTING -> BT10_BH_SKIP if qos.c/lan.c runs ebtables -t nat -F.
 * - Immediately remove BT10_BH_SKIP and restore pktfwd=1 upon returning to observing,
 *   withdrawal, daemon exit, or cleanup. */
static int accel_bypass_active;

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

#ifndef BH_ACCEL_TEST
static int exec_tool(char *const argv[])
{
	pid_t pid = fork();
	int status = 0;
	if (pid < 0) return -1;
	if (!pid) {
		int nullfd = open("/dev/null", O_RDWR);
		if (nullfd >= 0) {
			dup2(nullfd, STDIN_FILENO);
			dup2(nullfd, STDOUT_FILENO);
			dup2(nullfd, STDERR_FILENO);
			if (nullfd > 2) close(nullfd);
		}
		execv(argv[0], argv);
		_exit(127);
	}
	while (waitpid(pid, &status, 0) < 0)
		if (errno != EINTR) return -1;
	return WIFEXITED(status) && WEXITSTATUS(status) == 0 ? 0 : -1;
}

static int ebt_has_jump(void)
{
	int pfd[2], found = 0, status = 0;
	pid_t pid;
	char buf[4096];
	size_t used = 0;
	if (pipe2(pfd, O_CLOEXEC)) return 0;
	pid = fork();
	if (pid < 0) { close(pfd[0]); close(pfd[1]); return 0; }
	if (!pid) {
		int nullfd = open("/dev/null", O_RDWR);
		close(pfd[0]);
		if (nullfd >= 0) {
			dup2(nullfd, STDIN_FILENO);
			dup2(nullfd, STDERR_FILENO);
			if (nullfd > 2) close(nullfd);
		}
		dup2(pfd[1], STDOUT_FILENO);
		close(pfd[1]);
		char *argv[] = { BH_EBTABLES, "-t", "nat", "-L", "POSTROUTING", NULL };
		execv(argv[0], argv);
		_exit(127);
	}
	close(pfd[1]);
	while (used + 1 < sizeof(buf)) {
		ssize_t n = read(pfd[0], buf + used, sizeof(buf) - 1 - used);
		if (n < 0 && errno == EINTR) continue;
		if (n <= 0) break;
		used += (size_t)n;
	}
	close(pfd[0]);
	buf[used] = 0;
	while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
	if (WIFEXITED(status) && WEXITSTATUS(status) == 0 && strstr(buf, "-j " BH_SKIP_CHAIN))
		found = 1;
	return found;
}

static void pktfwd_write(const char *path, int enable)
{
	int fd = open(path, O_WRONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0) return;
	const char *val = enable ? "1\n" : "0\n";
	ssize_t wr = write(fd, val, 2);
	(void)wr;
	close(fd);
}

static void pktfwd_set(int enable)
{
	pktfwd_write(BH_PKTFWD_DHD, enable);
	pktfwd_write(BH_PKTFWD_WL, enable);
}

static void fc_flush_if(const char *dev)
{
	if (!valid_bh_dev(dev)) return;
	char *argv[] = { BH_FC, "flush", "--if", (char *)dev, NULL };
	exec_tool(argv);
}

static void ebt_apply_rules(const char *const devs[], int ndev)
{
	char *mk[] = { BH_EBTABLES, "-t", "nat", "-N", BH_SKIP_CHAIN, "-P", "RETURN", NULL };
	char *fl[] = { BH_EBTABLES, "-t", "nat", "-F", BH_SKIP_CHAIN, NULL };
	char *ins[] = { BH_EBTABLES, "-t", "nat", "-I", "POSTROUTING", "1", "-j", BH_SKIP_CHAIN, NULL };
	exec_tool(mk);
	exec_tool(fl);
	for (int i = 0; i < ndev; i++) {
		if (!valid_bh_dev(devs[i])) continue;
		char *add[] = { BH_EBTABLES, "-t", "nat", "-A", BH_SKIP_CHAIN,
				"-o", (char *)devs[i], "-j", "SKIPLOG", NULL };
		exec_tool(add);
	}
	if (!ebt_has_jump())
		exec_tool(ins);
}

static void ebt_teardown(void)
{
	char *del[] = { BH_EBTABLES, "-t", "nat", "-D", "POSTROUTING", "-j", BH_SKIP_CHAIN, NULL };
	char *fl[] = { BH_EBTABLES, "-t", "nat", "-F", BH_SKIP_CHAIN, NULL };
	char *rm[] = { BH_EBTABLES, "-t", "nat", "-X", BH_SKIP_CHAIN, NULL };
	for (int i = 0; i < 8; i++)
		if (exec_tool(del)) break;
	exec_tool(fl);
	exec_tool(rm);
}
#else
static int ebt_has_jump(void);
static void pktfwd_set(int enable);
static void fc_flush_if(const char *dev);
static void ebt_apply_rules(const char *const devs[], int ndev);
static void ebt_teardown(void);
#endif

static void bh_accel_cleanup(void)
{
	ebt_teardown();
	pktfwd_set(1);
	accel_bypass_active = 0;
}

static void bh_accel_sync(const char *flush_dev)
{
	const char *devs[BH_PORTS];
	int ndev = 0;
	for (int i = 0; i < BH_PORTS; i++) {
		if (!links[i].rate || !valid_bh_dev(links[i].port.dev)) continue;
		int dup = 0;
		for (int j = 0; j < ndev; j++)
			if (!strcmp(devs[j], links[i].port.dev)) { dup = 1; break; }
		if (!dup) devs[ndev++] = links[i].port.dev;
	}
	if (!ndev) {
		if (accel_bypass_active)
			bh_accel_cleanup();
		return;
	}
	ebt_apply_rules(devs, ndev);
	pktfwd_set(0);
	accel_bypass_active = 1;
	if (flush_dev && valid_bh_dev(flush_dev))
		fc_flush_if(flush_dev);
}

static void bh_accel_heal(void)
{
	const char *devs[BH_PORTS];
	int ndev = 0;
	if (!accel_bypass_active) return;
	for (int i = 0; i < BH_PORTS; i++)
		if (links[i].rate && valid_bh_dev(links[i].port.dev))
			devs[ndev++] = links[i].port.dev;
	if (!ndev) {
		bh_accel_cleanup();
		return;
	}
	if (ebt_has_jump()) return;
	/* qos.c / lan.c ran ebtables -t nat -F: re-establish BT10_BH_SKIP,
	 * flush FlowCache on each active backhaul device, and grant 1 grace window. */
	ebt_apply_rules(devs, ndev);
	pktfwd_set(0);
	for (int i = 0; i < BH_PORTS; i++) {
		if (!links[i].rate || !valid_bh_dev(links[i].port.dev)) continue;
		fc_flush_if(links[i].port.dev);
		links[i].flush_grace = 1;
	}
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

static int rtt_tail(const struct bh_port *p, int delay, int64_t now, int *count)
{
	int i, j, slot = 0, v[RTT_DEPTH], n = 0;
	struct rtt_series *r;
	for (i = 0; i < BH_PORTS; i++) {
		if (series[i].last && continuous(&series[i].key, p)) { slot = i; break; }
		if (series[i].last < series[slot].last) slot = i;
	}
	r = &series[slot];
	if (i == BH_PORTS || r->last > now || now - r->last > 6000000) {
		memset(r, 0, sizeof(*r));
	}
	r->key = *p;
	if (r->last != now && delay > 0 && delay <= 400000) {
		r->time[r->pos] = now;
		r->delay[r->pos] = delay;
		r->pos = (r->pos+1) % RTT_DEPTH;
	}
	r->last = now;
	for (i = 0; i < RTT_DEPTH; i++) {
		if (!r->time[i] || now-r->time[i] > 30000000) continue;
		for (j=n; j && v[j-1]>r->delay[i]; j--) v[j] = v[j-1];
		v[j] = r->delay[i];
		n++;
	}
	*count = n;
	if (n < 5 || delay <= 0 || delay > 400000) return -1;
	i = 95*(n-1);
	return v[i/100] + (v[i/100+1]-v[i/100])*(i%100)/100;
}
static int counters(const struct bh_port *p, uint64_t *tx, uint64_t *rx)
{
	int i;
	if (if_nametoindex(p->dev) != p->index) return -1;
	for (i = 0; i <= 1; ++i) {
		unsigned long long v;
		char path[160];
		FILE *f;
		snprintf(path, sizeof(path), BH_SYS "/%s/statistics/%cx_bytes", p->dev, i ? 'r' : 't');
		f = fopen(path, "r");
		if (!f) return -1;
		if (fscanf(f, "%llu", &v) != 1) { fclose(f); return -1; }
		fclose(f);
		if (i) *rx = v; else *tx = v;
	}
	return 0;
}
static unsigned speed(uint64_t a, uint64_t b, unsigned ms)
{
	if (b < a || !ms || (b-a) > 2500000ULL*ms) return UINT_MAX;
	return (unsigned)((b-a)*8/ms);
}
static int drop(struct link *l)
{
	int was_shaped = l->rate != 0;
	if (l->rate && bh_qdrop(l->port.dev, l->port.index)) return -1;
	memset(l, 0, sizeof(*l));
	if (was_shaped) bh_accel_sync(NULL);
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
			bh_accel_sync(NULL);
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
				bh_accel_sync(NULL);
				return "cooldown";
			}
			l->rate = rate;
			if (activating) {
				/* Activate Mode B bypass (BT10_BH_SKIP + pktfwd=0 + fc flush)
				 * before rebasing counters, plus 1-window flush_grace. */
				bh_accel_sync(p->dev);
				struct bh_qstat q = {0};
				if (bh_qread(p->dev,p->index,&q) || !q.owned || q.rate != rate ||
				    counters(p,&l->tx,&l->rx)) {
					if (bh_qdrop(p->dev,p->index)) return "withdraw-failed";
					memset(&l->ctrl,0,sizeof(l->ctrl));
					l->ctrl.reason = "queue";
					l->ctrl.wait_ms = 60000;
					l->last = l->rate = l->flush_grace = 0;
					bh_accel_sync(NULL);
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
	int samples, tail, share;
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
	if (!strcmp(reason,"queue")) return 0;
	if (r->s.rate && !strcmp(reason,"coverage")) return 4;
	if (!strcmp(reason,"interface")) return -1;
	if (!r->l->rate) return 1;
	return r->l->cov.streak >= 2 ? 2 : 3;
}

static int tick(FILE *out)
{
	struct bh_port p[BH_PORTS] = {0};
	struct observation rows[BH_PORTS] = {0};
	int delay[BH_PORTS], i, j, k, n = bh_discover(p, BH_PORTS);
	int64_t now;
	int ports = 0, qos = qos_mode();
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
		if (i == n && drop(l)) return -1;
	}
	bh_accel_heal();
	sample_peers(p, n, delay);
	now = now_us();
	for (i = 0; i < n && running(); i++) {
		struct observation *r = rows+i;
		if (!p[i].index && !p[i].observe) continue;
		r->tail = rtt_tail(&p[i], delay[i], now, &r->samples);
		if (p[i].observe) continue;
		for (j = 0; j < BH_PORTS; j++) if (same(&links[j].port, &p[i])) break;
		if (j == BH_PORTS)
			for (j = 0; j < BH_PORTS && links[j].port.index; j++) {}
		if (j == BH_PORTS) return -1;
		ports++;
		r->l = &links[j];
		r->l->port = p[i];
		r->share = r->s.air_busy = r->s.retry = -1;
		r->result = measure(r->l, delay[i], &r->s, now);
		if (r->result && !strcmp(r->result,"owner-changed")) return -1;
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
		best->result = apply(best->l, &best->s);
		if (!strcmp(best->result,"apply-failed") || !strcmp(best->result,"withdraw-failed")) return -1;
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
		reason = l->ctrl.reason;
		if (!strcmp(result, "warming")) reason = "warming";
		if (!strcmp(result, "conflict") || !strcmp(result, "interface-changed")) {
			reason = !strcmp(result, "conflict") ? "queue" : "interface";
			if (drop(l)) return -1;
			l->coverage = l->local_busy = l->cov.percent = -1;
			l->tx_bytes = l->q_bytes = l->bypass = -1;
		}
		if (!reason) reason = "invalid";
		fprintf(out, "%s dev=%s links=%u group=%s state=%s tx_kbit=%u rx_kbit=%u "
			"q_kbit=%u rtt_us=%d backlog=%u drops=%u dt_ms=%u retry=%d prev_kbit=%u rate_kbit=%u air_busy=%d saved_kbit=%u "
			"coverage_pct=%d reason=%s active_mask=%u rtt_p95_us=%d rtt_n=%d local_busy=%d "
			"tx_bytes=%lld q_bytes=%lld air_us=%d qos=%d coexist=%d cov30=%d cov_n=%d share_pct=%d filled=%u direct=%lld\n",
			p[i].down ? "down" : "up", p[i].dev, p[i].links, p[i].group,
			result, s.tx, s.rx, s.qtx, delay[i], s.backlog, s.drops, s.dt_ms, s.retry, s.rate, l->rate,
			s.air_busy, l->ctrl.safe, l->coverage, reason, p[i].active_mask,
			r->tail, r->samples, l->local_busy, l->tx_bytes, l->q_bytes, p[i].air_us,
			qos, coexist(r,reason), l->cov.percent, l->cov.count, r->share, p[i].filled, l->bypass);
	}
	for (i = 0; i < BH_PORTS; i++)
		if (series[i].last != now) series[i].last = 0;
	return 0;
}
static int lease(void)
{
	struct stat held, path;
	return !fstat(8, &held) && !stat(BH_STATE ".lease", &path) &&
		S_ISREG(held.st_mode) && held.st_ino == path.st_ino &&
		held.st_dev == path.st_dev && !flock(8, LOCK_EX|LOCK_NB);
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
	while (!rc && running()) {
		int64_t next = now_us() + PERIOD*1000;
		FILE *out;
		alarm(12);
		out = fopen(REPORT ".new", "w");
		if (!out) { rc = 1; break; }
		rc = tick(out);
		if (fclose(out) || rc || rename(REPORT ".new", REPORT)) { rc = 1; break; }
		while (running()) {
			int64_t left = next - now_us();
			if (left <= 0) break;
			poll(NULL, 0, left > 400000 ? 400 : (int)(left/1000+1));
		}
	}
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
