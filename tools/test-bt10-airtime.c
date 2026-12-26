/* No radio access. Verify sampling without resetting the driver's counters. */
#include <assert.h>
#define BT10_BHD_TEST 1
#include "../asuswrt/release/src/router/rc/bt10_bh_topology.c"
static mac_t peers[2] = {{{2,1,2,3,4,5}},{{2,1,2,3,4,6}}};
static int calls[2], bad, tick;
char *nvram_get(const char *key) { (void)key; return NULL; }
int wl_ioctl(char *d, int op, void *out, int len)
{ (void)d; (void)op; (void)out; (void)len; return -1; }
int wl_iovar_getint(char *d, char *k, int *v)
{ (void)d; (void)k; (void)v; return -1; }
int wl_iovar_getbuf(char *dev, char *key, void *arg, int len, void *buf, int cap)
{
	int u = unit(dev);
	iov_bs_data_struct_t *h = buf;
	iov_bs_data_record_t x = {0};
	assert(u >= 0 && u < 2 && !strcmp(key, "bs_data"));
	assert(len == 4 && *(uint32 *)arg == SCB_BS_DATA_FLAG_NO_RESET);
	assert(cap >= (int)(2*sizeof(x)+offsetof(iov_bs_data_struct_t,structure_record)));
	calls[u]++;
	if (bad == 1) return -1;
	h->structure_version = bad == 2 ? 1 : SCB_BS_DATA_STRUCT_VERSION;
	h->structure_count = bad == 3 ? 65535 : bad == 4 ? 2 : 1;
	x.station_address = peers[bad == 5 ? !u : u];
	x.station_counters.acked = tick*1000;
	x.station_counters.time_delta = tick*2000000;
	x.station_counters.airtime = tick*(u ? 300000 : 1500000);
	x.station_counters.retry = tick*200;
	x.station_counters.throughput = tick*(u ? 200000 : 1000000);
	memcpy(h->structure_record, &x, sizeof(x));
	if (bad == 4) memcpy((char *)h->structure_record+sizeof(x), &x, sizeof(x));
	return 0;
}
int main(void)
{
	struct survey s = {0};
	struct candidate c = {0};
	struct bh_port p;
	int air_us;
	struct bh_air_sample a,b,t;
	iov_bs_data_counters_t x;
	for (int i=0; i<2; i++) {
		strcpy(s.wl[i].dev, i ? "wl1" : "wl0");
		c.links.addr[i] = peers[i];
	}
	c.links.mask = 3;
	c.port.index = 7;
	c.port.links = 2;
	strcpy(c.port.group, "test");
	for (tick=1;tick<=2;tick++) {
		s.now = tick*2;
		assert(publish(&s,&c,1,&p,1)==1 && p.air_busy==(tick==1 ? -1 : 1));
		assert(p.air_us==(tick==1 ? -1 : 1800000));
		assert(air_fetch(0,s.wl[0].dev,peers,&x) && calls[0]==tick && calls[1]==tick);
		if (tick==1) a=air_history[0];
	}
	b=air_history[0];
	t=b; t.count[1].throughput+=800000; assert(air_delta(&a,&t,&air_us)==0);
	t=b; t.count[0].retry-=200; assert(air_delta(&a,&t,&air_us)==0);
	t.count[0].retry_drop=25; assert(air_delta(&a,&t,&air_us)==1);
	t=b; t.count[0].acked=3; assert(air_delta(&a,&t,&air_us)==-1);
	t=b; t.count[0].time_delta+=2000000; assert(air_delta(&a,&t,&air_us)==-1);
	t=b; t.count[0].airtime+=1000000; assert(air_delta(&a,&t,&air_us)==-1);
	assert(air_us==-1);
	t=b; t.count[0].throughput=1000456; t.count[1].throughput=200144;
	assert(air_delta(&a,&t,&air_us)==-1);
	assert(air_us==1800000); /* low volume, still valid counter deltas */
	t=b; t.addr[1]=peers[0]; assert(air_delta(&a,&t,&air_us)==-1);
	t=b; t.index++; assert(air_delta(&a,&t,&air_us)==-1);
	t=b; t.mask=1; assert(air_delta(&a,&t,&air_us)==-1);
	t=b; t.group[0]='x'; assert(air_delta(&a,&t,&air_us)==-1);
	t=b; t.when+=7; assert(air_delta(&a,&t,&air_us)==-1);
	a.mask=b.mask=1;
	assert(air_delta(&a,&b,&air_us)==1 && air_us==1500000);
	/* 32-bit unsigned wraparound across UINT32_MAX (71.6 min boundary). */
	{
		struct bh_air_sample wa = a, wb = b;
		wa.mask = wb.mask = 3;
		wa.count[0].time_delta = 0xfff00000u;
		wb.count[0].time_delta = 0xfff00000u + 2000000u; /* wraps past UINT32_MAX */
		wa.count[0].airtime = 0xfff80000u;
		wb.count[0].airtime = 0xfff80000u + 1500000u;
		wa.count[0].acked = 0xfffffe00u;
		wb.count[0].acked = 0xfffffe00u + 1000u;
		wa.count[0].retry = 0xffffff9cu;
		wb.count[0].retry = 0xffffff9cu + 200u;
		wa.count[0].retry_drop = 0xfffffff0u;
		wb.count[0].retry_drop = 0xfffffff0u + 25u;
		assert(air_delta(&wa, &wb, &air_us) == 1 && air_us == 1800000);
		/* Wrap directly onto 0. */
		wa.count[0].time_delta = (uint32_t)(0u - 2000000u);
		wb.count[0].time_delta = 0u;
		wa.count[0].airtime = (uint32_t)(0u - 1500000u);
		wb.count[0].airtime = 0u;
		assert(air_delta(&wa, &wb, &air_us) == 1 && air_us == 1800000);
		/* True backwards rollback must still be rejected. */
		t = wb; t.count[0].time_delta = wa.count[0].time_delta - 1000u;
		assert(air_delta(&wa, &t, &air_us) == -1);
		t = wb; t.count[0].retry = wa.count[0].retry - 10u;
		assert(air_delta(&wa, &t, &air_us) == -1);
		t = wb; t.count[0].retry_drop = wa.count[0].retry_drop - 5u;
		assert(air_delta(&wa, &t, &air_us) == -1);
	}
	for (bad=1;bad<=5;bad++) {
		air_table[0].status=0;
		assert(!air_fetch(0,s.wl[0].dev,peers,&x));
	}
	puts("PASS read-only bs_data v2, cache, MLO weighting, counters, uint32 wrap, bounds and identity");
	return 0;
}
