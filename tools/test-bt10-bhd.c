/* Replay the production daemon, substituting the radio, per-port counters,
 * RTT, netlink and monotonic clock. Never touch host traffic or NVRAM. */
#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>
#include <sys/stat.h>
#include <net/if.h>
#define BH_SYS "net"
#define BH_STATE "state"
static unsigned fake_index(const char *dev);
#define if_nametoindex fake_index
#define main worker_main
#include "../asuswrt/release/src/router/rc/bt10_bhd.c"
#undef main
#undef if_nametoindex

static struct bh_port ports[] = {
	{.dev="wl0",.peer="192.168.8.1",.group="parent",.index=1,.links=2,.retry=18},
	{.dev="wl1",.peer="192.168.8.1",.group="parent",.index=2,.links=2,.retry=18},
	{.dev="wds0.1",.peer="192.168.8.4",.group="child",.index=3,.down=1,.links=3,.retry=-1,.air_busy=1}
};
static unsigned nports, step, conflict, drops, sets, changes, bypass;
static uint64_t total[3];
static struct bh_qstat stats[3];
static unsigned fake_index(const char *dev)
{
	for (int i=0;i<3;i++) if (!strcmp(ports[i].dev,dev)) return i+1;
	return 0;
}
char *nvram_get(const char *name)
{
	if (!strcmp(name,"no_service")) return "0";
	if (!strcmp(name,"bt10_bh_qos")) return access("disabled",F_OK) ? "1":"0";
	/* WAN Adaptive QoS and license settings must not become global vetoes. */
	if (!strcmp(name,"qos_enable") || !strcmp(name,"TM_EULA") ||
	    !strcmp(name,"qos_type")) return "1";
	abort();
}
int bh_discover(struct bh_port *p,int cap)
{
	assert(cap>=3);
	memcpy(p,ports,nports*sizeof(*p));
	return nports;
}
int bh_qread(const char *dev,unsigned idx,struct bh_qstat *out)
{
	assert(idx && idx==fake_index(dev));
	if (conflict==idx) return -1;
	*out=stats[idx-1];
	return 0;
}
int bh_qset(const char *dev,unsigned idx,unsigned rate)
{
	assert(idx && idx==fake_index(dev) && idx!=conflict);
	struct bh_qstat *q=&stats[idx-1];
	if (q->owned) changes++; else sets++;
	q->owned=1;
	q->rate=rate;
	return 0;
}
int bh_qdrop(const char *dev,unsigned idx)
{
	assert(idx && idx==fake_index(dev));
	if (stats[idx-1].owned) drops++;
	memset(&stats[idx-1],0,sizeof(stats[0]));
	return 0;
}
int bh_qcleanup(void)
{
	memset(stats,0,sizeof(stats));
	unlink("orphan");
	return 0;
}
static void counter(const char *dev, char type, uint64_t v)
{
	char path[128];
	snprintf(path,sizeof(path),"net/%s/statistics/%cx_bytes",dev,type);
	FILE *out=fopen(path,"w");
	assert(out);
	fprintf(out,"%llu\n",(unsigned long long)v);
	assert(!fclose(out));
}
static void window(int idle,int missing)
{
	/* Both parent radios see one RTT. The second radio must provide
	 * a further improvement after the first trial has been confirmed. */
	int shared = stats[1].rate ? 5000 : stats[0].rate ? 23000 : 46000;
	for (unsigned j=0;j<nports;j++) {
		struct link *l=NULL;
		struct bh_sample s={0};
		unsigned rate=stats[j].rate;
		uint64_t tx=idle?0:250ULL*(rate?rate:j==2?8000000:100000);
		int us=missing?-1:idle?2000:j<2?shared:rate?5000:27000;
		for (int i=0;i<BH_PORTS;i++)
			if (same(&links[i].port,&ports[j])) l=&links[i];
		if (!l) l=&links[j];
		l->port=ports[j];
		total[j]+=tx;
		if (rate && bypass!=j+1) stats[j].bytes+=tx;
		counter(ports[j].dev,'t',total[j]);
		counter(ports[j].dev,'r',0);
		const char *action=update(l,us,&s,(int64_t)step*2000000);
		if (conflict!=j+1) {
			assert(s.air_busy==ports[j].air_busy && s.retry==ports[j].retry);
			if (j==1) assert(!links[0].ctrl.safe || !links[1].ctrl.safe);
		}
		if (conflict==j+1) {
			assert(!strcmp(action,"conflict"));
			assert(!drop(l));
		} else assert(!strstr(action,"failed"));
	}
	step++;
}
int main(int argc,char **argv)
{
	if (argc>1) return worker_main(argc,argv);
	FILE *f=fopen(PID_PATH,"w");
	assert(f);
	fprintf(f,"%u\n",getpid());
	fclose(f);
	assert(running());
	assert(!speed(10,10,2000) && speed(0,25000000,2000)==100000);
	assert(speed(100,0,2000)==UINT_MAX);
	assert(speed(60000000000ULL,62500000000ULL,2000)==10000000U);
	assert(speed(60000000000ULL,65000000001ULL,2000)==UINT_MAX);
	/* Siblings sharing RTT serialize both admission and growth. A
	 * different peer is independent. */
	for (int i=0;i<3;i++) links[i].port=ports[i];
	links[0].ctrl.confirmed=1;
	links[0].rate=4200000;
	links[0].ctrl.safe=4000000;
	assert(probing(&links[1]) && !probing(&links[2]));
	links[0].ctrl.safe=0;
	assert(!probing(&links[1]));
	memset(links,0,sizeof(links));
	struct in_addr addr;
	assert(!local_peer("1.1.1.1",&addr) && local_peer("172.22.4.8",&addr));
	struct echo pkt={.type=8,.id=53,.seq=28};
	pkt.sum=checksum(&pkt,sizeof(pkt)); assert(!checksum(&pkt,sizeof(pkt)));
	pkt.seq++; assert(checksum(&pkt,sizeof(pkt)));
	nports=3; step=1;
	for (int j=0;j<4;j++) window(1,0);
	for (int j=0;j<4;j++) window(0,0);
	assert(stats[0].owned && !stats[1].owned && stats[2].owned);
	assert(stats[2].rate==7360000 && total[2]>UINT32_MAX);
	for (int j=0;j<20;j++) window(0,0);
	assert(sets==3 && changes>0 && !drops && stats[1].owned);
	bypass=1; window(0,0); assert(!stats[0].owned && drops==1);
	conflict=2; window(0,0);
	assert(!stats[1].owned && stats[2].owned);
	window(0,1); assert(drops==3);
	memset(links,0,sizeof(links)); conflict=bypass=0;
	for(int j=0;j<24;j++) window(0,0);
	assert(sets==6);
	/* Topology withdrawal removes the original queues even without RTT. */
	nports=0; assert(!tick(stdout)); assert(drops==6);
	unlink(PID_PATH);
	assert(!running());
	puts("PASS CAP/RE MLO independent egress, concurrent directions, 8G airtime admission, cold load, queue conflicts, bypass, missing RTT and link loss");
	return 0;
}
