/*
 * BT10 backhaul qdiscs. Use rtnetlink directly: no tc text rounding, shell,
 * global QoS switches, or interface-name lookup during a mutation.
 * The caller holds the daemon lock across recovery and normal operation.
 */
#ifndef _FILE_OFFSET_BITS
#define _FILE_OFFSET_BITS 64
#endif
#include "bt10_bh_queue.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <net/if.h>
#include <linux/gen_stats.h>
#include <linux/pkt_sched.h>
#include <linux/rtnetlink.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define ROOT_ID 0xb7200000U
#define CLASS_ID (ROOT_ID | 1U)
#define LEAF_ID 0xb7210000U
#define EGRESS_ID TC_H_MAKE(TC_H_CLSACT, TC_H_MIN_EGRESS)
#define QUANTUM 1514U
#define LIMIT 4096U
#define MAX_RATE 10000000U
#define ADD_FLAGS (NLM_F_CREATE | NLM_F_EXCL)
#define PREFIX "bt10-bhq."
#ifndef BH_QUEUE_TEST
#define RUN_DIR "/var/run"
#endif

/* Intent is recorded before creating the root or changing a rate. During
 * recovery either side of a pending rate update is a valid observation. */
struct journal {
	unsigned tag, rate, previous, ready;
};

struct view {
	unsigned index, tag, rate;
	int root, plain, leaf, fifo, clsact, blocked, foreign;
	struct bh_qstat stats;
};

struct request {
	struct nlmsghdr h;
	struct tcmsg t;
	unsigned char data[256];
};

static void init(struct request *r, unsigned index, int type, unsigned parent,
                 unsigned handle, unsigned flags)
{
	memset(r, 0, sizeof(*r));
	r->h.nlmsg_len = NLMSG_LENGTH(sizeof(r->t));
	r->h.nlmsg_type = type;
	r->h.nlmsg_seq = 1; /* one request per socket */
	r->h.nlmsg_flags = NLM_F_REQUEST | flags;
	r->t.tcm_ifindex = index;
	r->t.tcm_parent = parent;
	r->t.tcm_handle = handle;
}

/* Builders below use fixed-size attributes only. */
static struct rtattr *put(struct request *r, unsigned type, const void *p, unsigned n)
{
	unsigned off = r->h.nlmsg_len;
	if (off > sizeof(*r) - RTA_SPACE(0) || RTA_SPACE(n) > sizeof(*r) - off)
		return NULL;
	struct rtattr *a = (void *)((char *)r + off);
	a->rta_type = type;
	a->rta_len = RTA_LENGTH(n);
	if (n)
		memcpy(RTA_DATA(a), p, n);
	r->h.nlmsg_len = off + RTA_SPACE(n);
	return a;
}

static void end_nest(struct request *r, struct rtattr *a)
{
	if (!a)
		return;
	unsigned off = (unsigned)((char *)a - (char *)r);
	if (off <= sizeof(*r) - sizeof(*a))
		((struct rtattr *)((char *)r + off))->rta_len = (char *)r + r->h.nlmsg_len - (char *)a;
}

static const struct rtattr *find_attr(const void *p, int len, unsigned type)
{
	const struct rtattr *a = p;
	for (; RTA_OK(a, len); a = RTA_NEXT(a, len))
		if ((a->rta_type & NLA_TYPE_MASK) == type)
			return a;
	return NULL;
}

static int field(const struct rtattr *nest, unsigned type, void *out, unsigned n)
{
	const struct rtattr *a;
	if (!nest)
		return -1;
	a = find_attr(RTA_DATA(nest), RTA_PAYLOAD(nest), type);
	if (!a || RTA_PAYLOAD(a) < n)
		return -1;
	memcpy(out, RTA_DATA(a), n); /* a 64-bit counter may only be 4-byte aligned */
	return 0;
}

static int counters(const struct rtattr *stats, struct bh_qstat *out)
{
	struct gnet_stats_queue q;
	if (field(stats, TCA_STATS_BASIC, &out->bytes, sizeof(out->bytes)) ||
	    field(stats, TCA_STATS_QUEUE, &q, sizeof(q)))
		return -1;
	out->counted = 1;
	out->backlog = q.backlog;
	out->drops = q.drops;
	return 0;
}

/* Linux 4.19 PSCHED_SHIFT=6. Allow ~1 ms of tokens plus one frame,
 * equivalent to the BT10 kernel's 1000 Hz tick. */
static unsigned burst(unsigned bytes_sec)
{
	return ((uint64_t)(bytes_sec / 1000 + 1600) * 15625000U) / bytes_sec;
}

/* Scale HTB quantum at >= 2 Gbps (3028..4542) to reduce token-loop overhead
 * on high-throughput Wi-Fi 7 backhauls while keeping fq_codel leaf at 1514. */
static unsigned htb_quantum(unsigned rate_kbit)
{
	if (rate_kbit >= 5000000U)
		return 4542U;
	if (rate_kbit >= 2000000U)
		return 3028U;
	return QUANTUM;
}

static int matching_leaf(const struct rtattr *opts)
{
	unsigned i, n;
	static const unsigned expected[][2] = {
		{ TCA_FQ_CODEL_LIMIT, LIMIT }, { TCA_FQ_CODEL_QUANTUM, QUANTUM },
		{ TCA_FQ_CODEL_ECN, 1 }, { TCA_FQ_CODEL_FLOWS, 1024 },
		{ TCA_FQ_CODEL_DROP_BATCH_SIZE, 64 }, { TCA_FQ_CODEL_MEMORY_LIMIT, 32U << 20 }
	};
	for (i = 0; i < sizeof(expected) / sizeof(*expected); i++)
		if (field(opts, expected[i][0], &n, sizeof(n)) || n != expected[i][1])
			return 0;
	/* CoDel's internal 1024 ns ticks truncate microseconds on dump. */
	if (field(opts, TCA_FQ_CODEL_TARGET, &n, sizeof(n)) || n < 4999 || n > 5000 ||
	    field(opts, TCA_FQ_CODEL_INTERVAL, &n, sizeof(n)) || n < 99999 || n > 100000)
		return 0;
	return !find_attr(RTA_DATA(opts), RTA_PAYLOAD(opts), TCA_FQ_CODEL_CE_THRESHOLD);
}

static int parse(struct view *v, const struct nlmsghdr *h)
{
	const struct tcmsg *t = NLMSG_DATA(h);
	const struct rtattr *kind, *opts, *stats;
	const char *name;
	int len;
	if (h->nlmsg_len < NLMSG_LENGTH(sizeof(*t)))
		return -1;
	/* A qdisc dump includes unrelated netdevs even when an index was sent. */
	if ((unsigned)t->tcm_ifindex != v->index)
		return 0;
	if (h->nlmsg_type == RTM_NEWTFILTER)
		return -1;
	len = TCA_PAYLOAD(h);
	kind = find_attr(TCA_RTA(t), len, TCA_KIND);
	opts = find_attr(TCA_RTA(t), len, TCA_OPTIONS);
	stats = find_attr(TCA_RTA(t), len, TCA_STATS2);
	if (!kind || !memchr(RTA_DATA(kind), 0, RTA_PAYLOAD(kind)))
		return -1;
	name = RTA_DATA(kind);
	if (h->nlmsg_type == RTM_NEWTCLASS) {
		struct tc_htb_opt c;
		if (v->rate || strcmp(name, "htb") || t->tcm_handle != CLASS_ID ||
		    t->tcm_parent != TC_H_ROOT || t->tcm_info != (v->leaf ? LEAF_ID : 0) ||
		    field(opts, TCA_HTB_PARMS, &c, sizeof(c)) ||
		    !c.rate.rate || c.rate.rate % 125 || c.rate.rate != c.ceil.rate ||
		    c.level || c.prio || c.quantum != htb_quantum(c.rate.rate / 125) ||
		    c.rate.overhead ||
		    c.ceil.overhead || c.rate.mpu || c.ceil.mpu ||
		    c.buffer != burst(c.rate.rate) || c.cbuffer != c.buffer)
			return -1;
		v->rate = c.rate.rate / 125;
		return 0;
	}
	if (h->nlmsg_type != RTM_NEWQDISC)
		return -1;
	if (t->tcm_parent == TC_H_INGRESS && t->tcm_handle == 0xffff0000U) {
		if (!strcmp(name, "ingress"))
			return 0;
		if (!strcmp(name, "clsact")) {
			v->clsact = 1;
			v->blocked = !!find_attr(TCA_RTA(t), len, TCA_EGRESS_BLOCK);
			return 0;
		}
	}
	if (t->tcm_parent == TC_H_ROOT) {
		struct tc_htb_glob g;
		if (v->root++)
			return -1;
		if (!t->tcm_handle && (!strcmp(name, "fq") || !strcmp(name, "noqueue") ||
		    !strcmp(name, "pfifo_fast") || !strcmp(name, "fq_codel"))) {
			v->plain = 1;
			return !strcmp(name, "noqueue") ? 0 : counters(stats, &v->stats);
		}
		if (t->tcm_handle != ROOT_ID || strcmp(name, "htb")) {
			v->foreign = 1;
			return 0;
		}
		if (field(opts, TCA_HTB_INIT, &g, sizeof(g)) || g.defcls != 1)
			return -1;
		v->tag = g.rate2quantum;
		v->stats.direct = g.direct_pkts;
		return 0;
	}
	if (t->tcm_parent == CLASS_ID && !v->leaf && !v->fifo) {
		/* HTB creates a transient handle-zero pfifo when adding a class. */
		if (!t->tcm_handle && !strcmp(name, "pfifo")) {
			v->fifo = 1;
			return 0;
		}
		if (t->tcm_handle == LEAF_ID && !strcmp(name, "fq_codel") && matching_leaf(opts)) {
			v->leaf = 1;
			return counters(stats, &v->stats);
		}
	}
	v->foreign = 1;
	return 0;
}

#ifndef BH_QUEUE_TEST
static int64_t millis(void)
{
	struct timespec ts;
	if (clock_gettime(CLOCK_MONOTONIC, &ts))
		return -1;
	return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static int exchange(struct request *r, struct view *v)
{
	struct sockaddr_nl peer = { .nl_family = AF_NETLINK };
	struct pollfd p = { .fd = -1, .events = POLLIN };
	union { struct nlmsghdr align; char data[32768]; } *buf = NULL;
	int64_t start = millis();
	int rc = -1;
	if (start < 0)
		return -1;
	buf = malloc(sizeof(*buf));
	if (!buf)
		return -1;
	p.fd = socket(AF_NETLINK, SOCK_RAW | SOCK_CLOEXEC | SOCK_NONBLOCK, NETLINK_ROUTE);
	if (p.fd < 0)
		goto out;
	if (sendto(p.fd, r, r->h.nlmsg_len, 0, (struct sockaddr *)&peer, sizeof(peer))
	    != (ssize_t)r->h.nlmsg_len)
		goto out;
	for (;;) {
		socklen_t size = sizeof(peer);
		struct nlmsghdr *h;
		int n, wait;
		int64_t elapsed = millis() - start;
		if (elapsed < 0 || elapsed >= 250)
			break;
		wait = poll(&p, 1, 250 - elapsed);
		if (wait < 0 && errno == EINTR)
			continue;
		if (wait != 1 || p.revents != POLLIN)
			break;
		n = recvfrom(p.fd, buf->data, sizeof(buf->data), MSG_TRUNC, (struct sockaddr *)&peer, &size);
		if (n <= 0 || (unsigned)n > sizeof(buf->data) || size != sizeof(peer) || peer.nl_pid)
			break;
		for (h = &buf->align; NLMSG_OK(h, n); h = NLMSG_NEXT(h, n)) {
			if (h->nlmsg_seq != r->h.nlmsg_seq || (h->nlmsg_flags & NLM_F_DUMP_INTR))
				goto out;
			if (h->nlmsg_type == NLMSG_DONE || h->nlmsg_type == NLMSG_ERROR) {
				int error;
				if (h->nlmsg_len < NLMSG_LENGTH(sizeof(error)) ||
				    (h->nlmsg_type == NLMSG_DONE) != !!v)
					goto out;
				memcpy(&error, NLMSG_DATA(h), sizeof(error));
				if (error <= 0)
					rc = error;
				goto out;
			}
			if (!v || parse(v, h))
				goto out;
		}
		if (n)
			break;
	}
out:
	if (p.fd >= 0)
		close(p.fd);
	free(buf);
	return rc;
}
#else
/* Offline fixtures replace transport, never open a network socket. */
static int exchange(struct request *, struct view *);
#endif

static int dump(struct view *v, int type, unsigned parent)
{
	struct request r;
	init(&r, v->index, type, parent, 0, NLM_F_DUMP);
	return exchange(&r, v);
}

/* Independent ingress (including clsact ingress) is not part of the root.
 * A clsact egress program vetoes shaping, but never vetoes withdrawing it.
 * HTB/class/leaf filters are different: deleting HTB would destroy those. */
static int inspect(unsigned index, const struct journal *j, struct view *v, int dropping)
{
	memset(v, 0, sizeof(*v));
	v->index = index;
	if (dump(v, RTM_GETQDISC, 0) || !v->root)
		return -1;
	if (v->tag != j->tag || (v->plain && j->tag) || (!v->plain && !v->tag))
		return dropping ? 1 : -1; /* root gone or replaced */
	if (v->foreign || (!dropping && (v->blocked ||
	    (v->clsact && dump(v, RTM_GETTFILTER, EGRESS_ID)))))
		return -1;
	if (v->plain)
		return (v->leaf || v->fifo || dump(v, RTM_GETTFILTER, 0)) ? -1 : 0;
	/* Restrict the class dump to HTB. FQ-CoDel reports dynamic per-flow
	 * pseudo-classes under its own major, which are not tc configuration. */
	if (dump(v, RTM_GETTCLASS, ROOT_ID) || dump(v, RTM_GETTFILTER, ROOT_ID) ||
	    (v->rate && dump(v, RTM_GETTFILTER, CLASS_ID)) ||
	    (v->leaf && dump(v, RTM_GETTFILTER, LEAF_ID)))
		return -1;
	if ((v->rate && v->rate != j->rate && v->rate != j->previous) ||
	    ((j->ready || v->leaf) && (!v->rate || !v->leaf)))
		return -1;
	v->stats.owned = 1;
	v->stats.rate = v->rate;
	return 0;
}

/* A foreign service may have taken over while classes/filters were being
 * dumped. Recheck the installation tag immediately before mutating HTB. */
static int unchanged(const struct view *before)
{
	struct view v = { .index = before->index };
	return !dump(&v, RTM_GETQDISC, 0) && v.root && !v.foreign &&
	       v.tag == before->tag && v.leaf == before->leaf && v.fifo == before->fifo;
}

static int root_op(unsigned index, unsigned tag, int add)
{
	struct request r;
	struct tc_htb_glob g = { .version = TC_HTB_PROTOVER, .defcls = 1, .rate2quantum = tag };
	init(&r, index, add ? RTM_NEWQDISC : RTM_DELQDISC, TC_H_ROOT, ROOT_ID,
	     NLM_F_ACK | (add ? ADD_FLAGS : 0));
	/* The kernel also checks kind and handle on delete. */
	put(&r, TCA_KIND, "htb", sizeof("htb"));
	if (add) {
		struct rtattr *opt = put(&r, TCA_OPTIONS, NULL, 0);
		put(&r, TCA_HTB_INIT, &g, sizeof(g));
		end_nest(&r, opt);
	}
	return exchange(&r, NULL);
}

static int class_op(unsigned index, unsigned rate, int add)
{
	struct request r;
	struct rtattr *opt;
	struct tc_htb_opt c = { 0 };
	/* An explicit quantum overrides the r2q calculation. This leaves a
	 * per-installation tag in the root, even across a daemon crash. */
	c.quantum = htb_quantum(rate);
	c.rate.rate = c.ceil.rate = rate * 125;
	c.rate.linklayer = c.ceil.linklayer = TC_LINKLAYER_ETHERNET;
	c.buffer = c.cbuffer = burst(c.rate.rate);
	init(&r, index, RTM_NEWTCLASS, TC_H_ROOT, CLASS_ID, NLM_F_ACK | (add ? ADD_FLAGS : 0));
	put(&r, TCA_KIND, "htb", sizeof("htb"));
	opt = put(&r, TCA_OPTIONS, NULL, 0);
	put(&r, TCA_HTB_PARMS, &c, sizeof(c));
	end_nest(&r, opt);
	return exchange(&r, NULL);
}

static int leaf_add(unsigned index)
{
	struct request r;
	struct rtattr *opt;
	unsigned quantum = QUANTUM, limit = LIMIT;
	init(&r, index, RTM_NEWQDISC, CLASS_ID, LEAF_ID, NLM_F_ACK | ADD_FLAGS);
	put(&r, TCA_KIND, "fq_codel", sizeof("fq_codel"));
	opt = put(&r, TCA_OPTIONS, NULL, 0);
	put(&r, TCA_FQ_CODEL_QUANTUM, &quantum, sizeof(quantum));
	put(&r, TCA_FQ_CODEL_LIMIT, &limit, sizeof(limit));
	end_nest(&r, opt);
	return exchange(&r, NULL);
}

static int valid(const char *dev, unsigned index)
{
	return index && index <= INT_MAX && dev && *dev && strcmp(dev, "br0") &&
	       strcmp(dev, "lo") && if_nametoindex(dev) == index;
}

static void path(char *p, unsigned index)
{
	sprintf(p, RUN_DIR "/" PREFIX "%u", index);
}

static int load(unsigned index, struct journal *j)
{
	char p[96];
	int fd, n;
	unsigned char raw[sizeof(*j) + 1];
	path(p, index);
	memset(j, 0, sizeof(*j));
	fd = open(p, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
	if (fd < 0)
		return errno == ENOENT ? 0 : -1;
	n = read(fd, raw, sizeof(raw));
	close(fd);
	if (n != sizeof(*j))
		return -1;
	memcpy(j, raw, sizeof(*j));
	return (j->tag < 0x40000000U || j->tag > INT_MAX || !j->rate ||
	        j->rate > MAX_RATE || j->previous > MAX_RATE || j->ready > 1) ? -1 : 0;
}

static int save(unsigned index, const struct journal *j, int create)
{
	char p[96], tmp[112];
	int fd, ok;
	path(p, index);
	sprintf(tmp, "%s.new", p);
	/* Only the serialized controller uses this private staging name. */
	unlink(tmp);
	fd = open(tmp, O_WRONLY | O_CREAT | O_CLOEXEC | O_EXCL, 0600);
	if (fd < 0)
		return -1;
	ok = write(fd, j, sizeof(*j)) == sizeof(*j);
	if (close(fd) || !ok || (create ? link(tmp, p) : rename(tmp, p))) {
		unlink(tmp);
		return -1;
	}
	if (create)
		unlink(tmp);
	return 0;
}

int bh_qread(const char *dev, unsigned index, struct bh_qstat *q)
{
	struct journal j;
	struct view v;
	if (!q || !valid(dev, index) || load(index, &j) ||
	    inspect(index, &j, &v, 0) || (v.tag && (!j.ready || !v.leaf)) ||
	    !valid(dev, index))
		return -1;
	*q = v.stats;
	return 0;
}

int bh_qdrop(const char *dev, unsigned index)
{
	struct journal j;
	struct view v;
	int rc;
	char p[96];
	if (!valid(dev, index) || load(index, &j))
		return -1;
	if (!j.tag)
		return 0;
	rc = inspect(index, &j, &v, 1);
	if (rc < 0)
		return -1;
	if (!rc && (!valid(dev, index) || !unchanged(&v) || root_op(index, j.tag, 0) ||
	            inspect(index, &j, &v, 1) != 1))
		return -1;
	path(p, index);
	return unlink(p);
}

int bh_qset(const char *dev, unsigned index, unsigned rate)
{
	struct journal j;
	struct view v;
	int fd, n, add;
	if (!rate || rate > MAX_RATE || !valid(dev, index) ||
	    load(index, &j) || inspect(index, &j, &v, 0))
		return -1;
	add = !j.tag;
	if (add) {
		fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
		if (fd < 0)
			return -1;
		n = read(fd, &j.tag, sizeof(j.tag));
		close(fd);
		if (n != sizeof(j.tag))
			return -1;
		j.tag = (j.tag & 0x3fffffffU) | 0x40000000U;
	} else {
		if (!j.ready || !v.leaf)
			return -1;
		if (v.rate == rate)
			return 0;
	}
	j.previous = v.rate;
	j.rate = rate;
	if (save(index, &j, add))
		return -1;
	if (add && (!valid(dev, index) || root_op(index, j.tag, 1)))
		goto fail;
	if (inspect(index, &j, &v, 0) || (add && (v.rate || v.leaf || v.fifo)) ||
	    (!add && v.rate != j.previous) || !valid(dev, index) || !unchanged(&v) ||
	    class_op(index, rate, add))
		goto fail;
	if (add && (inspect(index, &j, &v, 0) || v.rate != rate || v.leaf ||
	            !valid(dev, index) || !unchanged(&v) || leaf_add(index)))
		goto fail;
	j.ready = 1;
	j.previous = 0;
	if (inspect(index, &j, &v, 0) || v.rate != rate || !valid(dev, index) ||
	    save(index, &j, 0))
		goto fail;
	return 0;
fail:
	bh_qdrop(dev, index);
	return -1;
}

int bh_qcleanup(void)
{
	DIR *d = opendir(RUN_DIR);
	struct dirent *e;
	int rc = 0;
	if (!d)
		return -1;
	for (;;) {
		unsigned long index;
		char *end, dev[IF_NAMESIZE], p[96];
		const char *s;
		errno = 0;
		e = readdir(d);
		if (!e) {
			if (errno)
				rc = -1;
			break;
		}
		s = e->d_name + sizeof(PREFIX) - 1;
		if (strncmp(e->d_name, PREFIX, sizeof(PREFIX) - 1) || *s < '1' || *s > '9')
			continue;
		index = strtoul(s, &end, 10);
		if (*end || index > INT_MAX)
			continue;
		if (if_indextoname(index, dev)) {
			if (bh_qdrop(dev, index))
				rc = -1;
		} else if (errno == ENXIO || errno == ENODEV) {
			/* An unregistered device's qdiscs no longer exist. */
			path(p, index);
			if (unlink(p))
				rc = -1;
		} else {
			rc = -1;
		}
	}
	closedir(d);
	return rc;
}
