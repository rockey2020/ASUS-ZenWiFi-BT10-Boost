/* Build and run as in test-bt10-sqm.c. Exercise the real service loop and
 * backend. Inject monitoring inputs and NVRAM. Define BT10_TEST_XTABLES
 * for real isolated iptables and ip6tables instead of the test sink. */
#ifdef NDEBUG
#error This test requires assertions and private namespaces.
#endif
#define _GNU_SOURCE
#define __RC_H__
#include <assert.h>
#include <sched.h>
#include <sys/mount.h>
#include <syslog.h>
#include <time.h>
#include <poll.h>
#include <netinet/ip_icmp.h>
#include <limits.h>
static int run_cmd(const char *const args[]);
#define SQM_EXEC run_cmd
#include "../asuswrt/release/src/router/rc/bt10_sqm.h"

static int marks[2], block_del, manual, phase, epoch;
static const char *feature="", *wan_mode="", *monitor="1";
static unsigned ms, rx, tx, ticks;
static int run_cmd(const char *const args[])
{
	if (strstr(args[0],"tables")) {
		if (block_del && !strcmp(args[3],"-D")) return 4;
		int *mark=&marks[strstr(args[0],"ip6")!=NULL];
#ifdef BT10_TEST_XTABLES
		int status=sqm_exec(args);
		if (!strcmp(args[3],"-C")) assert(status==!*mark);
		else assert(!status);
#endif
		if (!strcmp(args[3],"-C")) return !*mark;
		*mark=!strcmp(args[3],"-A");
		return 0;
	}
	return sqm_exec(args);
}

static const char *nvram_safe_get(const char *name)
{
	if (!strcmp(name,"bt10_latency")) return feature;
	if (!strcmp(name,"wans_mode")) return wan_mode;
	if (!strcmp(name,"wandog_enable")) return monitor;
	if (!strcmp(name,"wandog_target")) return "192.0.2.1";
	if (!strcmp(name,"wan0_gateway")) return "192.0.2.2";
	if (!strcmp(name,"x_Setting") ||
	    !strcmp(name,"qos_enable") || !strcmp(name,"qos_type")) return "1";
	return "";
}

#define WAN_UNIT_FIRST 0
#define WAN_UNIT_MAX 2
#define bt10_adguard_enabled() 1
#define nvram_match(k,v) (!strcmp(nvram_safe_get(k),v))
#define nvram_get_int(k) (manual && !strcmp(k,"qos_obw"))
#define get_wan_ifname(u) "eth7"
#define get_wanip() "192.0.2.4"
#define wan_primary_ifunit() 0
#define is_wan_connect(u) 1
#define f_exists(f) (!access(f,F_OK))
#define uptime() 10L
#define notify_rc(s) ((void)(s))
#define _eval(cmd,redir,timeout,p) ((void)(cmd),(void)(p))

static FILE *counters(const char *file, const char *mode)
{
	static char buf[256];
	if (!strcmp(file,"/proc/stat")) {
		ticks+=100;
		snprintf(buf,sizeof(buf),"cpu0 %u 0 0 %u 0 0 0 0\n",ticks/10,ticks*9/10);
	} else if (strstr(file,"/statistics/"))
		snprintf(buf,sizeof(buf),"%u\n",strstr(file,"rx_bytes") ? rx : tx);
	else return fopen(file,mode);
	return fmemopen(buf,strlen(buf),"r");
}

static unsigned char reply[4][128];
static unsigned count, probes;
static ssize_t echo_send(const void *data, size_t n, const struct sockaddr_in *dst)
{
	assert(count<4 && n+20<=128);
	++probes;
	unsigned char *p=reply[count++];
	p[0]=0x45;
	memcpy(p+12,&dst->sin_addr.s_addr,4);
	memcpy(p+20,data,n);
	return n;
}
static ssize_t echo_read(void *out);
static unsigned next_step(unsigned sec);
static int now(clockid_t id, struct timespec *t)
{
	(void)id;
	t->tv_sec=ms/1000;
	t->tv_nsec=(ms%1000)*1000000;
	return 0;
}
static int take_lock(const char *path, int flags, int mode)
{
	assert(!strcmp(path,"/var/run/bt10-latency.pid"));
	return open("/tmp/test-latency.pid",flags,mode);
}
#define fopen counters
#define clock_gettime now
#define sendto(fd,data,len,fl,dst,sz) echo_send(data,len,dst)
#define recv(fd,buf,n,flags) echo_read(buf)
#define poll(p,n,ms) ((void)(ms),count ? 1 : 0)
#define sleep next_step
#define open take_lock
#include "../asuswrt/release/src/router/rc/bt10_latency.c"
#undef open
#undef sleep
#undef poll
#undef recv
#undef sendto
#undef clock_gettime
#undef fopen

static ssize_t echo_read(void *out)
{
	if (count==2) ms+=epoch>=4 && phase!=4 ? 45 : 5;
	unsigned char *p=reply[--count];
	p[20]=ICMP_ECHOREPLY;
	p[22]=p[23]=0;
	unsigned short sum=ll_checksum(p+20,16);
	memcpy(p+22,&sum,2);
	memcpy(out,p,36);
	return 36;
}

static unsigned next_step(unsigned sec)
{
	assert(sec==3);
	if (phase==4) {
		if (epoch>=3 && epoch<13) assert(probes==6);
		if (epoch==13) {
			assert(probes==8);
			kill(getpid(),SIGTERM);
		}
		epoch++;
		ms+=3000;
		return 0;
	}
	if (epoch==7) {
		if (phase<2) {
			assert(!bt10_sqm_stats("eth7",0,NULL,NULL));
			assert(!bt10_sqm_stats("eth7",1,NULL,NULL));
			assert(marks[0] && marks[1]);
		} else assert(!f_exists(SQM_STATE) && !if_nametoindex(SQM_IFB));
	}
	if (epoch==(phase==1?9:7)) {
		if (phase==1) {
			/* Mock WAN bytes rise but real queues see no corresponding
			 * traffic. After two samples the controller must undo both. */
			assert(!f_exists(SQM_STATE) && !if_nametoindex(SQM_IFB));
			assert(!marks[0] && !marks[1]);
		}
		kill(getpid(),SIGTERM);
	}
	epoch++;
	ms+=3000;
	if (epoch>=4) { rx+=3600000; tx+=3500000; }
	return 0;
}

static void eligibility(void)
{
	struct ll_link link;
	assert(ll_enabled() && ll_link_read(&link)); /* upgrade, missing value */
	feature="0";
	assert(!ll_enabled() && !ll_link_read(&link));
	feature="1";
	assert(ll_enabled() && ll_link_read(&link));
	wan_mode="lb";
	assert(!ll_link_read(&link));
	wan_mode="fb";
	monitor="0";
	assert(!ll_link_read(&link));
	monitor="1";
	assert(ll_link_read(&link));
	struct ll_totals old={.ms=5000,.bytes={1000,2000},.total={20},.busy={10}};
	struct ll_totals next={.ms=8000,.bytes={3751000,7502000},.total={320},.busy={85}};
	struct ll_sample sample={0};
	assert(!ll_delta(&old,&next,&sample));
	assert(sample.cpu==25 && sample.rate[0]==10000 && sample.rate[1]==20000);
	next.busy[0]=5;
	assert(ll_delta(&old,&next,&sample));
	next.busy[0]=85;
	next.bytes[1]=1;
	assert(ll_delta(&old,&next,&sample));
	puts("PASS default, disabled, WAN mode, ping opt-out and counter resets");
}

int main(void)
{
	assert(!unshare(CLONE_NEWNET|CLONE_NEWNS));
	assert(!mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL));
	assert(!mount("tmpfs","/tmp","tmpfs",0,"mode=0700,size=1m"));
	assert(!SQM_IP("link","add","name","eth7","type","veth","peer","name","peer7"));
	assert(!SQM_IP("link","set","dev","eth7","up"));
	eligibility();
	for (phase=0;phase<5;phase++) {
		probes=epoch=ll_quit=0;
		ms=1000;
		manual=phase==3;
		if (phase==2) assert(!SQM_TC("qdisc","add","dev","eth7","root","handle","7:","fq_codel"));
		assert(!bt10_latency_main());
		if (phase==2 || phase==3) assert(!probes);
		assert(!f_exists(SQM_STATE) && !if_nametoindex(SQM_IFB) && !marks[0] && !marks[1]);
		if (phase==2) assert(!SQM_TC("qdisc","del","dev","eth7","root","handle","7:"));
		struct sqm_view v;
		assert(!sqm_view(if_nametoindex("eth7"),&v,1));
		assert(!v.root && !v.ingress && !v.external);
		printf("PASS %s\n",((const char *[]){"load activation and SIGTERM cleanup","bypassed queues released",
		       "existing external qdisc retained","manual QoS rate respected","30s idle probes"})[phase]);
	}
	assert(!ll_background(1));
	block_del=1;
	assert(ll_clean() && ll_pending() && marks[0] && marks[1]);
	feature="0";
	assert(bt10_latency_main() && ll_pending());
	block_del=0;
	assert(!bt10_latency_main());
	assert(!ll_pending() && !marks[0] && !marks[1]);
	puts("PASS delayed IPv4/IPv6 cleanup after xtables contention while disabled");
	return 0;
}
