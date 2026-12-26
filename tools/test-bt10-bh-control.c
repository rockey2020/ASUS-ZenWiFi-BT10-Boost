/* Synthetic, deterministic feedback and single-egress log replay.
 * No traffic generator, driver, sockets or network adjustments. */
#include "bt10_bh_control.h"
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CSV "dt_ms,tx,rx,qtx,backlog,drops,rate,rtt_us,retry"
static int trace;

static unsigned run(struct bh_ctrl *c, struct bh_sample s)
{
	unsigned target = bh_step(c, &s);
	assert(!target || (target >= 1000 && target <= 10000000));
	assert(target == c->target);
	if (trace)
		printf("%u,%u,%u,%u,%u,%u,%u,%d,%d,%d,%u\n", s.dt_ms, s.tx, s.rx,
		       s.qtx, s.backlog, s.drops, s.rate, s.rtt_us, s.retry, s.air_busy, target);
	return target;
}

static struct bh_sample load(unsigned tx, unsigned rx, int us, int retry)
{
	struct bh_sample s = { .dt_ms = 2000, .tx = tx, .rx = rx,
			       .rtt_us = us, .retry = retry };
	return s;
}

static struct bh_sample queued(struct bh_ctrl *c, int us)
{
	struct bh_sample s = load(c->target, c->target / 3, us, -1);
	s.qtx = s.rate = c->target;
	s.backlog = c->target / 4;
	return s;
}

static void establish(struct bh_ctrl *c, unsigned capacity, unsigned dt)
{
	int i;
	struct bh_sample s = load(capacity, capacity / 10, 31000, -1);
	s.dt_ms = dt;
	for (i = 0; i < 40 && !c->target; i++)
		run(c, s);
	assert(c->target && !c->confirmed);
	for (i = 0; i < 8 && !c->confirmed; i++) {
		s = queued(c, 3000);
		s.dt_ms = dt;
		assert(run(c, s));
	}
	assert(c->confirmed);
}

static void admission(void)
{
	struct bh_ctrl c = {0};
	unsigned i;
	/* A low-capacity link with an idle baseline and real delay growth. */
	for (i = 0; i < 4; i++)
		assert(!run(&c, load(17, 0, 1500, -1)));
	for (i = 0; i < 2; i++)
		assert(!run(&c, load(2400, 180, 9500, 17)));
	assert(run(&c, load(2400, 180, 9500, 17)) == 2208);

	/* No baseline at startup: probe only after repeated, stable evidence. */
	memset(&c, 0, sizeof(c));
	for (i = 0; i < 7; i++)
		assert(!run(&c, load(100000, 1200, 32000, -1)));
	assert(run(&c, load(100000, 1200, 32000, -1)) == 92000);
	for (i = 0; i < 4 && c.target; i++)
		run(&c, queued(&c, 31000));
	assert(!c.target && c.wait_ms);
	for (i = 0; i < 12; i++)
		assert(!run(&c, load(100000, 1200, 32000, -1)));

	/* No action on clean links, alternate spikes, downlink ACKs or
	 * reverse-dominated traffic sharing the same delayed probe. */
	for (i = 0; i < 6; i++) {
		struct bh_ctrl x = {0};
		int j;
		for (j = 0; j < 100; j++) {
			struct bh_sample s = load(200000, 4000, 32000, -1);
			switch (i) {
			case 0: s.rtt_us = 4000; s.retry = 45; break;
			case 1: if (j % 2 == 0) s.rtt_us = 2000; break;
			case 2: s.rx = 2000000; s.retry = 40; break;
			case 3: s.rx = s.tx * 3 / 2; break;
			case 4: if (j % 2) s.tx /= 4; break;
			case 5: s.rate = 200000; s.qtx = 15000; break;
			}
			assert(!run(&x, s));
		}
	}
	/* Mode B: observing stage (s.rate == 0) keeps hardware acceleration
	 * enabled (qtx == 0) and must NOT veto congestion admission; once
	 * shaping activates (s.rate > 0), low qtx / byte_gap strictly vetoes. */
	{
		struct bh_ctrl mb = {0};
		mb.byte_gap = 1; /* ignored while observing (s.rate == 0) */
		for (i = 0; i < 7; i++)
			assert(!run(&mb, load(100000, 1200, 32000, -1)));
		assert(run(&mb, load(100000, 1200, 32000, -1)) == 92000);
		/* Active shaping (s.rate > 0) immediately enforces coverage guard. */
		assert(!run(&mb, queued(&mb, 3000)) && !strcmp(mb.reason, "coverage"));
	}
	/* With no local instrumentation the reverse flow must remain steady.
	 * A falling download during the trial cannot confirm improvement. */
	for (i = 0; i < 2; i++) {
		struct bh_ctrl x = {0};
		struct bh_sample s = load(10000, 10000, 26000, -1);
		int j;
		for (j = 0; j < 11; j++) assert(!run(&x, s));
		assert(run(&x, s) == 9200);
		s = queued(&x, 3500);
		s.rx = i ? 10000 : 1000;
		if (!i) assert(!run(&x, s));
		else {
			assert(run(&x, s));
			assert(run(&x, s) && x.confirmed);
		}
	}
	/* On a busy two-way link each type of local signal can corroborate
	 * the RTT. A sibling transmitting only ACKs must remain untouched. */
	for (i = 0; i < 4; i++) {
		struct bh_ctrl a = {0}, b = {0};
		int j;
		for (j = 0; j < 5; j++) {
			struct bh_sample s = load(6400, 6600, 22000, -1);
			if (i == 0) s.retry = 20;
			if (i == 1) s.backlog = 1200;
			if (i == 2) s.drops = 3;
			if (i == 3) s.air_busy = 1;
			run(&a, s);
			assert(!run(&b, load(1200, 64000, 22000, 30)));
		}
		assert(a.target == 5888 && !a.confirmed);
	}
}

static void faults(void)
{
	int i;
	for (i = 0; i < 17; i++) {
		struct bh_ctrl c = {0};
		struct bh_sample s;
		establish(&c, 50000, 2000);
		s = queued(&c, 3000);
		switch (i) {
		case 0: s.rtt_us = -1; break;
		case 1: s.dt_ms = 0; break;
		case 2: s.dt_ms = 10001; break;
		case 3: s.qtx = 0; break;
		case 4: s.qtx /= 2; break;
		case 5: s.tx = s.qtx = s.rx = 0; break;
		case 6: s.rate++; break;
		case 7: s.drops = 2000; break;
		case 8: s.rx = s.tx * 10; break;
		case 9: s.retry = 101; break;
		case 10: s.rtt_us = 2000001; break;
		case 11: s.tx = s.qtx = UINT_MAX; break;
		case 12: s.tx = s.qtx = s.rate * 2; break;
		case 13: s.qtx *= 2; break;
		case 14: s.rtt_us = 0; break;
		case 15: s.drops = UINT_MAX; break;
		case 16: s.backlog = UINT_MAX; break;
		}
		assert(!run(&c, s));
		assert(!c.confirmed);
	}
	for (i = 0; i < 3; i++) {
		struct bh_ctrl c = {0};
		unsigned prev;
		establish(&c, 100000, i == 0 ? 500 : (i == 1 ? 2000 : 10000));
		prev = c.target;
		assert(run(&c, queued(&c, 29000)) == prev);
		assert(run(&c, queued(&c, 29000)) < prev && c.target);
		assert(!run(&c, queued(&c, 29000)));
	}
}

/* Regressions from the .5 threshold and long-running rate sweeps. */
static void directions(void)
{
	static const unsigned reverse[] = {24999,25000,25001,40000,50000,50001,100000,125000};
	unsigned i, j, prior = 0;
	for (i = 0; i < sizeof(reverse)/sizeof(*reverse); i++) {
		struct bh_ctrl c = {0};
		for (j = 0; j < 12 && !c.target; j++)
			run(&c, load(100000, reverse[i], 20000, -1));
		assert(c.target == 92000 && j >= prior && j >= 8);
		prior = j;
	}
	for (i = 0; i < 5; i++) {
		struct bh_ctrl c = {0};
		struct bh_sample s = load(100000, 125001, 20000, -1);
		for (j = 0; j < 4; j++) run(&c, load(1, 0, 2000, -1));
		switch (i) {
		case 0: break;
		case 1: s = load(1200, 140, 8000, -1); break;
		case 2: s = load(2, 4, 97526, 45); break;
		case 3: s = load(1200, 100, 31000, -1); s.air_busy = 2; break;
		case 4: s = load(100000, 1800, 7242, 40); break;
		}
		for (j = 0; j < 120; j++) assert(!run(&c, s));
	}
	/* Natural RTT recovery without evidence at the provisional cap. */
	struct bh_ctrl c = {0};
	for (j = 0; j < 8; j++) run(&c, load(100000, 15000, 20000, -1));
	assert(c.target && c.weak);
	for (j = 0; j < 4 && c.target; j++) {
		struct bh_sample s = queued(&c, 4000);
		s.backlog = 0;
		run(&c, s);
		assert(!c.confirmed);
	}
	assert(!c.target);
}

static void elastic(void)
{
	static const unsigned rates[] = {2500000,2500001,2600000,4000000,8000000,10000000};
	unsigned i, j;
	for (i = 0; i < sizeof(rates)/sizeof(*rates); i++) {
		struct bh_ctrl c = {0};
		establish(&c, rates[i], 2000);
		assert(c.target == (unsigned)((uint64_t)rates[i] * 92 / 100));
	}
	for (i = 0; i < 2; i++) {
		struct bh_ctrl c = {0};
		unsigned saved;
		establish(&c, 1000000, 2000);
		for (j = 0; j < 8 && !c.safe; j++) run(&c, queued(&c, 4000));
		assert(c.safe && c.target > c.safe);
		saved = c.safe;
		for (j = 0; j < 2; j++) {
			struct bh_sample s = queued(&c, i ? 3000 : 50000);
			if (i) s.tx = s.qtx = saved;
			run(&c, s);
		}
		assert(c.target == saved && c.confirmed && !c.safe && c.hold);
		for (j = 0; j < 180 && (c.target != 10000000 || c.safe); j++)
			assert(run(&c, queued(&c, 4000)) >= saved);
		assert(c.target == 10000000 && !c.safe && c.confirmed);
	}
	for (i = 0; i < 3; i++) {
		struct bh_ctrl c = {0};
		unsigned rate;
		establish(&c, 4000000, 2000);
		rate = c.target;
		struct bh_sample s = queued(&c, 23348);
		if (i != 1) s.backlog = 0;
		if (i == 2) s.rtt_us = 97526;
		assert(run(&c, s) == rate);
		if (!i) assert(run(&c, s) == rate);
		s.rtt_us = 4000;
		s.tx = s.qtx = rate * (i ? 85 : 75) / 100;
		for (j = 0; j < 6 && c.target; j++) run(&c, s);
		assert(!c.target && c.wait_ms && j == (i ? 6U : 2U));
	}
	puts("PASS 1-10 Gbit/s demand ramp, rollback on RTT or throughput, shared spikes and slack");
}

static void pressure_gate(void)
{
	for (int mode = 0; mode < 5; mode++) {
		struct bh_ctrl c = {0};
		struct bh_sample s = load(90000, 2000, mode==3 ? 8999 : 9000, -1);
		for (int i=0; i<5; i++) {
			if (mode==1) s.retry=15;
			if (mode==2 || mode==3) s.air_busy=1;
			if (mode==4) s.air_busy=i==4;
			run(&c,s);
		}
		assert(!!c.target == (mode==1 || mode==2));
		if (c.target) assert(!strcmp(c.reason,"trial"));
		else assert(!strcmp(c.reason,mode==3?"latency":"evidence"));
	}
	struct bh_ctrl c={0};
	establish(&c, 1000000, 2000);
	c.byte_gap=1;
	assert(!run(&c,queued(&c,3000)) && !strcmp(c.reason,"coverage"));
	puts("PASS cold-start pressure gate, isolated evidence rejection and coverage veto");
}

static void shared_egress(void)
{
	for (int mode=0;mode<5;mode++) {
		struct bh_ctrl x={.multi=1};
		if (mode==0) x.sibling_tx=500000;
		if (mode==1) x.sibling_rx=500000;
		if (mode==2) x.incomplete=1;
		if (mode>=3) { x.sibling_tx=200; x.sibling_rx=216-mode; }
		for (int i=0;i<3;i++) assert(!run(&x,load(50,50,46000,0)));
		assert(x.idle_count==(mode==4 ? 3u : 0u)); /* 512 total is quiet, 513 is not */
		x.sibling_tx=x.sibling_rx=x.incomplete=0;
		for (int i=0;i<5;i++) run(&x,load(100000,50,25000,25));
		assert(x.target==(mode==4 ? 0u : 92000u));
	}
	struct bh_ctrl c={.multi=1,.sibling_tx=200000};
	struct bh_sample s=load(100000,0,22000,-1);
	for (int i=0;i<32;i++) assert(!run(&c,s) && !c.target);
	assert(!strcmp(c.reason,"evidence"));
	s.retry=20;
	for (int i=0;i<3 && !c.target;i++) run(&c,s);
	assert(c.target && c.sibling_ref==200000);
	c.sibling_tx=1000;
	assert(!run(&c,queued(&c,4000)) && !strcmp(c.reason,"shift"));
	memset(&c,0,sizeof(c));
	establish(&c,200000,2000);
	unsigned old=c.target;
	c.tail_us=28000;
	/* A high historical tail, without a current regression, cannot lower
	 * the limit. Elevated retries veto a speculative increase. */
	for (int i=0;i<8;i++) {
		s=queued(&c,3000);
		s.retry=40;
		assert(run(&c,s)==old);
	}
	assert(!strcmp(c.reason,"guard"));
	s.rtt_us=5600;
	assert(run(&c,s)==old);
	assert(run(&c,s)==old);
	assert(run(&c,s)==old*9/10 && !strcmp(c.reason,"decrease"));
	memset(&c,0,sizeof(c));
	establish(&c,200000,2000);
	old=c.target;
	c.tail_us=28000;
	for (int i=0;i<4 && !c.safe;i++) run(&c,queued(&c,3000));
	assert(c.target>old && c.safe==old);
	puts("PASS MLO shared-demand collapse, retry guard, tail corroboration and recovery");
}

/* Synthetic plant. A saturated upload sees a latency step at capacity.
 * It models neither a radio nor a hardware accelerator. A 2 s step with
 * bounded deterministic jitter exercises both AIMD directions. */
static void duration(unsigned count)
{
	struct bh_ctrl c = {0};
	unsigned i, on = 0, up = 0, down = 0, good = 0, windows = 0, releases = 0;
	unsigned max_run = 0, streak = 0;
	unsigned long long useful = 0;
	for (i = 0; i < count; i++) {
		unsigned hour = i / 1800;
		unsigned capacity = hour < 8 ? 60000 : hour < 16 ? 120000 :
			hour < 24 ? 6000 : hour < 36 ? 8000 : hour < 48 ? 300000 :
			hour < 60 ? 2600000 : hour < 70 ? 8000000 : 4000;
		unsigned old = c.target;
		unsigned tx = old && old < capacity ? old : capacity;
		unsigned rx = hour % 3 == 0 ? tx * 3 / 4 : tx / 10;
		int full = tx >= capacity;
		struct bh_sample s = load(tx, rx, (full ? 39000 : 2400) + (int)(i % 11) * 37,
					  full ? 18 : 4);
		s.air_busy = hour % 2 ? -1 : full;
		s.rate = old;
		s.qtx = old ? tx : 0;
		s.backlog = old ? tx / 4 : 0;
		run(&c, s);
		if (old && c.target > old) up++;
		if (c.target && c.target < old) down++;
		if (old && !c.target) releases++;
		if (c.confirmed) {
			on++;
			streak++;
			if (streak > max_run) max_run = streak;
		} else streak = 0;
		/* Include all transitions in the totals. Also require recovery
		 * by the last minute of every hour, even on the 8 -> 300 M jump. */
		useful += (unsigned long long)tx * 10000 / capacity;
		if (!full) good++;
		if (i % 1800 >= 1770 && tx >= capacity * 85 / 100) windows++;
	}
	if (trace) return;
	printf("synthetic %us: windows=%u confirmed=%u longest=%us increases=%u decreases=%u "
	       "released=%u throughput_bp=%llu low_delay=%u\n", count * 2, count, on, max_run * 2,
	       up, down, releases, useful / count, good);
	assert(on > count * 98 / 100 && max_run > 3600);
	assert(up > 100 && down > 100 && releases >= 2 && releases < 20);
	assert(useful / count > 9000 && good > count * 90 / 100);
	assert(windows == (count / 1800) * 30);
}

/* One uninterrupted egress per CSV. An optional previous target column
 * turns a log into a deterministic regression vector. */
static int replay(FILE *fp)
{
	char line[512];
	unsigned n = 0, air = 0;
	struct bh_ctrl c = {0};
	while (fgets(line, sizeof(line), fp)) {
		char *p = line, *end;
		long long v[11];
		unsigned j, target;
		struct bh_sample s;
		if (!strncmp(p, CSV, sizeof(CSV)-1)) {
			air = !strncmp(p, CSV ",air_busy", sizeof(CSV ",air_busy") - 1);
			continue;
		}
		for (j = 0; j < 10 + air; j++) {
			errno = 0;
			v[j] = strtoll(p, &end, 10);
			if (errno || p == end || v[j] < ((j == 7 || j == 8 || (air && j == 9)) ? -1 : 0) ||
			    v[j] > ((j == 7 || j == 8 || (air && j == 9)) ? (long long)INT_MAX : UINT_MAX))
				return 1;
			if (*end != ',') break;
			p = end + 1;
		}
		if ((j != 8 + air && j != 9 + air) || end[strspn(end, "\r\n")] ||
		    (air && v[9] > 1)) return 1;
		s = (struct bh_sample){v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7], v[8],
				       air ? v[9] : 0};
		target = run(&c, s);
		if (j == 9 + air && v[j] != target) {
			fprintf(stderr, "window %u: expected %lld, computed %u\n", n + 1, v[j], target);
			return 1;
		}
		n++;
	}
	fprintf(stderr, "replayed %u windows\n", n);
	return !n || ferror(fp);
}

int main(int argc, char **argv)
{
	if (argc == 2 && !strcmp(argv[1], "--trace")) {
		trace = 1;
		puts(CSV ",air_busy,target");
		duration(72 * 1800);
		return 0;
	}
	if (argc == 3 && !strcmp(argv[1], "--replay")) {
		FILE *fp = fopen(argv[2], "r");
		int status;
		if (!fp) return 1;
		trace = 1;
		puts(CSV ",air_busy,target");
		status = replay(fp);
		fclose(fp);
		return status;
	}
	if (argc != 1) return 2;
	admission();
	faults();
	directions();
	elastic();
	pressure_gate();
	shared_egress();
	duration(72 * 1800);
	puts("PASS per-egress control, cold start, bidirectional evidence, invalid input and 72h simulation");
	return 0;
}
