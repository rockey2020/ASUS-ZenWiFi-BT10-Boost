/* Synthetic rtnetlink replay. No real netlink socket or interface lookup. */
#define _FILE_OFFSET_BITS 64
#include <assert.h>
#include <setjmp.h>
#include <net/if.h>
static unsigned mock_index(const char *);
static char *mock_name(unsigned, char *);
#define if_nametoindex mock_index
#define if_indextoname mock_name
#define BH_QUEUE_TEST
#define RUN_DIR "."
#include "bt10_bh_queue.c"

#define WL "wl1"
#define WDS "wds0.1.1"
static const char *const names[] = { NULL, WL, WDS, "eth1" };
static struct device {
	unsigned tag, direct;
	struct tc_htb_opt c;
	int leaf, noqueue, ingress, clsact, egress, filter, other_class, other_leaf;
	int fail, malformed, race, captures, adds, changes, deletes, gone, retag, retuned;
} devices[4];
static jmp_buf crashed;
static int crash_on;

static unsigned mock_index(const char *name)
{
	unsigned i;
	for (i = 1; i <= 3; i++)
		if (!devices[i].gone && !strcmp(name, names[i]))
			return i;
	return 0;
}

static char *mock_name(unsigned i, char *p)
{
	if (!i || i > 3 || devices[i].gone) {
		errno = ENXIO;
		return NULL;
	}
	return strcpy(p, names[i]);
}

static void stats(struct request *r, unsigned long long bytes)
{
	struct rtattr *a = put(r, TCA_STATS2, NULL, 0);
	struct gnet_stats_queue q = { .drops = 13, .backlog = 1776 };
	uint32_t basic[3] = { 0 };
	memcpy(basic, &bytes, sizeof(bytes));
	put(r, TCA_STATS_BASIC, basic, sizeof(basic));
	put(r, TCA_STATS_QUEUE, &q, sizeof(q));
	end_nest(r, a);
}

static void kind(struct request *r, const char *s)
{
	put(r, TCA_KIND, s, strlen(s) + 1);
}

static int trees(struct view *v, struct device *d)
{
	struct request r;
	struct rtattr *opt;
	struct tc_htb_glob g = { .defcls = 1, .version = 0x30011, .rate2quantum = d->tag, .direct_pkts = d->direct };
	unsigned limit = LIMIT, quantum = QUANTUM;
	unsigned target = d->retuned ? 20000 : 4999, interval = 99999;
	unsigned flows = 1024, batch = 64, memory = 32 << 20, ecn = 1;
	/* Unrelated (e.g. WAN) qdisc can even use the same root handle. */
	init(&r, 61, RTM_NEWQDISC, TC_H_ROOT, ROOT_ID, 0);
	kind(&r, "htb");
	assert(!parse(v, &r.h));
	if (d->clsact || d->ingress) {
		init(&r, v->index, RTM_NEWQDISC, TC_H_INGRESS, 0xffff0000U, 0);
		kind(&r, d->clsact ? "clsact" : "ingress");
		assert(!parse(v, &r.h));
	}
	init(&r, v->index, RTM_NEWQDISC, TC_H_ROOT, d->tag ? ROOT_ID : 0, 0);
	if (d->tag) {
		kind(&r, "htb");
		opt = put(&r, TCA_OPTIONS, NULL, 0);
		put(&r, TCA_HTB_INIT, &g, sizeof(g));
		end_nest(&r, opt);
	} else {
		kind(&r, d->noqueue ? "noqueue" : "fq");
	}
	if (!d->malformed)
		stats(&r, 65000000001ULL);
	if (parse(v, &r.h))
		return -1;
	if (d->leaf || d->other_leaf) {
		init(&r, v->index, RTM_NEWQDISC, CLASS_ID, LEAF_ID, 0);
		kind(&r, d->other_leaf ? "sfq" : "fq_codel");
		opt = put(&r, TCA_OPTIONS, NULL, 0);
		put(&r, TCA_FQ_CODEL_QUANTUM, &quantum, sizeof(quantum));
		put(&r, TCA_FQ_CODEL_LIMIT, &limit, sizeof(limit));
		put(&r, TCA_FQ_CODEL_TARGET, &target, sizeof(target));
		put(&r, TCA_FQ_CODEL_INTERVAL, &interval, sizeof(interval));
		put(&r, TCA_FQ_CODEL_FLOWS, &flows, sizeof(flows));
		put(&r, TCA_FQ_CODEL_DROP_BATCH_SIZE, &batch, sizeof(batch));
		put(&r, TCA_FQ_CODEL_MEMORY_LIMIT, &memory, sizeof(memory));
		put(&r, TCA_FQ_CODEL_ECN, &ecn, sizeof(ecn));
		end_nest(&r, opt);
		stats(&r, 54000000001ULL);
		return parse(v, &r.h);
	}
	/* The default pfifo is invisible in Linux 4.19. */
	return 0;
}

static int exchange(struct request *r, struct view *v)
{
	unsigned i = r->t.tcm_ifindex, parent = r->t.tcm_parent;
	struct device *d;
	struct request x;
	struct rtattr *opt;
	const struct rtattr *attrs;
	int adding = !!(r->h.nlmsg_flags & NLM_F_CREATE);
	assert(i >= 1 && i <= 3);
	d = &devices[i];
	if (v) {
		assert((r->h.nlmsg_flags & NLM_F_DUMP) == NLM_F_DUMP);
		switch (r->h.nlmsg_type) {
		case RTM_GETQDISC:
			return trees(v, d);
		case RTM_GETTCLASS:
			assert(parent == ROOT_ID);
			if (!d->c.rate.rate && !d->other_class)
				return 0;
			init(&x, i, RTM_NEWTCLASS, TC_H_ROOT, d->other_class ? CLASS_ID + 1 : CLASS_ID, 0);
			x.t.tcm_info = d->leaf ? LEAF_ID : 0;
			kind(&x, "htb");
			opt = put(&x, TCA_OPTIONS, NULL, 0);
			put(&x, TCA_HTB_PARMS, &d->c, sizeof(d->c));
			end_nest(&x, opt);
			return parse(v, &x.h);
		case RTM_GETTFILTER:
			if (d->retag && parent == LEAF_ID) {
				d->tag++;
				d->retag = 0;
			}
			if ((parent == EGRESS_ID && d->egress) ||
			    (d->filter && parent == (unsigned[]){0, 0, ROOT_ID, CLASS_ID, LEAF_ID}[d->filter])) {
				init(&x, i, RTM_NEWTFILTER, parent, 0, 0);
				return parse(v, &x.h);
			}
			return 0;
		default:
			assert(0);
		}
	}
	assert(r->h.nlmsg_flags & NLM_F_ACK);
	assert(!(r->h.nlmsg_flags & NLM_F_REPLACE));
	assert(adding == !!(r->h.nlmsg_flags & NLM_F_EXCL));
	attrs = find_attr(TCA_RTA(&r->t), TCA_PAYLOAD(&r->h), TCA_OPTIONS);
	if (r->h.nlmsg_type == RTM_DELQDISC) {
		assert(!adding && d->tag && parent == TC_H_ROOT && r->t.tcm_handle == ROOT_ID);
		d->deletes++;
		d->tag = d->leaf = 0;
		memset(&d->c, 0, sizeof(d->c));
		return 0;
	}
	if (r->h.nlmsg_type == RTM_NEWTCLASS) {
		assert(r->t.tcm_handle == CLASS_ID && d->tag && parent == TC_H_ROOT);
		assert(adding == !d->c.rate.rate);
		if (d->fail == 2)
			return -1;
		assert(!field(attrs, TCA_HTB_PARMS, &d->c, sizeof(d->c)));
		{
			unsigned rate_kbit = (unsigned)(((uint64_t)d->c.rate.rate * 8 + 500) / 1000);
			assert(d->c.quantum == htb_quantum(rate_kbit) &&
			       d->c.rate.linklayer == TC_LINKLAYER_ETHERNET);
		}
		if (!adding)
			d->changes++;
	} else {
		assert(adding && r->h.nlmsg_type == RTM_NEWQDISC);
		if (parent == TC_H_ROOT) {
			struct tc_htb_glob g;
			assert(r->t.tcm_handle == ROOT_ID && !d->tag);
			assert(!field(attrs, TCA_HTB_INIT, &g, sizeof(g)));
			assert(g.defcls == 1 && g.version == 3);
			if (d->race) {
				d->tag = 10; /* another service won the exclusive create */
				return -1;
			}
			d->tag = g.rate2quantum;
		} else {
			assert(parent == CLASS_ID && r->t.tcm_handle == LEAF_ID);
			if (d->fail == 3)
				return -1;
			d->leaf = 1;
		}
	}
	if (adding)
		d->adds++;
	if (++d->captures == crash_on)
		longjmp(crashed, 1);
	return 0;
}

static void recovery(int step)
{
	struct device *d = &devices[1];
	memset(d, 0, sizeof(*d));
	crash_on = step;
	if (!setjmp(crashed)) {
		assert(!bh_qset(WL, 1, 200000));
		bh_qset(WL, 1, 100000);
		assert(0);
	}
	crash_on = 0;
	assert(d->tag && !bh_qcleanup() && !d->tag && d->deletes == 1);
}

int main(void)
{
	struct bh_qstat q;
	struct device *d = &devices[1];
	unsigned tag;
	int i;
	assert(!bh_qread(WL, 1, &q) && !q.owned && q.bytes == 65000000001ULL);
	assert(q.backlog == 1776 && q.drops == 13 && !q.rate && q.counted);
	assert(bh_qset(WL, 2, 100) && bh_qset(WL, 1, 0) && bh_qset(WL, 1, MAX_RATE + 1));
	d->noqueue = 1;
	assert(!bh_qread(WL, 1, &q) && !q.bytes && !q.counted);
	d->noqueue = 0;
	d->malformed = 1;
	assert(bh_qread(WL, 1, &q));
	d->malformed = 0;
	d->filter = 1;
	assert(bh_qset(WL, 1, 100000) && !d->adds);
	d->filter = 0;
	d->ingress = 1;
	assert(!bh_qset(WL, 1, 100000) && d->adds == 3);
	assert(!bh_qread(WL, 1, &q) && q.owned && q.counted && q.rate == 100000 && q.bytes == 54000000001ULL);
	d->direct=5;
	assert(!bh_qread(WL,1,&q) && q.direct==5 && q.bytes==54000000001ULL);
	assert(!bh_qset(WL, 1, 92000) && d->changes == 1 && d->c.rate.rate == 11500000);
	assert(!bh_qset(WL, 1, 92000) && d->changes == 1 && d->adds == 3);
	assert(MAX_RATE == 10000000U && !bh_qset(WDS, 2, MAX_RATE));
	assert(!bh_qread(WDS, 2, &q) && q.owned && q.rate == 10000000U);
	assert(devices[2].c.rate.rate == 1250000000U && devices[2].c.ceil.rate == 1250000000U);
	assert(devices[2].c.quantum == 4542);
	assert(devices[2].c.buffer == 15645);
	assert(!bh_qset(WDS, 2, 2500001) && devices[2].c.quantum == 3028);
	assert(!bh_qread(WDS, 2, &q) && q.owned && q.rate == 2500001U);
	assert(!bh_qset(WDS, 2, 1999999) && devices[2].c.quantum == 1514);
	assert(!bh_qset(WDS, 2, 2000000) && devices[2].c.quantum == 3028);
	assert(!bh_qset(WDS, 2, 4999999) && devices[2].c.quantum == 3028);
	assert(!bh_qset(WDS, 2, 5000000) && devices[2].c.quantum == 4542);
	/* Tampered HTB quantum must be rejected by ownership validation. */
	devices[2].c.quantum = 1514;
	assert(bh_qread(WDS, 2, &q));
	devices[2].c.quantum = 4542;
	assert(!bh_qset(WDS, 2, MAX_RATE));
	assert(!bh_qset("eth1", 3, 1));
	d->clsact = 1;
	assert(!bh_qread(WL, 1, &q));
	d->egress = 1;
	assert(bh_qread(WL, 1, &q) && bh_qset(WL, 1, 70000));
	assert(!bh_qcleanup() && d->deletes == 1 && d->ingress && d->egress);
	assert(!devices[2].tag && !devices[3].tag);
	assert(bh_qset(WL, 1, 70000));
	memset(d, 0, sizeof(*d));
	d->race = 1;
	assert(bh_qset(WL, 1, 100000) && d->tag == 10 && !d->deletes);
	assert(bh_qread(WL, 1, &q) && !bh_qdrop(WL, 1) && !d->deletes);
	memset(d, 0, sizeof(*d));
	assert(!bh_qset(WL, 1, 100000));
	for (i = 2; i <= 4; i++) {
		d->filter = i;
		assert(bh_qset(WL, 1, 150000) && bh_qdrop(WL, 1) && !d->deletes);
	}
	d->filter = 0;
	d->other_class = 1;
	assert(bh_qcleanup() && !d->deletes);
	d->other_class = 0;
	d->other_leaf = 1;
	assert(bh_qcleanup() && !d->deletes);
	d->other_leaf = 0;
	d->retuned = 1;
	assert(bh_qcleanup() && !d->deletes);
	d->retuned = 0;
	tag = d->tag;
	d->retag = 1;
	assert(bh_qdrop(WL, 1) && !d->deletes);
	assert(bh_qset(WL, 1, 150000) && !bh_qcleanup() && !d->deletes && d->tag == tag+1);
	for (i = 2; i <= 3; i++) {
		memset(d, 0, sizeof(*d));
		d->fail = i;
		assert(bh_qset(WL, 1, 100000) && d->deletes == 1 && !d->tag);
	}
	for (i = 1; i <= 4; i++)
		recovery(i);
	assert(!bh_qcleanup());
	puts("BT10 queue replay passed: counters, in-place change, conflict, ingress, rollback, recovery");
	return 0;
}
