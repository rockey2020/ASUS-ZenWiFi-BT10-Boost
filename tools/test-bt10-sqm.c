/* Build with cc -O2 -Wall -Wextra -Werror test-bt10-sqm.c -o /tmp/test-sqm.
 * Run as root or with unshare -Ur in a Linux VM with veth, ifb, HTB,
 * fq_codel, CAKE, sch_ingress, cls_matchall, act_mirred, and /usr/sbin/{ip,tc}.
 * Creates a private network namespace and private state directory first. */
#ifdef NDEBUG
#error This test requires assertions and private namespaces.
#endif
#define _GNU_SOURCE
#include <assert.h>
#include <sched.h>
#include <sys/mount.h>
#include <netpacket/packet.h>
static int test_cmd(const char *const argv[]);
#define SQM_EXEC test_cmd
#define SQM_RUN_DIR "/tmp"
#include "../asuswrt/release/src/router/rc/bt10_sqm.h"

static unsigned fail_at, kill_after, calls;

static int test_cmd(const char *const argv[])
{
	if (++calls==fail_at) return -1;
	int ret=sqm_exec(argv);
	if (!ret && calls==kill_after) raise(SIGKILL);
	return ret;
}

static void create_wan(void)
{
	assert(!SQM_IP("link","add","name","wan0","type","veth","peer","name","peer0"));
	assert(!SQM_IP("link","set","dev","wan0","up"));
	assert(!SQM_IP("link","set","dev","peer0","up"));
}

static void clean(void)
{
	struct sqm_view v;
	assert(!sqm_view(if_nametoindex("wan0"),&v,1));
	assert(!v.root && !v.leaf && !v.ingress && !v.external);
	assert(!if_nametoindex(SQM_IFB) && access(SQM_STATE,F_OK));
}

/* Kill the worker after a successful kernel mutation, before the caller
 * can persist the result. Recovery runs with no inherited in-memory state. */
static void interrupted(unsigned mode, unsigned step, int stopping)
{
	pid_t pid=fork();
	assert(pid>=0);
	if (!pid) {
		kill_after=step;
		calls=fail_at=0;
		if (stopping) bt10_sqm_stop();
		else bt10_sqm_apply("wan0",10000,20000,mode);
		_exit(1);
	}
	int status;
	assert(waitpid(pid,&status,0)==pid && WIFSIGNALED(status) && WTERMSIG(status)==SIGKILL);
	assert(!access(SQM_STATE,F_OK));
}

static void recover(unsigned mode, unsigned install)
{
	for (unsigned step=1; step<=install; step++) {
		interrupted(mode,step,0);
		assert(!bt10_sqm_stop());
		clean();
	}
	for (unsigned step=1; step<=5; step++) {
		assert(!bt10_sqm_apply("wan0",10000,20000,mode));
		interrupted(mode,step,1);
		assert(!bt10_sqm_stop());
		clean();
	}
	printf("PASS SIGKILL recovery after %u install and 5 removal steps, mode %u\n",install,mode);

	/* Replace the empty ingress after a crash, first before attachment
	 * and then after the last marked redirect was detached. */
	for (int stopping=0; stopping<2; stopping++) {
		if (stopping) assert(!bt10_sqm_apply("wan0",10000,20000,mode));
		interrupted(mode,stopping ? 2 : install-2,stopping);
		struct sqm_view v;
		assert(!sqm_view(if_nametoindex("wan0"),&v,1) && v.owned_ingress && !v.filters);
		assert(!SQM_TC("qdisc","del","dev","wan0","handle","ffff:","ingress"));
		assert(!SQM_TC("qdisc","add","dev","wan0","handle","ffff:","ingress"));
		assert(!bt10_sqm_stop());
		assert(!SQM_TC("qdisc","del","dev","wan0","handle","ffff:","ingress"));
		clean();
	}

	/* A stale ifindex must not authorize link deletion. */
	struct sqm_state state;
	assert(!SQM_IP("link","add","name","guest1","type","veth","peer","name","guest2"));
	unsigned guest=if_nametoindex("guest1");
	assert(guest && !bt10_sqm_apply("wan0",10000,0,mode));
	assert(!sqm_read(&state) && !state.down && !state.ifb);
	state.ifb=guest;
	assert(!sqm_save(&state));
	assert(bt10_sqm_stop() && guest==if_nametoindex("guest1"));
	state.ifb=0;
	assert(!sqm_save(&state) && !bt10_sqm_stop());
	assert(!SQM_IP("link","del","dev","guest1"));
	assert(!bt10_sqm_apply("wan0",10000,20000,mode) && !bt10_sqm_stop());
	clean();
	printf("PASS retained replacement ingress and rejected stale IFB index, mode %u\n",mode);
}

static void sample(int download, int v6)
{
	/* Submit distinct L2 payloads directly to each end of the pair. No
	 * external host is required. A redirect must pass through the IFB. */
	unsigned long long before, after, packets, end;
	assert(!bt10_sqm_stats("wan0",download,&before,&packets));
	struct sockaddr_ll dest={
		.sll_family=AF_PACKET, .sll_protocol=htons(v6 ? 0x86dd : 0x0800),
		.sll_ifindex=if_nametoindex(download ? "peer0" : "wan0"), .sll_halen=6,
		.sll_addr={255,255,255,255,255,255}
	};
	int fd=socket(AF_PACKET,SOCK_DGRAM,0);
	assert(fd>=0);
	unsigned char payload[512]={v6 ? 0x60 : 0x45};
	for (int i=0;i<4;i++)
		assert(sendto(fd,payload,sizeof(payload),0,(struct sockaddr *)&dest,sizeof(dest))==sizeof(payload));
	close(fd);
	for (int i=0;i<50;i++) {
		usleep(10000);
		assert(!bt10_sqm_stats("wan0",download,&after,&end));
		if (after>=before+4*sizeof(payload) && end>=packets+4) return;
	}
	assert(!"Missing shaped packets");
}

/* Modify installed objects in place, retaining the original handles and
 * ownership markers. The live monitor must not report the old rate or
 * delete a replacement redirect to a different interface. */
static void modified(void)
{
	struct sqm_view v;
	assert(!bt10_sqm_apply("wan0",10000,12000,SQM_HTB));
	assert(!sqm_class("wan0",64,1));
	assert(bt10_sqm_stats("wan0",0,NULL,NULL));
	assert(!bt10_sqm_stop());
	assert(!bt10_sqm_apply("wan0",10000,12000,SQM_CAKE));
	assert(!SQM_TC("qdisc","change","dev",SQM_IFB,"root","handle","b710:",
	               "cake","bandwidth","64kbit"));
	assert(bt10_sqm_stats("wan0",1,NULL,NULL));
	assert(!bt10_sqm_stop());
	clean();
	puts("PASS in-place HTB class and CAKE bandwidth changes detected");

	assert(!bt10_sqm_apply("wan0",10000,12000,SQM_HTB));
	assert(!SQM_TC("filter","add","dev","wan0","parent","b710:","protocol","ip",
	               "pref","9","handle","9","matchall","action","mirred",
	               "egress","redirect","dev","peer0"));
	assert(bt10_sqm_stats("wan0",0,NULL,NULL));
	assert(bt10_sqm_stop() && !access(SQM_STATE,F_OK));
	assert(!SQM_TC("filter","del","dev","wan0","parent","b710:","protocol","ip",
	               "pref","9","matchall"));
	assert(!bt10_sqm_stop());
	assert(!bt10_sqm_apply("wan0",10000,12000,SQM_CAKE));
	assert(!SQM_TC("qdisc","add","dev",SQM_IFB,"handle","ffff:","ingress"));
	assert(bt10_sqm_stats("wan0",1,NULL,NULL));
	assert(bt10_sqm_stop() && !access(SQM_STATE,F_OK));
	assert(!SQM_TC("qdisc","del","dev",SQM_IFB,"handle","ffff:","ingress"));
	assert(!bt10_sqm_stop());
	clean();
	puts("PASS live WAN classifier and IFB ingress changes detected and retained");

	assert(!bt10_sqm_apply("wan0",10000,12000,SQM_HTB));
	assert(!sqm_filter("wan0",1,0));
	assert(!SQM_TC("filter","add","dev","wan0","parent","ffff:","protocol","ipv6",
	               "pref","46865","handle","46865","matchall","action","mirred",
	               "egress","redirect","dev","peer0","cookie","4254313053514d31"));
	assert(bt10_sqm_stats("wan0",1,NULL,NULL));
	assert(!bt10_sqm_stop());
	assert(!sqm_view(if_nametoindex("wan0"),&v,1));
	assert(v.filters==2 && v.target[1]==if_nametoindex("peer0"));
	assert(!sqm_filter("wan0",1,0));
	assert(!SQM_TC("qdisc","del","dev","wan0","handle","ffff:","ingress"));
	clean();
	puts("PASS replacement IPv6 redirect with copied cookie retained on another target");
}

int main(void)
{
	assert(!unshare(CLONE_NEWNET|CLONE_NEWNS));
	assert(!mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL));
	assert(!mount("tmpfs","/tmp","tmpfs",0,"mode=0700,size=1m"));
	create_wan();
	assert(!bt10_sqm_stop());
	assert(bt10_sqm_apply("wan0;id",9300,0,SQM_HTB));
	assert(bt10_sqm_apply("missing",9300,0,SQM_HTB));
	assert(bt10_sqm_apply("wan0",~0U,0,SQM_HTB));
	assert(bt10_sqm_apply("wan0",63,0,SQM_HTB));
	assert(bt10_sqm_apply("wan0",0,1,SQM_CAKE));
	assert(bt10_sqm_apply("wan0",10000,0,3));
	assert(bt10_sqm_stats("wan0",0,NULL,NULL));
	clean();
	puts("PASS empty stop, absent device and invalid arguments");

	calls=0;
	assert(!bt10_sqm_apply("wan0",9300,18000,SQM_HTB));
	unsigned install=calls;
	assert(install>8);
	for (int down=0;down<2;down++)
		for (int v6=0;v6<2;v6++) sample(down,v6);
	assert(!bt10_sqm_apply("wan0",9300,18000,SQM_HTB) && calls==install);
	assert(!bt10_sqm_apply("wan0",8700,16700,SQM_HTB) && calls==install+2);
	unsigned long long packets;
	assert(!bt10_sqm_stats("wan0",1,NULL,&packets) && packets>=8);
	assert(!bt10_sqm_apply("wan0",0,12000,SQM_HTB));
	assert(bt10_sqm_stats("wan0",0,NULL,NULL));
	assert(!bt10_sqm_apply("wan0",8000,0,SQM_HTB));
	assert(bt10_sqm_stats("wan0",1,NULL,NULL));
	assert(!bt10_sqm_stop() && !bt10_sqm_stop());
	clean();
	puts("PASS dual-stack frames, both directions, idempotence, in-place rates and removal");

	assert(!SQM_TC("qdisc","add","dev","wan0","root","handle","7:","fq_codel"));
	assert(bt10_sqm_apply("wan0",10000,20000,SQM_HTB)==SQM_CONFLICT);
	assert(!bt10_sqm_stop());
	assert(!SQM_TC("qdisc","del","dev","wan0","root","handle","7:"));
	assert(!SQM_TC("qdisc","add","dev","wan0","handle","ffff:","ingress"));
	assert(bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
	assert(!SQM_TC("qdisc","del","dev","wan0","handle","ffff:","ingress"));
	assert(!SQM_IP("link","add","name",SQM_IFB,"type","ifb"));
	assert(bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
	assert(!SQM_IP("link","del","dev",SQM_IFB));
	clean();
	puts("PASS existing root, ingress, and IFB left intact");
	assert(!bt10_sqm_apply("wan0",10000,0,SQM_HTB));
	assert(!SQM_TC("qdisc","del","dev","wan0","root","handle","b710:"));
	assert(!SQM_TC("qdisc","add","dev","wan0","root","handle","b710:","htb","default","1"));
	assert(!sqm_leaf("wan0",5500));
	assert(!bt10_sqm_apply(NULL,0,0,SQM_HTB));
	struct sqm_view replacement;
	assert(!sqm_view(if_nametoindex("wan0"),&replacement,1));
	assert(replacement.root && replacement.leaf && replacement.external && !replacement.owned_root);
	assert(!SQM_TC("qdisc","del","dev","wan0","root","handle","b710:"));
	assert(!bt10_sqm_apply("wan0",0,10000,SQM_HTB));
	assert(!SQM_IP("link","set","dev",SQM_IFB,"down"));
	assert(!SQM_IP("link","set","dev",SQM_IFB,"name","movedifb"));
	assert(!SQM_IP("link","add","name",SQM_IFB,"type","ifb"));
	assert(!bt10_sqm_stop());
	assert(!if_nametoindex("movedifb") && if_nametoindex(SQM_IFB));
	assert(!SQM_IP("link","del","dev",SQM_IFB));
	puts("PASS same-handle replacement retained, renamed IFB removed and reused name retained");

	/* A different leaf using the same ID belongs to another administrator.
	 * Do not delete its parent until they have detached the leaf. */
	assert(!bt10_sqm_apply("wan0",10000,0,SQM_HTB));
	assert(!SQM_TC("qdisc","del","dev","wan0","parent","b710:1","handle","b711:"));
	assert(!SQM_TC("qdisc","add","dev","wan0","parent","b710:1","handle","b711:",
	               "fq_codel","limit","768"));
	assert(bt10_sqm_stop() && !access(SQM_STATE,F_OK));
	assert(!SQM_TC("qdisc","del","dev","wan0","parent","b710:1","handle","b711:"));
	assert(!bt10_sqm_stop());
	clean();
	puts("PASS external FQ-CoDel with matching handle retained until detached");


	assert(!bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
	assert(!SQM_TC("qdisc","del","dev","wan0","root","handle","b710:"));
	assert(!SQM_TC("qdisc","add","dev","wan0","root","handle","8:","fq_codel"));
	assert(!sqm_filter("wan0",0,0));
	assert(!SQM_TC("filter","add","dev","wan0","parent","ffff:","protocol","ip",
	               "pref","46864","handle","46864","matchall","action","mirred",
	               "egress","redirect","dev","peer0"));
	assert(!bt10_sqm_stop());
	assert(!SQM_TC("qdisc","del","dev","wan0","root","handle","8:"));
	assert(!sqm_filter("wan0",0,0));
	assert(!SQM_TC("qdisc","del","dev","wan0","handle","ffff:","ingress"));
	clean();
	puts("PASS external replacement and identical filter handle without ownership cookie");

	assert(!bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
	unsigned ifb=if_nametoindex(SQM_IFB);
	assert(!sqm_filter("wan0",0,0));
	assert(!SQM_TC("filter","add","dev","wan0","parent","ffff:","protocol","ip",
	               "pref","46864","handle","46864","matchall","action","mirred",
	               "egress","redirect","dev",SQM_IFB));
	assert(bt10_sqm_stop() && !access(SQM_STATE,F_OK));
	assert(ifb && sqm_ifb_up(ifb));
	assert(!sqm_view(ifb,&replacement,1) && !replacement.root);
	assert(!sqm_view(if_nametoindex("wan0"),&replacement,1));
	assert(!replacement.root && replacement.other_filter && !replacement.filters);
	assert(bt10_sqm_stop() && sqm_ifb_up(ifb));
	assert(!sqm_filter("wan0",0,0));
	assert(!bt10_sqm_stop() && !if_nametoindex(SQM_IFB));
	assert(!SQM_TC("qdisc","del","dev","wan0","handle","ffff:","ingress"));
	clean();
	puts("PASS shared IFB retained without shaping until external mirred is removed");

	/* The same action cookie in chain 9 cannot authorize deletion of a
	 * replacement in chain 0, even with identical priority and handle. */
	assert(!bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
	assert(!SQM_TC("filter","add","dev","wan0","parent","ffff:","protocol","ip","chain","9",
	               "pref","46864","handle","46864","matchall","action","mirred",
	               "egress","redirect","dev",SQM_IFB,"cookie","4254313053514d31"));
	assert(!sqm_filter("wan0",0,0));
	assert(!SQM_TC("filter","add","dev","wan0","parent","ffff:","protocol","ip",
	               "pref","46864","handle","46864","matchall","action","mirred",
	               "egress","redirect","dev","peer0"));
	assert(bt10_sqm_stop() && if_nametoindex(SQM_IFB));
	assert(!sqm_filter("wan0",0,0));
	assert(!SQM_TC("filter","del","dev","wan0","parent","ffff:","protocol","ip","chain","9",
	               "pref","46864","matchall"));
	assert(!bt10_sqm_stop());
	assert(!SQM_TC("qdisc","del","dev","wan0","handle","ffff:","ingress"));
	clean();
	puts("PASS chain 0 replacement retained when a different chain shares its cookie");

	assert(!bt10_sqm_apply("wan0",10000,20000,SQM_CAKE));
	ifb=if_nametoindex(SQM_IFB);
	assert(!SQM_TC("qdisc","add","dev","peer0","handle","ffff:","ingress"));
	assert(!SQM_TC("filter","add","dev","peer0","parent","ffff:","protocol","ipv6",
	               "pref","1","handle","1","matchall","action","mirred",
	               "egress","redirect","dev",SQM_IFB));
	assert(bt10_sqm_stop() && !access(SQM_STATE,F_OK) && sqm_ifb_up(ifb));
	assert(!sqm_view(ifb,&replacement,1) && !replacement.root);
	assert(!SQM_TC("qdisc","add","dev","wan0","handle","ffff:","ingress"));
	assert(!SQM_TC("qdisc","del","dev","peer0","handle","ffff:","ingress"));
	assert(!bt10_sqm_stop());
	assert(!SQM_TC("qdisc","del","dev","wan0","handle","ffff:","ingress"));
	clean();
	puts("PASS external redirect on another interface retains IFB until released");

	assert(!bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
	assert(!SQM_IP("link","del","dev","wan0"));
	create_wan();
	assert(!bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
	assert(!bt10_sqm_apply("peer0",9400,0,SQM_HTB));
	assert(!bt10_sqm_stop());
	clean();
	puts("PASS WAN re-creation and changed uplink");

	assert(!bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
	unsigned original=if_nametoindex("wan0");
	assert(!SQM_IP("link","set","dev","wan0","down"));
	assert(!SQM_IP("link","set","dev","wan0","name","wan2"));
	assert(!SQM_IP("link","set","dev","wan2","up"));
	assert(if_nametoindex("wan2")==original);
	/* Reuse the old name with a foreign qdisc before the controller notices. */
	assert(!SQM_IP("link","add","name","wan0","type","veth","peer","name","peer2"));
	assert(!SQM_IP("link","set","dev","wan0","up"));
	assert(!SQM_TC("qdisc","add","dev","wan0","root","handle","7:","fq_codel"));
	assert(!bt10_sqm_stop());
	struct sqm_view moved;
	assert(!sqm_view(original,&moved,1));
	assert(!moved.root && !moved.leaf && !moved.ingress && !moved.external);
	assert(!SQM_TC("qdisc","del","dev","wan0","root","handle","7:"));
	assert(!SQM_IP("link","del","dev","wan0"));
	assert(!SQM_IP("link","set","dev","wan2","down"));
	assert(!SQM_IP("link","set","dev","wan2","name","wan0"));
	assert(!SQM_IP("link","set","dev","wan0","up"));
	clean();
	assert(!bt10_sqm_apply("wan0",0,18000,SQM_HTB));
	sample(1,0);
	sample(1,1);
	assert(!bt10_sqm_stop());
	clean();
	puts("PASS renamed WAN detaches both redirects, preserves reused name and recovers");

	assert(!bt10_sqm_apply("wan0",0,18000,SQM_HTB));
	assert(!SQM_IP("link","set","dev",SQM_IFB,"down"));
	assert(bt10_sqm_stats("wan0",1,NULL,NULL));
	assert(!bt10_sqm_stop());
	clean();
	assert(!bt10_sqm_apply("wan0",0,18000,SQM_HTB));
	assert(!sqm_filter("wan0",1,0));
	assert(bt10_sqm_stats("wan0",1,NULL,NULL));
	assert(!bt10_sqm_apply("wan0",0,18000,SQM_HTB));
	sample(1,1);
	assert(!bt10_sqm_stop());
	clean();
	puts("PASS disabled IFB, disappeared IPv6 filter and recovery");

	for (unsigned i=1;i<=install;i++) {
		calls=0;
		fail_at=i;
		assert(bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
		clean();
	}
	fail_at=0;
	assert(!bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
	fail_at=calls+2;
	assert(bt10_sqm_apply("wan0",8500,18000,SQM_HTB));
	clean();
	printf("PASS rollback of %u install steps and second class rate update\n",install);
	fail_at=0;
	recover(SQM_HTB,install);
	/* Fail each redirect removal, ingress deletion, root deletion and
	 * IFB deletion once. A retry must leave the next install unblocked. */
	for (unsigned i=1;i<=5;i++) {
		fail_at=0;
		assert(!bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
		fail_at=calls+i;
		assert(bt10_sqm_stop());
		fail_at=0;
		assert(!bt10_sqm_stop());
		clean();
	}
	assert(!bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
	assert(!bt10_sqm_stop());
	clean();
	puts("PASS retry of all five removal steps and fresh installation");

	assert(!bt10_sqm_apply("wan0",10000,20000,SQM_HTB));
	assert(!bt10_sqm_apply("wan0",10000,20000,SQM_CAKE));
	for (int down=0;down<2;down++)
		for (int v6=0;v6<2;v6++) sample(down,v6);
	unsigned long long redirected=0;
	assert(!sqm_counters("wan0",1,NULL,NULL,&redirected) && redirected>=8*512);
	assert(!bt10_sqm_apply("wan0",0,10000,SQM_CAKE));
	sample(1,1);
	assert(!bt10_sqm_apply("wan0",10000,0,SQM_CAKE));
	sample(0,1);
	assert(!SQM_TC("qdisc","del","dev","wan0","root","handle","b710:"));
	assert(!SQM_TC("qdisc","add","dev","wan0","root","handle","b710:","cake"));
	assert(!bt10_sqm_stop());
	assert(!SQM_TC("qdisc","del","dev","wan0","root","handle","b710:"));
	clean();
	puts("PASS CAKE switch, IPv4/IPv6, independent directions, redirect bytes and foreign replacement");
	calls=0;
	assert(!bt10_sqm_apply("wan0",10000,20000,SQM_CAKE));
	install=calls;
	assert(!bt10_sqm_stop());
	for (unsigned i=1;i<=install;i++) {
		calls=0;
		fail_at=i;
		assert(bt10_sqm_apply("wan0",10000,20000,SQM_CAKE));
		clean();
	}
	printf("PASS rollback of %u CAKE install steps\n",install);
	fail_at=0;
	recover(SQM_CAKE,install);

	/* The second CAKE command creates the IFB. At this point the creator
	 * only knows the WAN identity and the IFB has no qdisc of its own. */
	interrupted(SQM_CAKE,2,0);
	assert(!SQM_IP("link","set","dev",SQM_IFB,"name","orphan"));
	assert(!SQM_IP("link","add","name",SQM_IFB,"type","ifb"));
	assert(!bt10_sqm_stop());
	assert(!if_nametoindex("orphan") && if_nametoindex(SQM_IFB));
	assert(!SQM_IP("link","del","dev",SQM_IFB));
	clean();
	assert(!bt10_sqm_apply("wan0",0,20000,SQM_CAKE));
	char id[16];
	snprintf(id,sizeof(id),"%u",if_nametoindex(SQM_IFB));
	assert(!SQM_IP("link","del","dev",SQM_IFB));
	assert(!SQM_IP("link","add","name",SQM_IFB,"index",id,"type","ifb"));
	assert(!bt10_sqm_stop() && if_nametoindex(SQM_IFB));
	assert(!SQM_IP("link","del","dev",SQM_IFB));
	clean();
	puts("PASS pending IFB rename, replacement with reused name and index");

	/* Never claim a matching MAC on another type of interface. Reject
	 * an IFB bearing that MAC if it predates the installation. */
	unsigned char mac[6];
	char addr[18];
	sqm_ifb_mac(if_nametoindex("wan0"),mac);
	snprintf(addr,sizeof(addr),"%02x:%02x:%02x:%02x:%02x:%02x",
	         mac[0],mac[1],mac[2],mac[3],mac[4],mac[5]);
	assert(!SQM_IP("link","add","name","taken","address",addr,"type","ifb"));
	assert(bt10_sqm_apply("wan0",0,20000,SQM_HTB)==SQM_CONFLICT);
	assert(!SQM_IP("link","del","dev","taken"));
	assert(!SQM_IP("link","add","name","other","address",addr,"type","veth","peer","name","peer2"));
	assert(!bt10_sqm_apply("wan0",0,20000,SQM_HTB));
	assert(!bt10_sqm_stop());
	assert(!SQM_IP("link","del","dev","other"));
	clean();
	puts("PASS IFB marker collision and same MAC on non-IFB link");
	modified();
	return 0;
}
