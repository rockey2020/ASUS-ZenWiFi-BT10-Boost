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
#define BH_PKTFWD_DHD "pktfwd_dhd"
#define BH_PKTFWD_WL "pktfwd_wl"
#define BH_EBTABLES "./mock-ebtables"
#define BH_FC "./mock-fc"
static unsigned fake_index(const char *dev);
#define if_nametoindex fake_index
#include <sys/socket.h>
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
/* The serialization test must publish missing RTT without opening ICMP.
 * When mock_icmp_us > 0, synthesize an ICMP echo reply over a local socketpair
 * so tick() tests can also exercise live regulating/activating siblings. */
static int mock_icmp_us;
static int mock_icmp_peer = -1;
static int fail_pktfwd_wr; /* bit0: dhd wr, bit1: wl wr, bit2: fail dhd wr after skip */
static int fail_pktfwd_dhd_skip;
static char *mock_dhd_pktfwd;
static char *mock_wl_pktfwd;
static unsigned pktfwd_dhd_writes, pktfwd_wl_writes;
static int pktfwd_dhd_val = -1, pktfwd_wl_val = -1;
static char pktfwd_dhd_last[3], pktfwd_wl_last[3];
static unsigned char pktfwd_fd_kind[128]; /* 1 = dhd, 2 = wl */
static int mock_open(const char *path, int flags, ...)
{
	mode_t mode = 0;
	if (flags & O_CREAT) {
		va_list ap;
		va_start(ap, flags);
		mode = (mode_t)va_arg(ap, unsigned);
		va_end(ap);
	}
	int kind = 0;
	if (!strcmp(path, BH_PKTFWD_DHD)) kind = 1;
	else if (!strcmp(path, BH_PKTFWD_WL)) kind = 2;
	if (kind) {
		/* Hard PAN trap (effective even as uid=0 in Docker): NEVER open pktfwd
		 * with O_RDONLY or O_RDWR! Only O_WRONLY is PAN-safe. */
		if ((flags & O_ACCMODE) != O_WRONLY) {
			fprintf(stderr, "FATAL: attempted non-O_WRONLY open on %s (flags=0x%x)\n", path, flags);
			abort();
		}
		if ((fail_pktfwd_wr & 1) && kind == 1) { errno = EIO; return -1; }
		if ((fail_pktfwd_wr & 2) && kind == 2) { errno = EIO; return -1; }
		if ((fail_pktfwd_wr & 4) && kind == 1) {
			if (fail_pktfwd_dhd_skip > 0) fail_pktfwd_dhd_skip--;
			else { errno = EIO; return -1; }
		}
	}
	int fd = (flags & O_CREAT) ? open(path, flags, mode) : open(path, flags);
	if (fd >= 0 && fd < (int)sizeof(pktfwd_fd_kind))
		pktfwd_fd_kind[fd] = (unsigned char)kind;
	return fd;
}
static ssize_t mock_read(int fd, void *buf, size_t count)
{
	if (fd >= 0 && fd < (int)sizeof(pktfwd_fd_kind) && pktfwd_fd_kind[fd]) {
		fprintf(stderr, "FATAL: attempted read() on PAN-lethal pktfwd fd %d\n", fd);
		abort();
	}
	return read(fd, buf, count);
}
static ssize_t mock_write(int fd, const void *buf, size_t count)
{
	if (fd >= 0 && fd < (int)sizeof(pktfwd_fd_kind) && pktfwd_fd_kind[fd]) {
		/* Enforce exact 3-byte NUL-terminated payload {'0'|'1','\n','\0'} so
		 * Broadcom's unzeroed kernel stack input[64] is NUL-terminated. */
		const char *b = buf;
		assert(count == 3);
		assert((b[0] == '0' || b[0] == '1') && b[1] == '\n' && b[2] == '\0');
		if (pktfwd_fd_kind[fd] == 1) {
			pktfwd_dhd_writes++;
			pktfwd_dhd_val = b[0] - '0';
			memcpy(pktfwd_dhd_last, b, 3);
		} else {
			pktfwd_wl_writes++;
			pktfwd_wl_val = b[0] - '0';
			memcpy(pktfwd_wl_last, b, 3);
		}
		if (ftruncate(fd, 0) < 0) { /* ignore if non-regular */ }
	}
	return write(fd, buf, count);
}
static int mock_close(int fd)
{
	if (fd >= 0 && fd < (int)sizeof(pktfwd_fd_kind))
		pktfwd_fd_kind[fd] = 0;
	return close(fd);
}
static uint16_t mock_cksum(const void *data, size_t len)
{
	const uint8_t *p = data;
	uint32_t sum = 0;
	for (; len >= 2; len -= 2, p += 2)
		sum += ((unsigned)p[0] << 8) + p[1];
	while (sum >> 16) sum = (sum & 65535) + (sum >> 16);
	return htons((uint16_t)~sum);
}
static int offline_socket(int a,int b,int c)
{
	(void)a; (void)b; (void)c;
	if (mock_icmp_us <= 0) return -1;
	int sp[2];
	assert(!socketpair(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0, sp));
	if (mock_icmp_peer >= 0) close(mock_icmp_peer);
	mock_icmp_peer = sp[1];
	return sp[0];
}
static int mock_setsockopt(int fd, int level, int opt, const void *val, socklen_t len)
{
	if (mock_icmp_us > 0) { (void)fd; (void)level; (void)opt; (void)val; (void)len; return 0; }
	return setsockopt(fd, level, opt, val, len);
}
static ssize_t mock_sendto(int fd, const void *buf, size_t len, int flags,
			   const struct sockaddr *addr, socklen_t alen)
{
	if (mock_icmp_us <= 0) return sendto(fd, buf, len, flags, addr, alen);
	(void)fd; (void)flags; (void)alen;
	assert(mock_icmp_peer >= 0 && len <= 64);
	uint8_t pkt[96] = {0};
	const struct sockaddr_in *to = (const struct sockaddr_in *)addr;
	pkt[0] = 0x45;
	memcpy(pkt + 12, &to->sin_addr, 4);
	memcpy(pkt + 20, buf, len);
	pkt[20] = 0; /* ICMP echo reply */
	pkt[22] = pkt[23] = 0;
	uint16_t sum = mock_cksum(pkt + 20, len);
	memcpy(pkt + 22, &sum, 2);
	usleep((useconds_t)mock_icmp_us);
	assert(write(mock_icmp_peer, pkt, 20 + len) == (ssize_t)(20 + len));
	return (ssize_t)len;
}
#define open mock_open
#define read mock_read
#define write mock_write
#define close mock_close
#define socket offline_socket
#define setsockopt mock_setsockopt
#define sendto mock_sendto
#define main worker_main
#include "../asuswrt/release/src/router/rc/bt10_bhd.c"
#undef main
#undef sendto
#undef setsockopt
#undef socket
#undef close
#undef write
#undef read
#undef open
#undef if_nametoindex

static struct bh_port ports[] = {
	{.dev="wl0",.peer="192.168.8.1",.group="parent",.index=1,.links=2,.retry=18},
	{.dev="wl1",.peer="192.168.8.1",.group="parent",.index=2,.links=2,.retry=18},
	{.dev="wds0.1",.peer="192.168.8.4",.group="child",.index=3,.down=1,.links=3,.retry=-1,.air_busy=1}
};
static char *qos_enable="1",*qos_type="1";
static unsigned reject, nports, step, conflict, drops, sets, changes, bypass;

static void write_file_str(const char *path, const char *s, mode_t mode)
{
	FILE *fp = fopen(path, "w");
	assert(fp);
	fputs(s, fp);
	assert(!fclose(fp));
	if (mode) assert(!chmod(path, mode));
}

static void read_file_str(const char *path, char *buf, size_t cap)
{
	FILE *fp = fopen(path, "r");
	buf[0] = 0;
	if (!fp) return;
	size_t n = fread(buf, 1, cap - 1, fp);
	buf[n] = 0;
	fclose(fp);
}

static unsigned count_lines(const char *path)
{
	FILE *fp = fopen(path, "r");
	unsigned n = 0;
	int c;
	if (!fp) return 0;
	while ((c = fgetc(fp)) != EOF) if (c == '\n') n++;
	fclose(fp);
	return n;
}

static void setup_accel_mocks(const char *dhd_nv, const char *wl_nv)
{
	unlink("ebt.post"); unlink("ebt.skip"); unlink("ebt.policy");
	unlink("ebt.log"); unlink("ebt.inserts"); unlink("ebt.pad");
	unlink("ebt.fail_pol"); unlink("ebt.fail_add");
	unlink("ebt.fd8_leaked"); unlink("fc.log"); unlink(ACCEL_STATE);
	unlink(BH_PKTFWD_DHD); unlink(BH_PKTFWD_WL);
	write_file_str("ebt.post", "", 0600);
	write_file_str("ebt.inserts", "", 0600);
	write_file_str("fc.log", "", 0600);
	/* Create pktfwd nodes as chmod 0200 (write-only, unreadable) to enforce
	 * PAN read-prohibition alongside mock_open/mock_read abort traps. */
	write_file_str(BH_PKTFWD_DHD, "", 0200);
	write_file_str(BH_PKTFWD_WL, "", 0200);
	mock_dhd_pktfwd = (char *)dhd_nv;
	mock_wl_pktfwd = (char *)wl_nv;
	pktfwd_dhd_writes = pktfwd_wl_writes = 0;
	pktfwd_dhd_val = (dhd_nv && !strcmp(dhd_nv, "0")) ? 0 : 1;
	pktfwd_wl_val = (wl_nv && !strcmp(wl_nv, "0")) ? 0 : 1;
	memset(pktfwd_dhd_last, 0, sizeof(pktfwd_dhd_last));
	memset(pktfwd_wl_last, 0, sizeof(pktfwd_wl_last));
	write_file_str(BH_EBTABLES,
		"#!/bin/sh\n"
		"if [ -e /proc/self/fd/8 ]; then echo leaked > ebt.fd8_leaked; exit 99; fi\n"
		"echo \"$*\" >> ebt.log\n"
		"case \"$*\" in\n"
		"  \"-t nat -N BT10_BH_SKIP -P RETURN\")\n"
		"    [ ! -e ebt.skip ] || exit 1\n"
		"    : > ebt.skip; echo RETURN > ebt.policy; exit 0 ;;\n"
		"  \"-t nat -P BT10_BH_SKIP \"*)\n"
		"    [ ! -e ebt.fail_pol ] || exit 1\n"
		"    [ -e ebt.skip ] || exit 1\n"
		"    echo \"$5\" > ebt.policy; exit 0 ;;\n"
		"  \"-t nat -F BT10_BH_SKIP\")\n"
		"    [ -e ebt.skip ] || exit 1\n"
		"    : > ebt.skip; exit 0 ;;\n"
		"  \"-t nat -A BT10_BH_SKIP -o \"*\" -j SKIPLOG\")\n"
		"    [ ! -e ebt.fail_add ] || exit 1\n"
		"    [ -e ebt.skip ] || exit 1\n"
		"    echo \"-o $6 -j SKIPLOG\" >> ebt.skip; exit 0 ;;\n"
		"  \"-t nat -I POSTROUTING 1 -j BT10_BH_SKIP\")\n"
		"    echo INSERT >> ebt.inserts\n"
		"    printf '%s\\n' '-j BT10_BH_SKIP' > ebt.post.tmp\n"
		"    cat ebt.post >> ebt.post.tmp 2>/dev/null || true\n"
		"    mv ebt.post.tmp ebt.post; exit 0 ;;\n"
		"  \"-t nat -D POSTROUTING -j BT10_BH_SKIP\")\n"
		"    grep -qx -- '-j BT10_BH_SKIP' ebt.post || exit 1\n"
		"    awk '!d && $0==\"-j BT10_BH_SKIP\" {d=1; next} {print}' ebt.post > ebt.post.tmp\n"
		"    mv ebt.post.tmp ebt.post; exit 0 ;;\n"
		"  \"-t nat -X BT10_BH_SKIP\")\n"
		"    [ -e ebt.skip ] || exit 1\n"
		"    rm -f ebt.skip ebt.policy; exit 0 ;;\n"
		"  \"-t nat -L POSTROUTING\")\n"
		"    echo 'Bridge table: nat'\n"
		"    echo 'Bridge chain: POSTROUTING, entries: 1, policy: ACCEPT'\n"
		"    [ ! -f ebt.pad ] || cat ebt.pad\n"
		"    cat ebt.post 2>/dev/null || true\n"
		"    exit 0 ;;\n"
		"  \"-t nat -L BT10_BH_SKIP\")\n"
		"    [ -e ebt.skip ] || exit 1\n"
		"    pol=$(cat ebt.policy 2>/dev/null || echo ACCEPT)\n"
		"    echo 'Bridge table: nat'\n"
		"    echo \"Bridge chain: BT10_BH_SKIP, entries: 1, policy: $pol\"\n"
		"    cat ebt.skip; exit 0 ;;\n"
		"esac\n"
		"exit 1\n", 0755);
	write_file_str(BH_FC,
		"#!/bin/sh\n"
		"if [ -e /proc/self/fd/8 ]; then echo leaked > ebt.fd8_leaked; exit 99; fi\n"
		"echo \"$*\" >> fc.log\n"
		"exit 0\n", 0755);
}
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
	if (!strcmp(name,"dhd_pktfwd")) return mock_dhd_pktfwd;
	if (!strcmp(name,"wl_pktfwd")) return mock_wl_pktfwd;
	/* WAN Adaptive QoS and license settings must not become global vetoes. */
	if (!strcmp(name,"qos_enable")) return qos_enable;
	if (!strcmp(name,"qos_type")) return qos_type;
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
	if (reject) return -1;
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
static const char *update(struct link *l, int delay, struct bh_sample *s, int64_t now)
{
	const char *result=measure(l,delay,s,now);
	return result ?: apply(l,s);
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
static void rolling(void)
{
	struct link l={.port=ports[0]};
	struct observation r={.l=&l};
	struct bh_sample s={.rate=10000,.dt_ms=2000};
	assert(qos_mode()==1);
	qos_enable="0"; assert(!qos_mode());
	qos_enable=NULL; assert(qos_mode()==-1);
	qos_enable="1"; qos_type="2"; assert(qos_mode()==2);
	qos_type="x"; assert(qos_mode()==-1);
	qos_type="1";
	/* Default counters can be available before ownership. They never
	 * certify a shaper, and may not leak into an installation. */
	l.tx_bytes=l.q_bytes=90000;
	coverage(&l,&r.s,2000000);
	assert(!l.cov.count && l.cov.percent<0 && coexist(&r,"idle")==1);
	l.rate=10000;
	l.tx_bytes=1000; l.q_bytes=900;
	coverage(&l,&s,4000000);
	assert(l.cov.count==1 && l.cov.percent==90 && coexist(&r,"trial")==3);
	l.tx_bytes=l.q_bytes=9000;
	coverage(&l,&s,6000000);
	assert(l.cov.count==2 && l.cov.percent==99 && coexist(&r,"hold")==2);
	l.q_bytes=0; l.ctrl.byte_gap=1;
	coverage(&l,&s,8000000); r.s=s;
	assert(l.cov.count==3 && l.cov.percent==52 && coexist(&r,"coverage")==4);
	l.ctrl.byte_gap=0; l.tx_bytes=l.q_bytes=9000;
	coverage(&l,&s,38000000);
	assert(l.cov.count==1 && l.cov.percent==100 && coexist(&r,"trial")==3);
	r.s.rate=0; coverage(&l,&r.s,40000000);
	assert(!l.cov.count && l.cov.percent<0);
	assert(coexist(&r,"queue")==0 && coexist(&r,"interface")==-1);
	struct bh_port p=ports[0],other;
	p.age[1]=300; other=p; other.age[1]=301;
	assert(same(&p,&other) && !same(&other,&p));
	other=p; other.bssid[1][5]++;
	assert(!same(&p,&other));
	other=p; other.members[0]=1;
	assert(!same(&p,&other));
	struct link left={.port=ports[0],.tx_bytes=3000000};
	struct link right={.port=ports[1],.tx_bytes=9000000};
	struct observation rows[2]={{.l=&left,.share=-1,.s={.dt_ms=2000,.tx=12000}},
				    {.l=&right,.share=-1,.s={.dt_ms=2000,.tx=36000}}};
	for (int i=0;i<2;i++) balance(rows,2,i);
	assert(rows[0].share==25 && rows[1].share==75 && left.ctrl.sibling_tx==36000 &&
	       right.ctrl.sibling_tx==12000 && rows[0].priority<rows[1].priority);
	rows[0].s.air_busy=1;
	balance(rows,2,0);
	assert(rows[0].priority>rows[1].priority);
	rows[1].s.rx=500000;
	balance(rows,2,0);
	assert(left.ctrl.sibling_rx==500000 && !left.ctrl.incomplete);
	rows[0].share=-1; rows[1].result="conflict";
	balance(rows,2,0);
	assert(rows[0].share==-1 && left.ctrl.incomplete);
	puts("PASS QoS modes, byte-weighted 30s coverage per installation, reconnect and sibling priority");
}

static void telemetry(void)
{
	struct bh_port save=ports[0], sibling=ports[1];
	struct link l={.port=ports[0]};
	int n=0;
	for (int i=1;i<=5;i++) {
		int64_t now=(int64_t)i*2000000;
		int tail=rtt_tail(&save,i*1000,now,&n);
		assert(n==i && tail==(i==5?4800:-1));
		assert(rtt_tail(&sibling,i*1000,now,&n)==tail && n==i);
	}
	assert(rtt_tail(&save,-1,12000000,&n)==-1 && n==5);
	sibling.active_mask=1;
	assert(!same_group(&save,&sibling));
	assert(rtt_tail(&sibling,7000,14000000,&n)==-1 && n==1);
	assert(rtt_tail(&save,1000,22000000,&n)==-1 && n==1);
	sibling=save; sibling.aid[0]=55;
	assert(!same(&save,&sibling));
	sibling=save; sibling.station[0][5]=4;
	assert(!same(&save,&sibling));
	/* Mode B: observing stage (q.owned==0) stays hardware-accelerated without
	 * false coverage veto; active shaping (q.owned==1) enforces strict coverage. */
	for (int i=0;i<3;i++) {
		struct bh_sample sample={0};
		stats[0]=(struct bh_qstat){.owned=1,.counted=1,.rate=40000};
		l.rate=l.ctrl.target=40000; l.ctrl.confirmed=1; l.ctrl.loaded_us=22000;
		counter("wl0",'t',(uint64_t)i*2000001);
		counter("wl0",'r',0);
		if (i==2) stats[0].bytes=1600000;
		measure(&l,22000,&sample,(int64_t)(i+1)*2000000);
		assert(l.coverage==(i==2?79:i==1?0:-1));
		if (i) assert(l.ctrl.byte_gap==1);
	}
	/* Verify observing (q.owned==0) never sets byte_gap even with q_bytes=0. */
	memset(&l,0,sizeof(l)); l.port=save;
	memset(stats,0,sizeof(stats));
	stats[0].counted=1;
	for (int i=0;i<3;i++) {
		struct bh_sample sample={0};
		counter("wl0",'t',(uint64_t)i*2000001);
		counter("wl0",'r',0);
		update(&l,22000,&sample,(int64_t)(i+1)*2000000);
		assert(!l.ctrl.byte_gap && strcmp(l.ctrl.reason?:"","coverage"));
	}
	memset(&l,0,sizeof(l)); l.port=save;
	memset(stats,0,sizeof(stats)); reject=1;
	for (int i=0;i<=5;i++) {
		struct bh_sample sample={0};
		counter("wl0",'t',(uint64_t)i*10000000);
		update(&l,22000,&sample,(int64_t)(i+1)*2000000);
	}
	assert(!l.rate && !strcmp(l.ctrl.reason,"queue") && l.ctrl.wait_ms==60000);
	reject=0;
	/* Equal bytes cannot hide a direct HTB packet outside our class. */
	memset(&l,0,sizeof(l)); l.port=save;
	stats[0]=(struct bh_qstat){.owned=1,.counted=1,.rate=40000,.bytes=6000,.direct=3};
	l.rate=l.ctrl.target=40000; l.ctrl.confirmed=1; l.ctrl.loaded_us=22000;
	l.direct=3; l.last=2000000; l.sent=6000;
	counter("wl0",'t',10000000);
	stats[0].bytes+=10000000; stats[0].direct++;
	struct bh_sample direct={0};
	update(&l,3500,&direct,4000000);
	assert(!l.rate && !strcmp(l.ctrl.reason,"coverage") && l.coverage==100 &&
	       l.bypass==1 && l.cov.percent==100 && drops==1);
	drops=0;
	/* Exercise actual wire format, with a concurrent read-only node and RE uplink observer. */
	ports[1]=(struct bh_port){.group="02010203041f",.peer="192.168.8.4",.observe="mlo",.detail="scb_peer",.down=1};
	ports[2]=(struct bh_port){.dev="eth1",.observe="wired",.detail="fdb",.down=0};
	ports[0].active_mask=3;
	ports[0].air_us=1800000;
	nports=3;
	char *buf=NULL;
	size_t len=0;
	FILE *f=open_memstream(&buf,&len);
	assert(f && !tick(f) && !fclose(f));
	assert(strstr(buf,"ports=1\nup dev=wl0") && strstr(buf,"coverage_pct=-1 reason=warming active_mask=3"));
	assert(strstr(buf," air_us=1800000 qos=1 coexist=1 cov30=-1 cov_n=0 share_pct=-1 filled=0 direct=-1\n") && strcspn(strchr(buf, '\n')+1, "\n")<511);
	assert(strstr(buf,"node mac=02010203041f reason=mlo rtt_us=-1 rtt_p95_us=-1 rtt_n=0 qos=1 detail=scb_peer"));
	assert(strstr(buf,"uplink dev=eth1 reason=wired detail=fdb\n"));
	free(buf);
	ports[0]=save;
	ports[1]=(struct bh_port){.dev="wl1",.peer="192.168.8.1",.group="parent",.index=2,.links=2,.retry=18};
	ports[2]=(struct bh_port){.dev="wds0.1",.peer="192.168.8.4",.group="child",.index=3,.down=1,.links=3,.retry=-1,.air_busy=1};
	memset(links,0,sizeof(links));
	memset(series,0,sizeof(series));
	puts("PASS byte-accurate bypass, Mode B observing hw-accel, uplink observer, local failure rollback and P95 isolation");
}
int main(int argc,char **argv)
{
	if (argc>1) return worker_main(argc,argv);
	FILE *f=fopen(PID_PATH,"w");
	assert(f);
	fprintf(f,"%u\n",getpid());
	fclose(f);
	assert(running());
	rolling();
	telemetry();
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
	/* 1. Hold real lease on fd 8 and verify FD_CLOEXEC + child /proc/self/fd/8 isolation. */
	int lease_fd = open(BH_STATE ".lease", O_CREAT | O_RDWR, 0600);
	assert(lease_fd >= 0);
	if (lease_fd != 8) {
		assert(dup2(lease_fd, 8) == 8);
		close(lease_fd);
	}
	assert(lease());
	assert(fcntl(8, F_GETFD) & FD_CLOEXEC);

	/* 2. Observing zero-write & zero-read pktfwd verification (chmod 0200). */
	setup_accel_mocks(NULL, NULL);
	nports=3; step=1;
	bh_accel_cleanup(); /* startup cleanup while observing & no .accel file */
	for (int j=0;j<4;j++) window(1,0);
	{
		assert(pktfwd_dhd_writes == 0 && pktfwd_wl_writes == 0);
		assert(!ebt_has_jump() && count_lines("fc.log") == 0);
		assert(access(ACCEL_STATE, F_OK) != 0);
	}

	/* 3. First transition into shaping saves original values in .accel, writes exact
	 *    3-byte NUL-terminated "0\n\0" to pktfwd, installs BT10_BH_SKIP (-P RETURN),
	 *    flushes FlowCache per-dev, and does NOT leak fd 8. */
	for (int j=0;j<4;j++) window(0,0);
	assert(stats[0].owned && !stats[1].owned && stats[2].owned);
	assert(access("ebt.fd8_leaked", F_OK) != 0);
	assert(ebt_has_jump() && count_lines("ebt.skip") == 2 && count_lines("fc.log") == 2);
	assert(pktfwd_dhd_writes == 1 && pktfwd_wl_writes == 1);
	assert(pktfwd_dhd_val == 0 && pktfwd_wl_val == 0);
	assert(!memcmp(pktfwd_dhd_last, "0\n\0", 3) && !memcmp(pktfwd_wl_last, "0\n\0", 3));
	{
		char acc[64];
		read_file_str(ACCEL_STATE, acc, sizeof(acc));
		assert(!strcmp(acc, "dhd=1 wl=1\n"));
	}

	/* 4. Active port addition/removal must NOT re-write pktfwd=0 (no global D3LUT flush). */
	assert(stats[2].rate==7360000 && total[2]>UINT32_MAX);
	for (int j=0;j<20;j++) window(0,0);
	assert(sets==3 && changes>0 && !drops && stats[1].owned);
	assert(pktfwd_dhd_writes == 1 && pktfwd_wl_writes == 1);
	assert(count_lines("ebt.skip") == 3);

	/* 5. >8 KiB POSTROUTING output must drain cleanly without SIGPIPE or duplicate inserts. */
	{
		FILE *pad = fopen("ebt.pad", "w");
		assert(pad);
		for (int k = 0; k < 220; k++)
			fprintf(pad, "-s 02:00:00:00:%02x:%02x -j CONTINUE --padding-rule-for-large-nat-table\n",
				(k >> 8) & 0xff, k & 0xff);
		assert(!fclose(pad));
		unsigned before_ins = count_lines("ebt.inserts");
		assert(before_ins == 1);
		for (int k = 0; k < 4; k++) {
			assert(ebt_has_jump());
			bh_accel_heal();
		}
		assert(count_lines("ebt.inserts") == before_ins);
		assert(pktfwd_dhd_writes == 1 && pktfwd_wl_writes == 1);
		unlink("ebt.pad");
	}

	/* 6. BT10_BH_SKIP chain emptied/wrong-policy while POSTROUTING jump remains -> self-heals! */
	{
		unsigned before_fc = count_lines("fc.log");
		write_file_str("ebt.skip", "", 0600);
		write_file_str("ebt.policy", "ACCEPT\n", 0600);
		bh_accel_heal();
		char pol[32];
		read_file_str("ebt.policy", pol, sizeof(pol));
		assert(!strcmp(pol, "RETURN\n") && count_lines("ebt.skip") == 3);
		assert(count_lines("fc.log") == before_fc + 3);
		assert(pktfwd_dhd_writes == 1 && pktfwd_wl_writes == 1);
		assert(links[0].flush_grace == 1 && links[1].flush_grace == 1 && links[2].flush_grace == 1);
		links[0].flush_grace = links[1].flush_grace = links[2].flush_grace = 0;
	}

	/* Also heal qos.c/lan.c full nat flush (POSTROUTING jump deleted). */
	write_file_str("ebt.post", "", 0600);
	bh_accel_heal();
	assert(ebt_has_jump() && count_lines("ebt.skip") == 3);
	assert(pktfwd_dhd_writes == 1 && pktfwd_wl_writes == 1);
	links[0].flush_grace = links[1].flush_grace = links[2].flush_grace = 0;

	bypass=1; window(0,0); assert(!stats[0].owned && drops==1);
	conflict=2; window(0,0);
	assert(!stats[1].owned && stats[2].owned);
	window(0,1); assert(drops==3);
	/* All links returned to observing: BT10_BH_SKIP removed, .accel deleted & pktfwd restored to "1\n\0"! */
	assert(!ebt_has_jump() && access("ebt.skip", F_OK) != 0 && access(ACCEL_STATE, F_OK) != 0);
	assert(pktfwd_dhd_writes == 2 && pktfwd_wl_writes == 2);
	assert(pktfwd_dhd_val == 1 && pktfwd_wl_val == 1);
	assert(!memcmp(pktfwd_dhd_last, "1\n\0", 3) && !memcmp(pktfwd_wl_last, "1\n\0", 3));

	/* 7. Preset NVRAM pktfwd=0 preserved (0 writes on enter, 0 writes on exit, never flipped to 1). */
	memset(links,0,sizeof(links)); conflict=bypass=0;
	setup_accel_mocks("0", "0");
	for(int j=0;j<24;j++) window(0,0);
	assert(sets==6 && ebt_has_jump());
	{
		char acc[64];
		read_file_str(ACCEL_STATE, acc, sizeof(acc));
		assert(pktfwd_dhd_writes == 0 && pktfwd_wl_writes == 0 && !strcmp(acc, "dhd=0 wl=0\n"));
	}
	/* Topology withdrawal removes queues & preserves original pktfwd=0! */
	nports=0; assert(!tick(stdout)); assert(drops==6 && !ebt_has_jump());
	assert(pktfwd_dhd_writes == 0 && pktfwd_wl_writes == 0 && access(ACCEL_STATE, F_OK) != 0);

	/* 8. Crash recovery from residual .accel (dhd=1 wl=0) restores dhd=1 ("1\n\0") and skips wl=0 (0 writes). */
	setup_accel_mocks(NULL, "0");
	write_file_str(ACCEL_STATE, "dhd=1 wl=0\n", 0600);
	bh_accel_cleanup();
	assert(pktfwd_dhd_writes == 1 && pktfwd_dhd_val == 1 && !memcmp(pktfwd_dhd_last, "1\n\0", 3));
	assert(pktfwd_wl_writes == 0);
	assert(access(ACCEL_STATE, F_OK) != 0 && access("ebt.fd8_leaked", F_OK) != 0);

	/* 9. [R2-P1-4] Adversarial ebtables -P and -A failure: MUST abort immediately,
	 *    leave 0 residual jump in POSTROUTING, remove BT10_BH_SKIP & .accel, keep
	 *    pktfwd untouched (0 writes), and roll back HTB queue with reason="accel". */
	for (int fail_kind = 0; fail_kind < 2; fail_kind++) {
		const char *flag = fail_kind == 0 ? "ebt.fail_pol" : "ebt.fail_add";
		memset(links, 0, sizeof(links));
		memset(stats, 0, sizeof(stats));
		setup_accel_mocks(NULL, NULL);
		write_file_str(flag, "1\n", 0600);
		nports = 1;
		for (int j = 0; j < 8 && !links[0].ctrl.wait_ms; j++) window(0, 0);
		assert(!stats[0].owned && !links[0].rate && !accel_bypass_active);
		assert(links[0].ctrl.reason && !strcmp(links[0].ctrl.reason, "accel") && links[0].ctrl.wait_ms == 60000);
		assert(!ebt_has_jump() && access("ebt.skip", F_OK) != 0 && access(ACCEL_STATE, F_OK) != 0);
		assert(pktfwd_dhd_writes == 0 && pktfwd_wl_writes == 0 && count_lines("fc.log") == 0);
		unlink(flag);
	}
	/* Also test active-state bh_accel_heal() failure -> full cleanup & pktfwd restored to 1! */
	{
		memset(links, 0, sizeof(links));
		memset(stats, 0, sizeof(stats));
		setup_accel_mocks(NULL, NULL);
		nports = 1;
		for (int j = 0; j < 8 && !stats[0].owned; j++) window(0, 0);
		assert(stats[0].owned && accel_bypass_active && pktfwd_dhd_val == 0 && pktfwd_wl_val == 0);
		write_file_str("ebt.post", "", 0600);
		write_file_str("ebt.fail_add", "1\n", 0600);
		assert(bh_accel_heal() == -1);
		assert(!accel_bypass_active && !ebt_has_jump() && access(ACCEL_STATE, F_OK) != 0);
		assert(pktfwd_dhd_val == 1 && pktfwd_wl_val == 1);
		assert(!memcmp(pktfwd_dhd_last, "1\n\0", 3) && !memcmp(pktfwd_wl_last, "1\n\0", 3));
		assert(!withdraw_all_shaped("accel") && !stats[0].owned && !links[0].rate);
		unlink("ebt.fail_add");
	}

	/* 10. [R2-P1-4] Adversarial .accel save failure: MUST NOT touch ebtables or pktfwd
	 *     (0 writes) and MUST roll back HTB queue with reason="accel". */
	{
		memset(links, 0, sizeof(links));
		memset(stats, 0, sizeof(stats));
		setup_accel_mocks(NULL, NULL);
		assert(!mkdir(ACCEL_STATE ".new", 0700));
		nports = 1;
		for (int j = 0; j < 8 && !links[0].ctrl.wait_ms; j++) window(0, 0);
		assert(!stats[0].owned && !links[0].rate && !accel_bypass_active);
		assert(links[0].ctrl.reason && !strcmp(links[0].ctrl.reason, "accel") && links[0].ctrl.wait_ms == 60000);
		assert(pktfwd_dhd_writes == 0 && pktfwd_wl_writes == 0);
		assert(count_lines("ebt.log") == 0 && count_lines("fc.log") == 0 && access(ACCEL_STATE, F_OK) != 0);
		assert(!rmdir(ACCEL_STATE ".new"));
	}

	/* 11. [R2-P2-6] ebt_list_chain() safety when fd 0/1/2 are pre-closed (pfd[0]/pfd[1] <= 2). */
	{
		static const int masks[4] = { 0x7 /*0,1,2*/, 0x6 /*1,2*/, 0x5 /*0,2*/, 0x2 /*1*/ };
		setup_accel_mocks(NULL, NULL);
		write_file_str("ebt.post", "-j BT10_BH_SKIP\n", 0600);
		for (int m = 0; m < 4; m++) {
			pid_t pid = fork();
			assert(pid >= 0);
			if (!pid) {
				if (masks[m] & 1) close(STDIN_FILENO);
				if (masks[m] & 2) close(STDOUT_FILENO);
				if (masks[m] & 4) close(STDERR_FILENO);
				_exit(ebt_has_jump() == 1 ? 0 : 1);
			}
			int st = 0;
			assert(waitpid(pid, &st, 0) == pid && WIFEXITED(st) && WEXITSTATUS(st) == 0);
		}
	}

	/* 12. [R3-B-P2-1] Dual-link same-tick accel failure preserves sibling state:
	 *     Case A: higher-priority wl1 fails accel -> withdraw_all_shaped("accel") ->
	 *     lower-priority already-shaped wl0 skips stale apply(), keeping reason="accel",
	 *     wait_ms=60000, coexist=0, state=cooldown (never overwritten to invalid/30000/1).
	 *     Case B: higher-priority wl0 already applied ("regulating"), then lower-priority
	 *     wl1 fails accel -> publish loop fixes wl0 state to "cooldown" with reason="accel". */
	for (int order = 0; order < 2; order++) {
		memset(links, 0, sizeof(links));
		memset(stats, 0, sizeof(stats));
		memset(series, 0, sizeof(series));
		accel_bypass_active = 0;
		accel_orig_dhd = accel_orig_wl = -1;
		setup_accel_mocks(NULL, NULL);
		nports = 2;
		/* Pre-establish wl0 as confirmed shaped link, wl1 as about-to-activate sibling */
		for (int j = 0; j < 2; j++)
			links[j].port = ports[j];
		stats[0] = (struct bh_qstat){ .owned = 1, .counted = 1, .rate = 40000, .bytes = 1000000 };
		links[0].rate = links[0].ctrl.target = 40000;
		links[0].ctrl.confirmed = 1;
		links[0].ctrl.hold = 8000;
		links[0].ctrl.loaded_us = 25000;
		links[0].ctrl.reference = 43000;
		links[0].ctrl.reason = "hold";
		links[0].tx = 1000000;
		links[0].sent = 1000000;
		/* Set active bypass for wl0 before stamping .last so dt_ms stays ~2000ms */
		assert(!bh_accel_sync("wl0"));
		assert(accel_bypass_active && ebt_has_jump());
		links[0].last = links[1].last = now_us() - 2000000;
		/* Arm wl1 ready to activate on this tick (5 warm samples, high loaded delay) */
		links[1].ctrl.count = 5;
		links[1].ctrl.elapsed = 10000;
		links[1].ctrl.evidence = 4;
		links[1].ctrl.smooth_tx = 100000;
		for (int k = 0; k < 5; k++) {
			links[1].ctrl.tx[k] = 100000;
			links[1].ctrl.delay[k] = 20000;
		}
		links[1].tx = 1000000;
		/* Order 0: wl1 gets higher share/priority (air_busy=1 on wl1) -> wl1 applies FIRST.
		 * Order 1: wl0 gets higher share/priority (air_busy=1 on wl0) -> wl0 applies FIRST. */
		ports[0].air_busy = (order == 1) ? 1 : 0;
		ports[1].air_busy = (order == 0) ? 1 : 0;
		counter("wl0", 't', 1000000 + 10000000ULL);
		counter("wl0", 'r', 0);
		stats[0].bytes = 1000000 + 10000000ULL;
		counter("wl1", 't', 1000000 + 25000000ULL);
		counter("wl1", 'r', 0);
		/* Inject ebtables failure during wl1 activation -> bh_accel_sync("wl1") fails */
		write_file_str("ebt.fail_add", "1\n", 0600);
		mock_icmp_us = 18000;
		char *outbuf = NULL;
		size_t outlen = 0;
		FILE *of = open_memstream(&outbuf, &outlen);
		assert(of && !tick(of) && !fclose(of));
		if (mock_icmp_peer >= 0) { close(mock_icmp_peer); mock_icmp_peer = -1; }
		mock_icmp_us = 0;
		unlink("ebt.fail_add");
		ports[0].air_busy = ports[1].air_busy = 0;
		assert(!stats[0].owned && !stats[1].owned && !links[0].rate && !links[1].rate);
		assert(links[0].ctrl.reason && !strcmp(links[0].ctrl.reason, "accel"));
		assert(links[0].ctrl.wait_ms == 60000);
		assert(links[1].ctrl.reason && !strcmp(links[1].ctrl.reason, "accel"));
		assert(links[1].ctrl.wait_ms == 60000);
		char *l0 = strstr(outbuf, "up dev=wl0 ");
		char *l1 = strstr(outbuf, "up dev=wl1 ");
		assert(l0 && l1);
		char *nl0 = strchr(l0, '\n');
		assert(nl0);
		*nl0 = 0;
		assert(strstr(l0, "state=cooldown ") && strstr(l0, "rate_kbit=0 ") &&
		       strstr(l0, "reason=accel ") && strstr(l0, "coexist=0 ") &&
		       !strstr(l0, "reason=invalid") && !strstr(l0, "state=regulating"));
		free(outbuf);
	}

	/* 13. [R3-B-P2-2] pktfwd_write() restore failure retains clean .accel baseline &
	 *     retries on next tick (and bh_accel_sync reuses retained .accel without overwriting). */
	{
		memset(links, 0, sizeof(links));
		memset(stats, 0, sizeof(stats));
		accel_bypass_active = 0;
		accel_orig_dhd = accel_orig_wl = -1;
		setup_accel_mocks(NULL, NULL);
		nports = 1;
		links[0].port = ports[0];
		links[0].rate = 40000;
		stats[0] = (struct bh_qstat){ .owned = 1, .counted = 1, .rate = 40000 };
		assert(!bh_accel_sync("wl0"));
		assert(accel_bypass_active && pktfwd_dhd_val == 0 && pktfwd_wl_val == 0);
		/* Inject transient pktfwd_dhd write failure during cleanup (root-safe EIO mock) */
		fail_pktfwd_wr = 1;
		bh_accel_cleanup();
		{
			char acc[64];
			read_file_str(ACCEL_STATE, acc, sizeof(acc));
			assert(!accel_bypass_active);
			assert(!strcmp(acc, "dhd=1 wl=1\n"));
			assert(accel_orig_dhd == 1 && accel_orig_wl == 1);
			assert(pktfwd_dhd_val == 0 && pktfwd_wl_val == 1);
		}
		/* Re-entering bh_accel_sync() while .accel still holds clean baseline (even if
		 * memory baseline was cleared) MUST preserve "dhd=1 wl=1\n", NOT overwrite! */
		accel_orig_dhd = accel_orig_wl = -1;
		/* While dhd write still fails EIO, bh_accel_sync fails cleanly keeping .accel intact */
		assert(bh_accel_sync("wl0") == -1);
		assert(access(ACCEL_STATE, F_OK) == 0);
		/* If ebtables fails during saved-baseline re-entry, .accel must STILL remain intact */
		fail_pktfwd_wr = 0;
		write_file_str("ebt.fail_add", "1\n", 0600);
		assert(bh_accel_sync("wl0") == -1);
		unlink("ebt.fail_add");
		assert(access(ACCEL_STATE, F_OK) == 0);
		/* Successful re-entry loads saved dhd=1 wl=1 and disables both with 3B "0\n\0" */
		assert(!bh_accel_sync("wl0"));
		{
			char acc[64];
			read_file_str(ACCEL_STATE, acc, sizeof(acc));
			assert(!strcmp(acc, "dhd=1 wl=1\n"));
			assert(accel_orig_dhd == 1 && accel_orig_wl == 1 && accel_bypass_active);
			assert(pktfwd_dhd_val == 0 && pktfwd_wl_val == 0);
			assert(!memcmp(pktfwd_dhd_last, "0\n\0", 3) && !memcmp(pktfwd_wl_last, "0\n\0", 3));
		}
		/* Cleanup fails again while pktfwd_dhd write fails -> .accel stays */
		fail_pktfwd_wr = 1;
		links[0].rate = 0;
		stats[0].owned = stats[0].rate = 0;
		bh_accel_cleanup();
		assert(!accel_bypass_active && access(ACCEL_STATE, F_OK) == 0 && pktfwd_dhd_val == 0);
		/* Clear transient fault -> next tick's bh_accel_heal() retries and restores original 1! */
		fail_pktfwd_wr = 0;
		nports = 0;
		char *outbuf = NULL;
		size_t outlen = 0;
		FILE *of = open_memstream(&outbuf, &outlen);
		assert(of && !tick(of) && !fclose(of));
		free(outbuf);
		assert(pktfwd_dhd_val == 1 && pktfwd_wl_val == 1);
		assert(!memcmp(pktfwd_dhd_last, "1\n\0", 3) && !memcmp(pktfwd_wl_last, "1\n\0", 3));
		assert(access(ACCEL_STATE, F_OK) != 0);
		assert(accel_orig_dhd == -1 && accel_orig_wl == -1);

		/* Also verify bh_accel_sync() rollback write failure preserves .accel & recovers next tick */
		setup_accel_mocks(NULL, NULL);
		nports = 1;
		links[0].port = ports[0];
		links[0].rate = 40000;
		stats[0] = (struct bh_qstat){ .owned = 1, .counted = 1, .rate = 40000 };
		fail_pktfwd_dhd_skip = 1; /* allow dhd 1->0, fail rollback dhd 0->1 */
		fail_pktfwd_wr = 2 | 4;   /* fail wl 1->0 AND fail dhd rollback */
		assert(bh_accel_sync("wl0") == -1);
		assert(!accel_bypass_active && pktfwd_dhd_val == 0 && pktfwd_wl_val == 1);
		assert(access(ACCEL_STATE, F_OK) == 0 && accel_orig_dhd == 1 && accel_orig_wl == 1);
		fail_pktfwd_wr = 0;
		links[0].rate = 0;
		stats[0].owned = stats[0].rate = 0;
		nports = 0;
		outbuf = NULL; outlen = 0;
		of = open_memstream(&outbuf, &outlen);
		assert(of && !tick(of) && !fclose(of));
		free(outbuf);
		assert(pktfwd_dhd_val == 1 && pktfwd_wl_val == 1);
		assert(!memcmp(pktfwd_dhd_last, "1\n\0", 3) && !memcmp(pktfwd_wl_last, "1\n\0", 3));
		assert(access(ACCEL_STATE, F_OK) != 0 && accel_orig_dhd == -1 && accel_orig_wl == -1);

		/* Missing pktfwd node (access W_OK != 0) records orig=-1 and skips gracefully */
		setup_accel_mocks(NULL, NULL);
		unlink(BH_PKTFWD_DHD);
		nports = 1;
		links[0].port = ports[0];
		links[0].rate = 40000;
		stats[0] = (struct bh_qstat){ .owned = 1, .counted = 1, .rate = 40000 };
		assert(!bh_accel_sync("wl0"));
		{
			char acc[64];
			read_file_str(ACCEL_STATE, acc, sizeof(acc));
			assert(!strcmp(acc, "dhd=-1 wl=1\n"));
			assert(pktfwd_dhd_writes == 0 && pktfwd_wl_writes == 1 && pktfwd_wl_val == 0);
		}
		links[0].rate = 0;
		stats[0].owned = stats[0].rate = 0;
		bh_accel_cleanup();
		assert(pktfwd_dhd_writes == 0 && pktfwd_wl_writes == 2 && pktfwd_wl_val == 1);
		assert(access(ACCEL_STATE, F_OK) != 0);
	}

	close(8);
	unlink(BH_STATE ".lease");
	unlink(PID_PATH);
	assert(!running());
	puts("PASS CAP/RE MLO independent egress, Mode B fd8 isolation, pktfwd preserve/restore, >8KiB ebtables, chain heal, atomic rollback, pfd<=2 and cleanup");
	return 0;
}
