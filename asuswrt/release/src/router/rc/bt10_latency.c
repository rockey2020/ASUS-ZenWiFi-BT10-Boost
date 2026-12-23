/* BT10 adaptive latency control. Keep network I/O and tc out of PID 1 and
 * the watchdog. Measurements are volatile and belong to one WAN session. */
#include "rc.h"
#include "bt10_latency.h"
#include "bt10_sqm.h"
#include <netinet/ip.h>
#include <netinet/ip_icmp.h>
#include <sys/prctl.h>
#include <poll.h>
#include <time.h>
#include <limits.h>

#define LL_PID "/var/run/bt10-latency.pid"
#define LL_CPUS 8
typedef unsigned long long ll_count;
struct ll_link {
	char wan[IFNAMSIZ];
	unsigned index, address, targets[LL_TARGETS];
};
struct ll_totals {
	ll_count bytes[2], shaped[2], busy[LL_CPUS], total[LL_CPUS], ms;
};
static volatile sig_atomic_t ll_quit;

static int ll_enabled(void)
{
	return bt10_adguard_enabled() && nvram_match("x_Setting","1") &&
	       !nvram_match("bt10_latency","0") && !f_exists("/tmp/reboot");
}

static ll_count ll_now(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC,&ts);
	return (ll_count)ts.tv_sec*1000 + ts.tv_nsec/1000000;
}

/* Only existing IPv4 WAN monitoring endpoints. Never resolve hostnames,
 * use a third-party speed test or send client data in probes. */
static void ll_target(struct ll_link *l, const char *address)
{
	struct in_addr a;
	if (!address || inet_pton(AF_INET,address,&a)!=1 || a.s_addr==l->address) return;
	unsigned first=ntohl(a.s_addr)>>24;
	if (!first || first==127 || first>=224 || (ntohl(a.s_addr)>>16)==0xa9fe) return;
	for (int i=0;i<LL_TARGETS;i++) {
		if (l->targets[i]==a.s_addr) return;
		if (!l->targets[i]) {
			l->targets[i]=a.s_addr;
			return;
		}
	}
}

static int ll_link_read(struct ll_link *l)
{
	int unit=wan_primary_ifunit();
	const char *dev;
	char key[40], dns[128], *save=NULL;
	memset(l,0,sizeof(*l));
	if (!ll_enabled() || !nvram_match("wandog_enable","1") || nvram_match("wans_mode","lb") ||
	    (nvram_match("qos_enable","1") && (!nvram_match("qos_type","1") ||
	     nvram_get_int("qos_ibw") || nvram_get_int("qos_obw") ||
	     nvram_get_int("qos_ibw1") || nvram_get_int("qos_obw1"))) ||
	    unit<WAN_UNIT_FIRST || unit>=WAN_UNIT_MAX || !is_wan_connect(unit) ||
	    !(dev=get_wan_ifname(unit)) || !sqm_device(dev) ||
	    (strncmp(dev,"eth",3) && strncmp(dev,"ppp",3) && strncmp(dev,"vlan",4)))
		return 0;
	strcpy(l->wan,dev);
	l->index=if_nametoindex(l->wan);
	if (!l->index || inet_pton(AF_INET,get_wanip(),&l->address)!=1 || !l->address) return 0;
	ll_target(l,nvram_safe_get("wandog_target"));
	if (!l->targets[0]) return 0;
	snprintf(key,sizeof(key),"wan%d_gateway",unit);
	ll_target(l,nvram_safe_get(key));
	snprintf(key,sizeof(key),"wan%d_dns",unit);
	snprintf(dns,sizeof(dns),"%s",nvram_safe_get(key));
	for (char *a=strtok_r(dns," ",&save);a;a=strtok_r(NULL," ",&save)) ll_target(l,a);
	return l->targets[1]!=0;
}

static unsigned short ll_checksum(const void *ptr, unsigned len)
{
	const unsigned char *p=ptr;
	unsigned sum=0;
	for (unsigned i=0;i<len;i+=2) sum+=((unsigned)p[i]<<8)|p[i+1];
	while (sum>>16) sum=(sum&65535)+(sum>>16);
	return htons((unsigned short)~sum);
}

static void ll_probe(const struct ll_link *l, struct ll_sample *s)
{
	struct echo { struct icmphdr icmp; unsigned serial, slot; };
	static unsigned serial;
	unsigned round=++serial;
	ll_count start[LL_TARGETS]={0};
	struct pollfd p={.fd=socket(AF_INET,SOCK_RAW|SOCK_CLOEXEC|SOCK_NONBLOCK,IPPROTO_ICMP),.events=POLLIN};
	int left=0;
	if (p.fd<0) return;
	if (setsockopt(p.fd,SOL_SOCKET,SO_BINDTODEVICE,l->wan,strlen(l->wan)+1)) goto out;
	for (unsigned i=0;i<LL_TARGETS && l->targets[i];++i) {
		struct echo q={0};
		struct sockaddr_in to={.sin_family=AF_INET,.sin_addr.s_addr=l->targets[i]};
		q.icmp.type=ICMP_ECHO;
		q.icmp.un.echo.id=htons((unsigned short)getpid());
		q.icmp.un.echo.sequence=htons((unsigned short)round);
		q.serial=round;
		q.slot=i;
		q.icmp.checksum=ll_checksum(&q,sizeof(q));
		start[i]=ll_now();
		if (sendto(p.fd,&q,sizeof(q),0,(void *)&to,sizeof(to))==sizeof(q)) ++left;
		else start[i]=0;
	}
	/* Bound both wait time and work on noisy links. */
	ll_count until=ll_now()+600;
	for (unsigned tries=0;left && tries<64 && !ll_quit;++tries) {
		ll_count now=ll_now();
		if (now>=until || poll(&p,1,(int)(until-now))!=1) break;
		unsigned char buf[128];
		ssize_t len=recv(p.fd,buf,sizeof(buf),0);
		if (len<20 || buf[0]>>4!=4) continue;
		unsigned off=(buf[0]&15)*4;
		struct echo r;
		if (off<20 || (size_t)len!=off+sizeof(r)) continue;
		memcpy(&r,buf+off,sizeof(r));
		unsigned i=r.slot;
		if (r.icmp.type!=ICMP_ECHOREPLY || r.icmp.code || i>=LL_TARGETS || !start[i] ||
		    r.icmp.un.echo.id!=htons((unsigned short)getpid()) || r.serial!=round ||
		    r.icmp.un.echo.sequence!=htons((unsigned short)round) ||
		    memcmp(buf+12,&l->targets[i],4) || ll_checksum(&r,sizeof(r))) continue;
		s->rtt[i]=1+(unsigned)(ll_now()-start[i]);
		start[i]=0;
		--left;
	}
out:
	close(p.fd);
}

static int ll_counters(const struct ll_link *l, const struct ll_policy *policy, struct ll_totals *v)
{
	char file[96], line[384];
	FILE *fp;
	memset(v,0,sizeof(*v));
	v->ms=ll_now();
	for (int i=0;i<2;++i) {
		snprintf(file,sizeof(file),"/sys/class/net/%s/statistics/%s_bytes",l->wan,i?"rx":"tx");
		if (!(fp=fopen(file,"r"))) return -1;
		int ok=fscanf(fp,"%llu",&v->bytes[i])==1;
		fclose(fp);
		if (!ok || (policy->path[i].cap && bt10_sqm_stats(l->wan,i,&v->shaped[i],NULL))) return -1;
	}
	if (!(fp=fopen("/proc/stat","r"))) return -1;
	while (fgets(line,sizeof(line),fp)) {
		unsigned i;
		ll_count user,nice,sys,idle,io,irq,soft,steal;
		if (strncmp(line,"cpu",3)) break;
		if (line[3]==' ' || sscanf(line,"cpu%u %llu %llu %llu %llu %llu %llu %llu %llu",
		    &i,&user,&nice,&sys,&idle,&io,&irq,&soft,&steal)!=9 || i>=LL_CPUS) continue;
		v->busy[i]=user+nice+sys+irq+soft+steal;
		v->total[i]=v->busy[i]+idle+io;
	}
	fclose(fp);
	return v->total[0] && l->index==if_nametoindex(l->wan) ? 0 : -1;
}

static int ll_delta(const struct ll_totals *before, const struct ll_totals *after, struct ll_sample *s)
{
	ll_count elapsed=after->ms-before->ms;
	if (elapsed<1000 || elapsed>10000) return -1;
	for (int i=0;i<2;i++) {
		ll_count diff=after->bytes[i]-before->bytes[i];
		if (diff>elapsed*2000000ULL ||
		    after->shaped[i]-before->shaped[i]>elapsed*2000000ULL) return -1;
		s->rate[i]=diff*8/elapsed;
		s->shaped[i]=(after->shaped[i]-before->shaped[i])*8/elapsed;
	}
	for (int i=0;i<LL_CPUS;i++) {
		ll_count ticks=after->total[i]-before->total[i];
		if (after->busy[i]-before->busy[i]>ticks || after->total[i]<before->total[i]) return -1;
		if (!ticks) continue;
		unsigned used=(after->busy[i]-before->busy[i])*100/ticks;
		if (used>s->cpu) s->cpu=used;
	}
	return 0;
}

/* Under download pressure only, carry an explicit background marking
 * through to the LAN transmit priority (WMM AC_BK). Do not promote
 * untrusted traffic, rewrite DSCP/ECN or overwrite routing marks. */
#define LL_BK4 SQM_STATE ".bk4"
#define LL_BK6 SQM_STATE ".bk6"
static int ll_pending(void)
{
	return f_exists(SQM_STATE) || f_exists(LL_BK4) || f_exists(LL_BK6);
}

static int ll_background(int active)
{
	int dirty=0;
	for (int i=0;i<2;i++) {
		const char *cmd[]={ i?"/usr/sbin/ip6tables":"/usr/sbin/iptables",
			"-t","mangle","-C","POSTROUTING","-o","br0",
			"-m","dscp","--dscp-class","CS1","-m","comment","--comment","bt10-latency-bk",
			"-j","CLASSIFY","--set-class","0:1",NULL };
		const char *marker=i?LL_BK6:LL_BK4;
		if (!active && !f_exists(marker)) continue;
		int status=SQM_EXEC(cmd);
		if (active) {
			/* Record each family before adding a rule. A crash or a busy
			 * xtables lock must not strand a mark after shaping stops. */
			if (status!=1 && status!=0) continue;
			FILE *fp=fopen(marker,"wxe");
			if (fp) fclose(fp);
			else if (errno!=EEXIST) continue;
			if (status==1) {
				cmd[3]="-A";
				SQM_EXEC(cmd);
			}
		} else {
			if (!status) {
				cmd[3]="-D";
				if (SQM_EXEC(cmd)) {
					dirty=1;
					continue;
				}
				cmd[3]="-C";
				status=SQM_EXEC(cmd);
			}
			if (status!=1 || (unlink(marker) && errno!=ENOENT)) dirty=1;
		}
	}
	return dirty;
}

static void ll_signal(int sig)
{
	(void)sig;
	ll_quit=1;
}

/* Only log transitions. Do not persist measurements, targets or clients. */
static void ll_report(const char *state)
{
	static const char *previous;
	if (!previous || strcmp(previous,state)) {
		syslog(LOG_INFO,"BT10 latency: %s",state);
		previous=state;
	}
}

static int ll_update(struct ll_policy *policy, struct ll_link *link, struct ll_totals *last)
{
	struct ll_link current;
	struct ll_totals now;
	struct ll_sample sample={0};
	unsigned up=policy->path[0].cap, down=policy->path[1].cap;
	if (!ll_link_read(&current)) {
		ll_report("waiting for eligible WAN, monitoring targets or automatic QoS");
		return -1;
	}
	if (memcmp(link,&current,sizeof(current))) {
		if (ll_active(policy)) {
			ll_report("WAN changed, releasing queues");
			return -1;
		}
		*link=current;
		ll_release(policy,0);
		memset(last,0,sizeof(*last));
	}
	if (ll_counters(link,policy,&now)) {
		ll_report("counters unavailable, leaving interface unmanaged");
		return -1;
	}
	/* Adaptive QoS may install its own tree even with automatic bandwidth.
	 * Avoid repeated ICMP probes while it owns the interface. The backend
	 * rechecks ownership immediately before making any change. */
	if (!ll_active(policy) && !policy->cooldown && now.ms>=policy->next_check) {
		struct sqm_view tree;
		if (sqm_view(link->index,&tree,0) || tree.external || tree.ingress || tree.root || tree.leaf) {
			ll_report("existing or unavailable WAN queue, deferring to current owner");
			ll_release(policy,10);
			*last=now;
			return 0;
		}
		policy->next_check=now.ms+30000;
	}
	if (!last->ms) {
		*last=now;
		return 0;
	}
	if (ll_delta(last,&now,&sample)) {
		ll_report("counter discontinuity, discarding measurements");
		return -1;
	}
	*last=now;
	/* After the first three idle attempts, probe at most every 30s
	 * until there is traffic again. Keep watching byte counters. */
	int idle=sample.rate[0]<256 && sample.rate[1]<256;
	if (idle && !policy->cooldown && !ll_active(policy) &&
	    policy->idle_checks>=3 && now.ms<policy->next_idle)
		return 0;
	if (!policy->cooldown && (idle || ll_trained(policy))) {
		ll_probe(link,&sample);
		policy->next_idle=idle ? now.ms+30000 : 0;
	}
	ll_observe(policy,&sample);
	if (!ll_active(policy) && !policy->cooldown)
		ll_report(ll_trained(policy) ? "monitoring, no shaping" : "waiting for two idle RTT baselines");
	if (up==policy->path[0].cap && down==policy->path[1].cap) return 0;

	/* Interface names can be recycled while we were waiting for a reply. */
	if (ll_quit || !ll_link_read(&current) || memcmp(link,&current,sizeof(current)) ||
	    bt10_sqm_apply(link->wan,policy->path[0].cap,policy->path[1].cap)) {
		ll_report("queue change aborted, reverting");
		return -1;
	}
	if (policy->cooldown)
		ll_report("protection triggered, cooling down");
	else if (ll_active(policy)) ll_report("shaping under load");
	if (!!down!=!!policy->path[1].cap && ll_background(policy->path[1].cap!=0)) return -1;
	syslog(LOG_INFO,"BT10 latency: %s up %u down %u kbit/s (0 = unmanaged)",
		link->wan,policy->path[0].cap,policy->path[1].cap);
	/* Refresh counters including the new queue before checking coverage. */
	return ll_counters(link,policy,last);
}

static int ll_clean(void)
{
	int dirty=ll_background(0);
	return bt10_sqm_stop() || dirty;
}

int bt10_latency_main(void)
{
	struct ll_policy policy={0};
	struct ll_link link={0};
	struct ll_totals last={0};
	int fd=open(LL_PID,O_RDWR|O_CREAT|O_NOFOLLOW|O_CLOEXEC,0600);
	if (fd<0 || flock(fd,LOCK_EX|LOCK_NB)) return 1;
	signal(SIGTERM,ll_signal);
	signal(SIGINT,ll_signal);
	signal(SIGCHLD,SIG_DFL);
	char pid[32];
	int len=snprintf(pid,sizeof(pid),"%d\n",(int)getpid());
	if (prctl(PR_SET_NAME,"bt10-latency",0,0,0) || ftruncate(fd,0) ||
	    write(fd,pid,len)!=len) return 1;
	/* Recover queues left by a crash. Never learn from a stale cap. */
	int dirty=ll_clean();
	while (!ll_quit && ll_enabled()) {
		if (dirty) dirty=ll_clean();
		else if (ll_update(&policy,&link,&last)) {
			if (ll_active(&policy) || ll_pending()) dirty=ll_clean();
			ll_release(&policy,60);
			memset(&last,0,sizeof(last));
		}
		if (!ll_quit) sleep(3);
	}
	int ret=ll_clean();
	for (int i=0;ret && i<2;i++) {
		usleep(100000);
		ret=ll_clean();
	}
	ll_report(ret ? "cleanup pending" : "stopped");
	ftruncate(fd,0);
	close(fd);
	return ret!=0;
}

static pid_t ll_pid(void)
{
	char buf[64], name[32];
	long pid;
	FILE *fp=fopen(LL_PID,"r");
	if (!fp) return 0;
	int ok=fscanf(fp,"%ld",&pid)==1 && pid>1 && pid<=INT_MAX;
	fclose(fp);
	if (!ok) return 0;
	snprintf(buf,sizeof(buf),"/proc/%ld/comm",pid);
	if (!(fp=fopen(buf,"r"))) return 0;
	ok=fgets(name,sizeof(name),fp) && !strcmp(name,"bt10-latency\n");
	fclose(fp);
	struct stat exe, self;
	snprintf(buf,sizeof(buf),"/proc/%ld/exe",pid);
	return ok && !stat(buf,&exe) && !stat("/sbin/rc",&self) &&
	       exe.st_dev==self.st_dev && exe.st_ino==self.st_ino ? (pid_t)pid : 0;
}

static void ll_launch(void)
{
	char *cmd[]={"/sbin/rc","--bt10-latency",NULL};
	pid_t child;
	if (getpid()==1 && !ll_pid())
		_eval(cmd,NULL,0,&child);
}

void start_bt10_latency(void)
{
	if (ll_enabled()) ll_launch();
}

void stop_bt10_latency(void)
{
	pid_t pid=ll_pid();
	if (pid>1) {
		kill(pid,SIGTERM);
		/* A controller running an iproute2 transaction exits after undoing
		 * its own changes. Never kill an in-flight tc operation. */
		for (int i=0;i<20 && ll_pid()==pid;i++) usleep(50000);
	} else if (!ll_enabled() && ll_pending()) ll_launch();
}

void check_bt10_latency(void)
{
	static long next;
	long now=uptime();
	if (now<next || f_exists("/tmp/reboot")) return;
	next=now+30;
	if (ll_enabled()) {
		if (!ll_pid()) notify_rc("start_bt10latency");
	} else if (ll_pid() || ll_pending()) notify_rc("stop_bt10latency");
}
