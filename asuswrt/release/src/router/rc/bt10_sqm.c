/* Manual BT10 WAN shaping. All tc operations and monitoring run in a
 * separate process. Never disable hardware acceleration or change ASUS QoS. */
#include "rc.h"
#ifdef RTCONFIG_BWDPI
#include <bwdpi.h>
#endif
#include "../shared/bt10_qos.h"
#include "bt10_sqm.h"
#include <limits.h>
#include <sys/prctl.h>
#include <time.h>

#define SQM_PID SQM_RUN_DIR "/bt10-sqm.pid"
#define SQM_STATUS SQM_RUN_DIR "/bt10-sqm.status"
#define SQM_CPUS 8
#define SQM_WINDOWS 3
typedef unsigned long long sqm_count;

struct sqm_sample {
	sqm_count ms, total[SQM_CPUS], busy[SQM_CPUS], wan[2], queued[2];
};

struct sqm_monitor {
	char wan[IFNAMSIZ];
	unsigned index, mode, rate[2];
	struct sqm_sample last;
	unsigned hot, bypass[2], invalid, cpu;
	int coverage[2];
};

static volatile sig_atomic_t sqm_quit;
/* PID 1 can start a successor while the old worker finishes a tc operation. */
static pid_t sqm_stopping;

static int sqm_requested(void)
{
	const char *mode=nvram_safe_get("bt10_sqm");
	return *mode && strcmp(mode,"0") && !f_exists("/tmp/reboot");
}

static int sqm_parse_rate(const char *s, unsigned *value)
{
	unsigned rate=0;
	if (!s || !*s || strlen(s)>8) return -1;
	for (; *s; s++) {
		if (*s<'0' || *s>'9') return -1;
		rate=rate*10+(*s-'0');
	}
	if (!sqm_rate_valid(rate)) return -1;
	*value=rate;
	return 0;
}

static int sqm_settings(struct sqm_monitor *m)
{
	m->mode=nvram_match("bt10_sqm","1") ? SQM_HTB :
	        nvram_match("bt10_sqm","2") ? SQM_CAKE : 0;
	return !m->mode || sqm_parse_rate(nvram_safe_get("bt10_sqm_up"),&m->rate[0]) ||
	       sqm_parse_rate(nvram_safe_get("bt10_sqm_down"),&m->rate[1]) ||
	       (!m->rate[0] && !m->rate[1]);
}

static const char *sqm_wan(void)
{
	int unit=wan_primary_ifunit();
	const char *dev;
	if (!is_router_mode() || nvram_match("re_mode","1") || !nvram_match("x_Setting","1") ||
	    nvram_match("wans_mode","lb") || unit<WAN_UNIT_FIRST || unit>=WAN_UNIT_MAX ||
	    !is_wan_connect(unit) || !(dev=get_wan_ifname(unit)) || !sqm_device(dev) ||
	    (strncmp(dev,"eth",3) && strncmp(dev,"ppp",3) && strncmp(dev,"vlan",4)))
		return NULL;
	return dev;
}

static int sqm_same_wan(const struct sqm_monitor *m)
{
	const char *dev=sqm_wan();
	return dev && m->index && !strcmp(m->wan,dev) && m->index==if_nametoindex(dev);
}

/* Sample counters only on the selected logical WAN. TX is compared with
 * qdisc departures. RX is compared with matching redirects before IFB drops. */
static int sqm_measure(const struct sqm_monitor *m, struct sqm_sample *s)
{
	char path[96], line[384];
	struct timespec ts;
	if (clock_gettime(CLOCK_MONOTONIC,&ts)) return -1;
	s->ms=(sqm_count)ts.tv_sec*1000+ts.tv_nsec/1000000;
	for (int i=0; i<2; i++) {
		if (!m->rate[i]) continue;
		snprintf(path,sizeof(path),"/sys/class/net/%s/statistics/%s_bytes",m->wan,i?"rx":"tx");
		FILE *fp=fopen(path,"r");
		if (!fp) return -1;
		int ok=fscanf(fp,"%llu",&s->wan[i])==1;
		fclose(fp);
		if (!ok || sqm_counters(m->wan,i,i ? NULL : &s->queued[i],NULL,
		                        i ? &s->queued[i] : NULL)) return -1;
	}
	FILE *fp=fopen("/proc/stat","r");
	if (!fp) return -1;
	while (fgets(line,sizeof(line),fp)) {
		unsigned i;
		sqm_count user,nice,sys,idle,io,irq,soft,steal;
		if (strncmp(line,"cpu",3)) break;
		if (line[3]==' ' || sscanf(line,"cpu%u %llu %llu %llu %llu %llu %llu %llu %llu",
		    &i,&user,&nice,&sys,&idle,&io,&irq,&soft,&steal)!=9 || i>=SQM_CPUS) continue;
		s->busy[i]=user+nice+sys+irq+soft+steal;
		s->total[i]=s->busy[i]+idle+io;
	}
	fclose(fp);
	return s->total[0] && m->index==if_nametoindex(m->wan) ? 0 : -1;
}

static void sqm_reset_windows(struct sqm_monitor *m)
{
	m->hot=m->cpu=m->bypass[0]=m->bypass[1]=0;
	m->coverage[0]=m->coverage[1]=-1;
}

/* Bad counters or idle links are not evidence of bypass. Require three
 * consecutive useful windows in the same direction on the same WAN. */
static const char *sqm_evaluate(struct sqm_monitor *m, const struct sqm_sample *now)
{
	const struct sqm_sample *prev=&m->last;
	sqm_count ms=now->ms-prev->ms;
	m->cpu=0;
	if (ms<1000 || ms>10000) goto invalid;
	for (int i=0; i<SQM_CPUS; i++) {
		sqm_count ticks=now->total[i]-prev->total[i], busy=now->busy[i]-prev->busy[i];
		if (now->total[i]<prev->total[i] || busy>ticks) goto invalid;
		if (ticks && busy*100/ticks>m->cpu) m->cpu=busy*100/ticks;
	}
	for (int i=0; i<2; i++) {
		sqm_count wan=now->wan[i]-prev->wan[i], queued=now->queued[i]-prev->queued[i];
		/* Reject resets, wraps and rates well above the 10 Gb/s PHY. */
		if (wan>ms*2000000ULL || queued>ms*2000000ULL) goto invalid;
		unsigned threshold=m->rate[i]<4096 ? m->rate[i]/4 : 1024;
		m->coverage[i]=-1;
		if (threshold && wan*8>=ms*threshold)
			m->coverage[i]=queued>=wan ? 100 : (int)(queued*100/wan);
		m->bypass[i]=m->coverage[i]>=0 && m->coverage[i]<75 ? m->bypass[i]+1 : 0;
	}
	m->invalid=0;
	m->hot=m->cpu>=95 ? m->hot+1 : 0;
	if (m->hot>=SQM_WINDOWS) return "cpu";
	if (m->bypass[0]>=SQM_WINDOWS || m->bypass[1]>=SQM_WINDOWS) return "bypass";
	return "active";
invalid:
	sqm_reset_windows(m);
	return ++m->invalid>=SQM_WINDOWS ? "error" : "active";
}

static const char *sqm_poll(struct sqm_monitor *m)
{
	if (bt10_qos_conflict() || nvram_match("restart_qo","1")) return "qos";
	const char *dev=sqm_wan();
	unsigned index=dev ? if_nametoindex(dev) : 0;
	if (!index) return "wan";
	if (index!=m->index || strcmp(dev,m->wan)) {
		strcpy(m->wan,dev);
		m->index=index;
		m->last.ms=m->invalid=0;
		sqm_reset_windows(m);
		int result=bt10_sqm_apply(m->wan,m->rate[0],m->rate[1],m->mode);
		if (result) {
			if (!sqm_same_wan(m)) return "wan";
			return result==SQM_CONFLICT ? "conflict" : "error";
		}
	}
	struct sqm_sample now={0};
	int failed=sqm_measure(m,&now);
	/* A link may get renamed or replaced while ip/tc or netlink runs. */
	if (!sqm_same_wan(m)) return "wan";
	if (bt10_qos_conflict() || nvram_match("restart_qo","1")) return "qos";
	if (failed) return "error";
	const char *state=m->last.ms ? sqm_evaluate(m,&now) : "active";
	m->last=now;
	return state;
}

/* Re-read settings even if the apply notification was lost. Only a new
 * configuration or explicit restart releases a CPU/coverage trip. A setup
 * error or conflict belongs to one WAN instance, never its replacement. */
static const char *sqm_refresh(struct sqm_monitor *m, const char *blocked)
{
	struct sqm_monitor next={0};
	int invalid=sqm_settings(&next);
	if (invalid || (blocked && !strcmp(blocked,"invalid")) ||
	    m->mode!=next.mode || m->rate[0]!=next.rate[0] || m->rate[1]!=next.rate[1]) {
		*m=next;
		sqm_reset_windows(m);
		return invalid ? "invalid" : NULL;
	}
	if (blocked && (!strcmp(blocked,"error") || !strcmp(blocked,"conflict")) &&
	    !sqm_same_wan(m)) return "wan";
	return blocked;
}

static void sqm_report(const char *state, const struct sqm_monitor *m)
{
	static const char *previous;
	if (!previous || strcmp(previous,state)) {
		syslog(LOG_INFO,"BT10 SQM %s",state);
		previous=state;
	}
	char tmp[]=SQM_STATUS ".XXXXXX", line[128];
	int fd=mkstemp(tmp);
	if (fd<0) return;
	int n=snprintf(line,sizeof(line),"%s %s %u %u %u %u %d %d %ld\n",state,*m->wan ? m->wan : "-",
	              m->mode,m->rate[0],m->rate[1],m->cpu,m->coverage[0],m->coverage[1],(long)uptime());
	int ok=n>0 && n<(int)sizeof(line) && write(fd,line,n)==n;
	if (close(fd) || !ok || rename(tmp,SQM_STATUS)) unlink(tmp);
}

/* A watchdog replacement is not an explicit retry. Recover a recorded
 * trip from this boot, even when the last report is too old for the UI.
 * A normal stop writes "off" and a change of settings clears the trip
 * in sqm_refresh(). Never restore an active queue from a status file. */
static const char *sqm_restore_trip(struct sqm_monitor *m)
{
	FILE *fp=fopen(SQM_STATUS,"r");
	if (!fp) return NULL;
	struct sqm_monitor last={0};
	char state[16], extra;
	long stamp;
	int fields=fscanf(fp,"%15[a-z] %15[a-zA-Z0-9_.-] %1u %8u %8u %3u %4d %4d %9ld %c",
	                  state,last.wan,&last.mode,&last.rate[0],&last.rate[1],&last.cpu,
	                  &last.coverage[0],&last.coverage[1],&stamp,&extra);
	fclose(fp);
	if (fields!=9 || !sqm_device(last.wan) || stamp<0 || stamp>uptime() ||
	    last.cpu>100 || last.coverage[0]<-1 || last.coverage[0]>100 ||
	    last.coverage[1]<-1 || last.coverage[1]>100) return NULL;
	const char *trip=!strcmp(state,"cpu") ? "cpu" : !strcmp(state,"bypass") ? "bypass" : NULL;
	if (trip) *m=last;
	return trip;
}

static void sqm_signal(int sig)
{
	(void)sig;
	sqm_quit=1;
}

static int sqm_pending(void)
{
	return !access(SQM_STATE,F_OK);
}

int bt10_sqm_main(void)
{
	int fd=open(SQM_PID,O_RDWR|O_CREAT|O_NOFOLLOW|O_CLOEXEC,0600);
	if (fd<0) return 1;
	/* Wait in the successor, never in PID 1. Serialize rapid re-applies
	 * and bound the wait if an old worker is stuck in the kernel. */
	int gate=open(SQM_PID ".start",O_RDWR|O_CREAT|O_NOFOLLOW|O_CLOEXEC,0600);
	if (gate<0 || flock(gate,LOCK_EX|LOCK_NB)) return 1;
	for (int i=0; flock(fd,LOCK_EX|LOCK_NB); i++) {
		if (errno!=EWOULDBLOCK || i>=300) return 1;
		usleep(100000);
	}
	signal(SIGTERM,sqm_signal);
	signal(SIGINT,sqm_signal);
	signal(SIGCHLD,SIG_DFL);
	char pid[32];
	int n=snprintf(pid,sizeof(pid),"%d\n",(int)getpid());
	if (prctl(PR_SET_NAME,"bt10-sqm",0,0,0) || ftruncate(fd,0) || write(fd,pid,n)!=n)
		return 1;

	close(gate);
	struct sqm_monitor m={0};
	sqm_reset_windows(&m);
	const char *blocked=sqm_restore_trip(&m);
	/* Clean stale state after a crash. CPU/bypass trips stay latched until
	 * restart_bt10sqm or reboot, even if the WAN temporarily disconnects. */
	int cleanup=sqm_pending();
	while (!sqm_quit && sqm_requested()) {
		blocked=sqm_refresh(&m,blocked);
		const char *state=blocked;
		if (!cleanup && !state) state=sqm_poll(&m);
		if (!state || strcmp(state,"active")) {
			if (state && (!strcmp(state,"qos") || !strcmp(state,"wan"))) {
				blocked=NULL;
				*m.wan=0;
				m.index=0;
				sqm_reset_windows(&m);
			} else if (state) blocked=state;
			cleanup=sqm_pending() && bt10_sqm_stop();
			if (cleanup) state="cleanup";
			else if (!state) continue;
		}
		sqm_report(state,&m);
		if (!sqm_quit) sleep(3);
	}
	int ret=sqm_pending() && bt10_sqm_stop();
	for (int i=0; ret && i<2; i++) {
		usleep(100000);
		ret=bt10_sqm_stop();
	}
	sqm_report(ret ? "cleanup" : "off",&m);
	ftruncate(fd,0);
	close(fd);
	return ret!=0;
}

static pid_t sqm_pid(void)
{
	char buf[64], name[32];
	long pid;
	FILE *fp=fopen(SQM_PID,"r");
	if (!fp) return 0;
	int ok=fscanf(fp,"%ld",&pid)==1 && pid>1 && pid<=INT_MAX;
	fclose(fp);
	if (!ok) return 0;
	snprintf(buf,sizeof(buf),"/proc/%ld/comm",pid);
	if (!(fp=fopen(buf,"r"))) return 0;
	ok=fgets(name,sizeof(name),fp) && !strcmp(name,"bt10-sqm\n");
	fclose(fp);
	struct stat exe, self;
	snprintf(buf,sizeof(buf),"/proc/%ld/exe",pid);
	return ok && !stat(buf,&exe) && !stat("/sbin/rc",&self) &&
	       exe.st_dev==self.st_dev && exe.st_ino==self.st_ino ? (pid_t)pid : 0;
}

void start_bt10_sqm(void)
{
	char *cmd[]={"/sbin/rc","--bt10-sqm",NULL};
	pid_t child;
	if (getpid()!=1 || (!sqm_requested() && !sqm_pending())) return;
	pid_t current=sqm_pid();
	if (!current || current==sqm_stopping) _eval(cmd,NULL,0,&child);
	sqm_stopping=0;
}

void stop_bt10_sqm(void)
{
	pid_t pid=sqm_pid();
	if (pid>1) {
		if (!kill(pid,SIGTERM)) sqm_stopping=pid;
	} else if (!sqm_pending()) {
		/* Explicit stop/reapply while a failed worker is absent. */
		unlink(SQM_STATUS);
	} else if (!sqm_requested()) start_bt10_sqm();
}

void pause_bt10_sqm(void)
{
	/* Do not clear a latched CPU/bypass trip during stock QoS reloads. */
	if (!sqm_pending()) return;
	stop_bt10_sqm();
	for (int i=0; i<20 && sqm_stopping && sqm_pid()==sqm_stopping; i++)
		usleep(50000);
}

void check_bt10_sqm(void)
{
	static long next;
	long now=uptime();
	if (now<next || f_exists("/tmp/reboot")) return;
	next=now+30;
	if (sqm_requested()) {
		if (!sqm_pid()) notify_rc("start_bt10sqm");
	} else if (sqm_pid() || sqm_pending()) notify_rc("stop_bt10sqm");
}
