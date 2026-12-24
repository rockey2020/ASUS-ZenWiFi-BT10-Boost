/* cc -O2 -Wall -Wextra -Werror tools/test-bt10-sqm-policy.c -o /tmp/test-policy
 * Run with no arguments for policy tests. In the same Linux VM as
 * test-bt10-sqm.c, add --netns for the actual rc worker and qdiscs. */
#ifdef NDEBUG
#error Assertions are required to isolate the network test.
#endif
#define _GNU_SOURCE
#include <assert.h>
#include <sched.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <syslog.h>
#include <unistd.h>

/* Supply only the ASUS services and NVRAM, not any of the SQM logic. */
#define __RC_H__
#define SQM_RUN_DIR "."
#define WAN_UNIT_FIRST 0
#define WAN_UNIT_MAX 2
static const char *device="eth0";
static int route=1, link_up=1, unit, live, link_check;
static int wan_primary_ifunit(void) { return unit; }
static int is_router_mode(void) { return route; }
static int is_wan_connect(int u)
{
	/* Simulate the link dropping after lookup but before sample acceptance. */
	if (live && !access("mock-drop",F_OK)) return !link_check++;
	return u==unit && link_up;
}
static const char *get_wan_ifname(int u) { return u==unit ? device : NULL; }
static int f_exists(const char *path) { (void)path; return 0; }
static long clock_seconds=42;
static long uptime(void) { return clock_seconds; }
static void notify_rc(const char *cmd) { (void)cmd; abort(); }
static void _eval(char *const argv[], const char *path, int timeout, pid_t *pid)
{
	(void)argv; (void)path; (void)timeout; (void)pid;
	abort();
}
static const char *nvram_safe_get(const char *key)
{
	if (live && !access("mock-rate",F_OK) && !strcmp(key,"bt10_sqm_up")) return "7500";
	if (live && !access("mock-cake",F_OK) && !strcmp(key,"bt10_sqm")) return "2";
	const char *v=getenv(key);
	return v ? v : "";
}
static int nvram_get_int(const char *key) { return atoi(nvram_safe_get(key)); }
static int nvram_match(const char *key, const char *v)
{
	if (live && !strcmp(key,"qos_enable") && !access("mock-qos",F_OK)) return !strcmp(v,"1");
	return !strcmp(nvram_safe_get(key),v);
}
#include "../asuswrt/release/src/router/rc/bt10_sqm.c"

static void settings(void)
{
	struct sqm_monitor m={0};
	/* R34 NVRAM has none of the three SQM variables. */
	unsetenv("bt10_sqm");
	unsetenv("bt10_sqm_up");
	unsetenv("bt10_sqm_down");
	assert(!sqm_requested() && sqm_settings(&m));
	setenv("bt10_sqm","0",1);
	assert(!sqm_requested());
	setenv("bt10_sqm","1",1);
	setenv("bt10_sqm_up","0",1);
	setenv("bt10_sqm_down","0",1);
	assert(sqm_requested() && sqm_settings(&m));
	const char *bad[]={"", "-1", "+64", " 64", "64 ", "63", "10000001", "64kbit", "4294967360"};
	for (unsigned i=0; i<sizeof(bad)/sizeof(bad[0]); i++) {
		setenv("bt10_sqm_up",bad[i],1);
		assert(sqm_settings(&m));
	}
	setenv("bt10_sqm_up","64",1);
	assert(!sqm_settings(&m) && m.rate[0]==64 && !m.rate[1]);
	setenv("bt10_sqm_up","0",1);
	setenv("bt10_sqm_down","10000000",1);
	setenv("bt10_sqm","2",1);
	assert(!sqm_settings(&m) && !m.rate[0] && m.rate[1]==10000000 && m.mode==2);
	setenv("bt10_sqm","2foo",1);
	assert(sqm_settings(&m));
	setenv("bt10_sqm","1",1);
	setenv("bt10_sqm_up","10000",1);
	setenv("bt10_sqm_down","12000",1);
	setenv("x_Setting","1",1);
	setenv("re_mode","0",1);
	setenv("wans_mode","lb",1);
	assert(!sqm_wan());
	setenv("wans_mode","fo",1);
	setenv("qos_enable","1",1);
	for (int i=0;i<=3;i++) {
		char qos_type[]={(char)('0'+i),0};
		setenv("qos_type",qos_type,1);
		assert(!strcmp(sqm_poll(&m),"qos"));
	}
	setenv("qos_enable","0",1);
	setenv("rb_enable","1",1);
	assert(!strcmp(sqm_poll(&m),"qos"));
	setenv("rb_enable","0",1);
	setenv("rog_enable","1",1);
	assert(!strcmp(sqm_poll(&m),"qos"));
	setenv("rog_enable","0",1);
	setenv("restart_qo","1",1);
	assert(!strcmp(sqm_poll(&m),"qos"));
	setenv("restart_qo","0",1);
	route=0;
	assert(!strcmp(sqm_poll(&m),"wan"));
	route=1;
	setenv("re_mode","1",1);
	assert(!sqm_wan());
	setenv("re_mode","0",1);
	link_up=0;
	assert(!sqm_wan());
	link_up=1;
	unit=WAN_UNIT_MAX;
	assert(!sqm_wan());
	unit=1;
	setenv("wans_mode","fb",1);
	assert(sqm_wan());
	unit=0;
	setenv("x_Setting","0",1);
	assert(!sqm_wan());
	setenv("x_Setting","1",1);
	device="br0";
	assert(!sqm_wan());
	device="ppp0";
	assert(sqm_wan());
	device="vlan2";
	assert(sqm_wan());
	device="eth0";
	assert(sqm_wan());
	assert(!sqm_refresh(&m,NULL));
	m.index=123;
	m.last.ms=3000;
	m.hot=m.bypass[0]=2;
	assert(!strcmp(sqm_refresh(&m,"cpu"),"cpu"));
	assert(!strcmp(sqm_refresh(&m,"bypass"),"bypass"));
	assert(!strcmp(sqm_refresh(&m,"error"),"wan"));
	setenv("bt10_sqm_down","0",1);
	assert(!sqm_refresh(&m,"cpu") && !m.index && !m.last.ms && !m.hot && !m.bypass[0]);
	setenv("bt10_sqm_down","bad",1);
	assert(!strcmp(sqm_refresh(&m,NULL),"invalid"));
	setenv("bt10_sqm_down","0",1);
	assert(!sqm_refresh(&m,"invalid"));
	setenv("bt10_sqm_down","12000",1);
	puts("PASS default off, direction bounds, role, WAN changes, QoS reload, trips and config recovery");
}

static const char *step(struct sqm_monitor *m, unsigned cpu, unsigned up, unsigned down)
{
	struct sqm_sample next=m->last;
	next.ms+=3000;
	next.total[3]+=100;
	next.busy[3]+=cpu;
	for (int i=0;i<2;i++) {
		unsigned coverage=i?down:up;
		if (coverage>100) continue; /* Idle. */
		next.wan[i]+=500000;
		next.queued[i]+=5000*coverage;
	}
	const char *result=sqm_evaluate(m,&next);
	m->last=next;
	return result;
}

static void policy(void)
{
	struct sqm_monitor m={.rate={10000,12000}};
	for (int i=0;i<5;i++)
		assert(!strcmp(step(&m,94,75,75),"active") && m.cpu==94 && m.coverage[0]==75);
	assert(!strcmp(step(&m,99,0,0),"active"));
	assert(!strcmp(step(&m,99,0,0),"active"));
	assert(!strcmp(step(&m,10,101,101),"active") && m.coverage[0]==-1 && m.coverage[1]==-1);
	for (int i=0;i<4;i++) assert(!strcmp(step(&m,20,i%2?0:100,i%2?100:0),"active"));
	sqm_reset_windows(&m);
	for (int i=0;i<3;i++) assert(!strcmp(step(&m,30,74,100),i==2?"bypass":"active"));
	sqm_reset_windows(&m);
	for (int i=0;i<3;i++) assert(!strcmp(step(&m,30,100,0),i==2?"bypass":"active"));
	sqm_reset_windows(&m);
	m.rate[0]=0;
	for (int i=0;i<3;i++)
		assert(!strcmp(step(&m,95,0,100),i==2?"cpu":"active") && m.coverage[0]==-1);
	sqm_reset_windows(&m);
	for (int i=0;i<3;i++) {
		struct sqm_sample reset=m.last;
		reset.ms+=3000;
		reset.wan[1]=0;
		assert(!strcmp(sqm_evaluate(&m,&reset),i==2?"error":"active"));
	}
	puts("PASS per-core pressure, separate coverage streaks, idle, disabled direction and counter resets");
}

static void wait_status(const char *prefix)
{
	for (int i=0;i<150;i++) {
		FILE *fp=fopen(SQM_STATUS,"r");
		if (fp) {
			char line[128];
			int ok=fgets(line,sizeof(line),fp) && !strncmp(line,prefix,strlen(prefix));
			fclose(fp);
			if (ok) return;
		}
		usleep(50000);
	}
	assert(!"worker status timeout");
}

static void marker(const char *path)
{
	int fd=creat(path,0600);
	assert(fd>=0 && !close(fd));
}

static pid_t launch(void)
{
	pid_t child=fork();
	assert(child>=0);
	if (!child) _exit(bt10_sqm_main());
	return child;
}

static void check_trips(void)
{
	/* A delayed watchdog takes over a worker with a reported trip. Verify
	 * a fresh report, not just the previous process's status file. */
	struct sqm_monitor m={.wan="eth0",.mode=SQM_CAKE,.rate={7500,12000},.cpu=99,.coverage={-1,-1}};
	sqm_report("cpu",&m);
	clock_seconds=100;
	pid_t child=launch();
	wait_status("cpu eth0 2 7500 12000 99 -1 -1 100\n");
	assert(!sqm_pending() && !kill(child,SIGKILL));
	int status;
	assert(waitpid(child,&status,0)==child && WIFSIGNALED(status));
	clock_seconds=160;
	child=launch();
	wait_status("cpu eth0 2 7500 12000 99 -1 -1 160\n");
	assert(!sqm_pending() && !kill(child,SIGTERM));
	assert(waitpid(child,&status,0)==child && WIFEXITED(status) && !WEXITSTATUS(status));
	wait_status("off ");
	child=launch();
	wait_status("active eth0 2 7500 12000 ");
	assert(sqm_pending() && !kill(child,SIGTERM));
	assert(waitpid(child,&status,0)==child && WIFEXITED(status) && !WEXITSTATUS(status));
	m.cpu=10;
	m.coverage[0]=30;
	sqm_report("bypass",&m);
	clock_seconds=200;
	child=launch();
	wait_status("bypass eth0 2 7500 12000 10 30 -1 200\n");
	assert(!sqm_pending() && !unlink("mock-rate"));
	wait_status("active eth0 2 10000 12000 ");
	assert(sqm_pending() && !kill(child,SIGTERM));
	assert(waitpid(child,&status,0)==child && WIFEXITED(status) && !WEXITSTATUS(status));
	assert(!sqm_pending() && !if_nametoindex(SQM_IFB));
	sqm_report("bypass",&m);
	stop_bt10_sqm();
	assert(access(SQM_STATUS,F_OK));
	puts("PASS CPU and bypass trips survive watchdog recovery, clear on reapply or changed settings");
}

static void worker(void)
{
	assert(!unshare(CLONE_NEWNET|CLONE_NEWNS));
	assert(!mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL));
	assert(!mount("tmpfs","/tmp","tmpfs",0,"mode=0700,size=1m"));
	assert(!mount("sysfs","/sys","sysfs",0,NULL));
	assert(!chdir("/tmp"));
	assert(!SQM_IP("link","add","name","eth0","type","veth","peer","name","peer0"));
	assert(!SQM_IP("link","set","dev","eth0","up"));
	assert(!SQM_IP("link","set","dev","peer0","up"));
	live=1;
	int lock=open(SQM_PID,O_RDWR|O_CREAT,0600);
	assert(lock>=0 && !flock(lock,LOCK_EX));
	pid_t child=fork();
	assert(child>=0);
	if (!child) {
		close(lock);
		_exit(bt10_sqm_main());
	}
	/* The predecessor needs longer than PID 1's one-second wait. */
	usleep(1300000);
	assert(!sqm_pending() && !close(lock));
	wait_status("active eth0 1 10000 12000 0 -1 -1 42\n");
	assert(!bt10_sqm_stats("eth0",0,NULL,NULL) && !bt10_sqm_stats("eth0",1,NULL,NULL));
	marker("mock-rate");
	wait_status("active eth0 1 7500 12000 0 -1 -1 42\n");
	struct sqm_state installed;
	assert(!sqm_read(&installed) && installed.up==7500 && installed.down==12000);
	marker("mock-cake");
	wait_status("active eth0 2 7500 12000 ");
	assert(!sqm_read(&installed) && installed.mode==SQM_CAKE);
	marker("mock-drop");
	wait_status("wan - ");
	assert(!if_nametoindex(SQM_IFB) && !sqm_pending());
	assert(!unlink("mock-drop"));
	wait_status("active eth0 2 7500 12000 ");
	marker("mock-qos");
	wait_status("qos - ");
	assert(!if_nametoindex(SQM_IFB) && !sqm_pending());
	assert(!unlink("mock-qos"));
	wait_status("active eth0 ");
	assert(!kill(child,SIGTERM));
	int status;
	assert(waitpid(child,&status,0)==child && WIFEXITED(status) && !WEXITSTATUS(status));
	wait_status("off ");
	struct sqm_view v;
	assert(!sqm_view(if_nametoindex("eth0"),&v,1) && !v.root && !v.ingress && !v.external);
	assert(!if_nametoindex(SQM_IFB) && !sqm_pending());
	puts("PASS delayed takeover, live rate/mode changes, mid-sample WAN loss, QoS, reactivation and cleanup");
	check_trips();
}

int main(int argc, char **argv)
{
	assert(argc==1 || (argc==2 && !strcmp(argv[1],"--netns")));
	settings();
	policy();
	if (argc==2) worker();
	return 0;
}
