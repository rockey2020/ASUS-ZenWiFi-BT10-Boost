/* Deterministic replay of the same controller compiled into rc. */
#include <assert.h>
#include <stdio.h>
#include "../asuswrt/release/src/router/rc/bt10_latency.h"

static void repeat(struct ll_policy *p, struct ll_sample s, unsigned count)
{
	while (count--) ll_observe(p,&s);
}

static const struct ll_sample idle = {.rtt={7,32,44}};
static const struct ll_sample busy = {.rtt={30,55,56},.rate={10000,100},.shaped={10000,0}};

static struct ll_policy learned(void)
{
	struct ll_policy p={0};
	repeat(&p,idle,3);
	assert(p.samples[1]==3 && p.baseline[1]==32 && !ll_active(&p));
	return p;
}

static struct ll_policy loaded(void)
{
	struct ll_policy p=learned();
	repeat(&p,busy,3);
	assert(!ll_active(&p));
	ll_observe(&p,&busy);
	assert(p.path[0].cap==9500 && !p.path[1].cap);
	return p;
}

int main(void)
{
	struct ll_policy p={0};
	struct ll_sample s;
	repeat(&p,busy,20);
	assert(!ll_active(&p)); /* no idle samples */
	p=learned();
	s=busy;
	s.rtt[1]=51;
	repeat(&p,s,10);
	assert(!ll_active(&p)); /* one slow endpoint */
	s=busy;
	s.rtt[1]=0;
	repeat(&p,s,10);
	assert(!ll_active(&p));
	s=busy;
	s.cpu=80;
	repeat(&p,s,10);
	assert(!ll_active(&p));
	s=busy;
	s.rate[0]=999;
	p=learned();
	repeat(&p,s,10);
	assert(!ll_active(&p));
	for (int i=0;i<10;i++) {
		ll_observe(&p,&busy);
		ll_observe(&p,&s);
		assert(!ll_active(&p));
	}
	p=learned();
	s=busy;
	s.rate[0]=2100; /* return traffic during a fast download */
	s.rate[1]=100000;
	repeat(&p,s,4);
	assert(!p.path[0].cap && p.path[1].cap==95000);
	s.rate[0]=100000;
	s.shaped[1]=s.rate[1];
	repeat(&p,s,4);
	assert(p.path[0].cap==95000 && p.path[1].cap==93000);
	s=busy;
	s.rate[0]=s.rate[1]=s.shaped[0]=s.shaped[1]=10000000;
	p=learned();
	repeat(&p,s,4);
	assert(p.path[0].cap==9500000 && p.path[1].cap==9500000);

	p=loaded();
	s=idle;
	s.rate[0]=s.shaped[0]=9400;
	repeat(&p,s,16);
	assert(p.path[0].cap==9800);
	repeat(&p,idle,9);
	assert(ll_active(&p));
	ll_observe(&p,&idle);
	assert(!ll_active(&p));
	p=loaded();
	for (unsigned expected=9300;expected>=8900;expected-=200) {
		repeat(&p,busy,4);
		assert(p.path[0].cap==(expected<9000 ? 9000 : expected));
	}
	repeat(&p,busy,4);
	assert(!ll_active(&p) && p.cooldown==60);
	repeat(&p,busy,60);
	assert(!p.cooldown && !ll_active(&p) && !p.baseline[0]);
	repeat(&p,idle,3);
	repeat(&p,busy,4);
	assert(p.path[0].cap==9500);
	s=busy;
	s.cpu=92;
	ll_observe(&p,&s);
	assert(ll_active(&p));
	ll_observe(&p,&s);
	assert(!ll_active(&p) && p.cooldown==60);
	p=loaded();
	s=busy;
	s.rtt[0]=s.rtt[1]=0;
	repeat(&p,s,2);
	assert(ll_active(&p));
	ll_observe(&p,&s);
	assert(!ll_active(&p) && p.cooldown==60);
	p=loaded();
	s=busy;
	s.rate[0]=s.shaped[0]=7000;
	repeat(&p,s,3);
	assert(!ll_active(&p) && p.cooldown==100);
	p=loaded();
	s=busy;
	s.shaped[0]=4000;
	repeat(&p,s,2);
	assert(!ll_active(&p) && p.cooldown==100);
	p=loaded();
	s=busy;
	s.shaped[0]=s.rate[0]=13000;
	repeat(&p,s,2);
	assert(!ll_active(&p) && p.cooldown==100);
	p=loaded();
	s=busy;
	s.rtt[0]=18;
	s.rtt[1]=45;
	repeat(&p,s,199);
	assert(ll_active(&p));
	ll_observe(&p,&s);
	assert(!ll_active(&p));
	puts("PASS baseline, noise, direction, rate bounds, CPU, loss, coverage, expiry and recovery");
}
