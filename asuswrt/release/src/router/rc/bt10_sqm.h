#ifndef BT10_SQM_H
#define BT10_SQM_H

/* Standalone BT10 traffic control backend. No NVRAM or policy decisions.
 * Only take over implicit (handle 0) qdiscs. Never use "replace" or clear
 * a filter chain. The stored interface indices distinguish reused names. */
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <net/if.h>
#include <linux/rtnetlink.h>
#include <linux/pkt_sched.h>
#include <linux/pkt_cls.h>
#include <linux/tc_act/tc_mirred.h>
#include <linux/gen_stats.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef SQM_RUN_DIR
#define SQM_RUN_DIR "/var/run"
#endif
#define SQM_STATE SQM_RUN_DIR "/bt10-sqm.state"
#define SQM_HTB 1
#define SQM_CAKE 2
#define SQM_CONFLICT -2
#define SQM_MIN_RATE 64U
#define SQM_MAX_RATE 10000000U
#define SQM_IFB "bt10ifb0"
/* Our only class always uses an explicit quantum. The unused root r2q
 * divisor distinguishes our tree from a replacement using the same IDs. */
#define SQM_R2Q 46864
/* Both CAKE and FQ-CoDel report the configured memory limit. Use a
 * distinctive value to recognize a replacement even with the same ID. */
#define SQM_MEMORY (16U*1024*1024 + SQM_R2Q)
#define SQM_ROOT 0xb7100000U
#define SQM_LEAF 0xb7110000U
#define SQM_ING  0xffff0000U

struct sqm_state {
	char wan[IFNAMSIZ];
	unsigned index, ifb, up, down, mode;
	int ingress;
};

struct sqm_view {
	int root, owned_root, leaf, ingress, owned_ingress, external, cls, other_filter, valid;
	unsigned filters, counted, check_ifb, referenced, found_ifb;
	unsigned target[2];
	unsigned long long redirected, rate;
	unsigned long long bytes, packets;
};

static int sqm_device(const char *dev)
{
	return dev && *dev && strlen(dev)<IFNAMSIZ && strcmp(dev,SQM_IFB) &&
	       strcmp(dev,"lo") && *dev!='-' && *dev!='.' &&
	       !dev[strspn(dev,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")];
}

/* An overlapping priority/handle is not proof of ownership. The marker
 * survives a missing IFB, so stale redirects can still be detached. */
static struct rtattr *sqm_attr(struct rtattr *a, unsigned type)
{
	if (!a) return NULL;
	int len=RTA_PAYLOAD(a);
	for (struct rtattr *r=RTA_DATA(a); RTA_OK(r,len); r=RTA_NEXT(r,len))
		if ((r->rta_type & NLA_TYPE_MASK)==type) return r;
	return NULL;
}

/* Query the mirred action table after detaching our redirects. An action
 * on another WAN, chain or classifier can still depend on this IFB. */
static int sqm_actions(struct nlmsghdr *msg, struct sqm_view *v)
{
	if (msg->nlmsg_len<NLMSG_LENGTH(sizeof(struct tcamsg))) return -1;
	struct tcamsg *t=NLMSG_DATA(msg);
	int len=TA_PAYLOAD(msg);
	for (struct rtattr *list=TA_RTA(t); RTA_OK(list,len); list=RTA_NEXT(list,len)) {
		if ((list->rta_type & NLA_TYPE_MASK)!=TCA_ACT_TAB) continue;
		int rem=RTA_PAYLOAD(list);
		for (struct rtattr *a=RTA_DATA(list); RTA_OK(a,rem); a=RTA_NEXT(a,rem)) {
			struct rtattr *params=sqm_attr(sqm_attr(a,TCA_ACT_OPTIONS),TCA_MIRRED_PARMS);
			struct tc_mirred redirect;
			if (!params || RTA_PAYLOAD(params)<sizeof(redirect)) return -1;
			memcpy(&redirect,RTA_DATA(params),sizeof(redirect));
			if (redirect.ifindex==v->check_ifb) v->referenced=1;
		}
		return rem ? -1 : 0;
	}
	return -1;
}

static int sqm_cookie(struct rtattr *options, struct sqm_view *v, int v6)
{
	struct rtattr *actions=sqm_attr(options,TCA_MATCHALL_ACT);
	struct rtattr *action=sqm_attr(actions,1);
	struct rtattr *cookie=sqm_attr(action,TCA_ACT_COOKIE);
	struct rtattr *kind=sqm_attr(action,TCA_ACT_KIND);
	struct rtattr *params=sqm_attr(sqm_attr(action,TCA_ACT_OPTIONS),TCA_MIRRED_PARMS);
	struct rtattr *stats=sqm_attr(sqm_attr(action,TCA_ACT_STATS),TCA_STATS_BASIC);
	struct tc_mirred redirect;
	if (!cookie || RTA_PAYLOAD(cookie)!=8 || memcmp(RTA_DATA(cookie),"BT10SQM1",8) ||
	    sqm_attr(actions,2) || !kind || RTA_PAYLOAD(kind)!=sizeof("mirred") ||
	    memcmp(RTA_DATA(kind),"mirred",sizeof("mirred")) ||
	    !params || RTA_PAYLOAD(params)<sizeof(redirect)) return 0;
	memcpy(&redirect,RTA_DATA(params),sizeof(redirect));
	if (redirect.eaction!=TCA_EGRESS_REDIR || redirect.action!=TC_ACT_STOLEN) return 0;
	v->target[v6]=redirect.ifindex;
	if (stats && RTA_PAYLOAD(stats)>=12) {
		struct gnet_stats_basic basic={0};
		memcpy(&basic,RTA_DATA(stats),12);
		v->redirected+=basic.bytes;
		v->counted++;
	}
	return 1;
}

/* Dump via rtnetlink. Counters are native kernel values, independent of tc
 * layout or locale. Ignore messages about other devices in the same dump. */
static int sqm_entry(struct sqm_view *v, unsigned parent, struct nlmsghdr *msg)
{
	struct tcmsg *t=NLMSG_DATA(msg);
	unsigned h=t->tcm_handle, chain=0;
	const char *kind=NULL;
	struct rtattr *options=NULL, *stab=NULL;
	int shared=0, len=TCA_PAYLOAD(msg);
	for (struct rtattr *a=TCA_RTA(t); RTA_OK(a,len); a=RTA_NEXT(a,len)) {
		if ((a->rta_type & NLA_TYPE_MASK)==TCA_OPTIONS) options=a;
		if (a->rta_type==TCA_INGRESS_BLOCK) shared=1;
		if (a->rta_type==TCA_CHAIN) {
			if (RTA_PAYLOAD(a)!=sizeof(chain)) return -1;
			memcpy(&chain,RTA_DATA(a),sizeof(chain));
		}
		if ((a->rta_type & NLA_TYPE_MASK)==TCA_STAB) stab=a;
		if (a->rta_type==TCA_KIND && RTA_PAYLOAD(a) &&
		    memchr(RTA_DATA(a),0,RTA_PAYLOAD(a))) kind=RTA_DATA(a);
		if (msg->nlmsg_type!=RTM_NEWQDISC || h!=SQM_ROOT || a->rta_type!=TCA_STATS2) continue;
		int rem=RTA_PAYLOAD(a);
		for (struct rtattr *b=RTA_DATA(a); RTA_OK(b,rem); b=RTA_NEXT(b,rem)) {
			if (b->rta_type!=TCA_STATS_BASIC || RTA_PAYLOAD(b)<12) continue;
			struct gnet_stats_basic stats={0};
			memcpy(&stats,RTA_DATA(b),12);
			v->bytes=stats.bytes;
			v->packets=stats.packets;
			v->valid=1;
		}
	}
	if (!kind) return -1;
	if (msg->nlmsg_type==RTM_NEWTCLASS) {
		if (h==(SQM_ROOT|1) && !strcmp(kind,"htb")) {
			struct rtattr *params=sqm_attr(options,TCA_HTB_PARMS);
			struct tc_htb_opt opt;
			v->cls=1;
			if (params && RTA_PAYLOAD(params)>=sizeof(opt)) {
				memcpy(&opt,RTA_DATA(params),sizeof(opt));
				/* Our maximum is 1.25 GB/s, below the 32-bit limit. */
				if (opt.rate.rate==opt.ceil.rate) v->rate=opt.rate.rate;
			}
		}
		/* Active FQ-CoDel flows are reported as synthetic classes. */
		else if (TC_H_MAJ(h)==SQM_LEAF && !strcmp(kind,"fq_codel")) return 0;
		else v->external=1;
	} else if (msg->nlmsg_type==RTM_NEWTFILTER) {
		/* The classifier header (handle zero) precedes the rule. */
		unsigned pref=t->tcm_info>>16, proto=ntohs((unsigned short)t->tcm_info);
		/* The dump includes every chain. Another chain can reference
		 * the same action and cookie without owning our chain-0 slot. */
		if (chain || parent!=SQM_ING || strcmp(kind,"matchall") ||
		    !((pref==46864 && proto==0x0800) || (pref==46865 && proto==0x86dd)) ||
		    (h && (h!=pref || !sqm_cookie(options,v,pref==46865))))
			v->other_filter=1;
		else if (h) v->filters |= pref==46864 ? 1U : 2U;
	} else if (t->tcm_parent==TC_H_INGRESS) {
		v->ingress=(!shared && h==SQM_ING && !strcmp(kind,"ingress")) ? 1 : -1;
		struct rtattr *base=sqm_attr(stab,TCA_STAB_BASE);
		struct tc_sizespec spec;
		if (v->ingress==1 && base && RTA_PAYLOAD(base)==sizeof(spec)) {
			memcpy(&spec,RTA_DATA(base),sizeof(spec));
			v->owned_ingress=spec.mtu==18 && spec.tsize==23 && spec.mpu==1 &&
			                 !spec.cell_log && !spec.size_log && spec.cell_align==-1 &&
			                 !spec.overhead && !spec.linklayer;
		}
	} else if (h==SQM_ROOT && t->tcm_parent==TC_H_ROOT && !strcmp(kind,"htb")) {
		v->root=SQM_HTB;
		struct rtattr *init=sqm_attr(options,TCA_HTB_INIT);
		struct tc_htb_glob glob;
		if (init && RTA_PAYLOAD(init)>=sizeof(glob)) {
			memcpy(&glob,RTA_DATA(init),sizeof(glob));
			v->owned_root=glob.rate2quantum==SQM_R2Q && glob.defcls==1;
		}
		if (!v->owned_root) v->external=1;
	} else if (h==SQM_ROOT && t->tcm_parent==TC_H_ROOT && !strcmp(kind,"cake")) {
		v->root=SQM_CAKE;
		struct rtattr *rate=sqm_attr(options,TCA_CAKE_BASE_RATE64);
		if (rate && RTA_PAYLOAD(rate)==sizeof(v->rate))
			memcpy(&v->rate,RTA_DATA(rate),sizeof(v->rate));
		struct rtattr *limit=sqm_attr(options,TCA_CAKE_MEMORY);
		unsigned bytes=0;
		if (limit && RTA_PAYLOAD(limit)==sizeof(bytes))
			memcpy(&bytes,RTA_DATA(limit),sizeof(bytes));
		v->owned_root=bytes==SQM_MEMORY;
		if (!v->owned_root) v->external=1;
	} else if (h==SQM_LEAF && t->tcm_parent==(SQM_ROOT|1) && !strcmp(kind,"fq_codel")) {
		struct rtattr *limit=sqm_attr(options,TCA_FQ_CODEL_MEMORY_LIMIT);
		unsigned bytes=0;
		if (limit && RTA_PAYLOAD(limit)==sizeof(bytes))
			memcpy(&bytes,RTA_DATA(limit),sizeof(bytes));
		if (bytes==SQM_MEMORY) v->leaf=1;
		else v->external=1;
	} else if (h || (strcmp(kind,"noqueue") && strcmp(kind,"mq") &&
	           strcmp(kind,"fq") && strcmp(kind,"fq_codel") && strcmp(kind,"pfifo_fast") &&
	           strcmp(kind,"pfifo"))) v->external=1;
	return 0;
}

/* A private, locally administered IFB MAC is set atomically by RTM_NEWLINK.
 * It survives a rename, including one before we could record the ifindex. */
static void sqm_ifb_mac(unsigned wan, unsigned char mac[6])
{
	unsigned id=htonl(wan);
	mac[0]=0x02;
	mac[1]=0xb7;
	memcpy(mac+2,&id,sizeof(id));
}

static int sqm_link(struct nlmsghdr *msg, unsigned wan, struct sqm_view *v)
{
	if (msg->nlmsg_len<NLMSG_LENGTH(sizeof(struct ifinfomsg))) return -1;
	struct ifinfomsg *link=NLMSG_DATA(msg);
	unsigned char mac[6];
	sqm_ifb_mac(wan,mac);
	int match=0, ifb=0, len=IFLA_PAYLOAD(msg);
	for (struct rtattr *a=IFLA_RTA(link); RTA_OK(a,len); a=RTA_NEXT(a,len)) {
		if (a->rta_type==IFLA_ADDRESS && RTA_PAYLOAD(a)==sizeof(mac))
			match=!memcmp(RTA_DATA(a),mac,sizeof(mac));
		if ((a->rta_type & NLA_TYPE_MASK)==IFLA_LINKINFO) {
			struct rtattr *kind=sqm_attr(a,IFLA_INFO_KIND);
			ifb=kind && RTA_PAYLOAD(kind)==sizeof("ifb") && !memcmp(RTA_DATA(kind),"ifb",sizeof("ifb"));
		}
	}
	if (match && ifb) {
		if (v->found_ifb || link->ifi_index<=0) return -1;
		v->found_ifb=link->ifi_index;
	}
	return len ? -1 : 0;
}

static int sqm_request(struct nlmsghdr *req, unsigned index, unsigned parent, struct sqm_view *v)
{
	unsigned type=req->nlmsg_type;
	int fd=socket(AF_NETLINK,SOCK_RAW|SOCK_CLOEXEC,NETLINK_ROUTE), ret=-1;
	if (fd<0) return -1;
	struct timeval timeout={1,0};
	struct sockaddr_nl addr={.nl_family=AF_NETLINK};
	void *buf=malloc(32768);
	if (!buf || setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof(timeout)) ||
	    sendto(fd,req,req->nlmsg_len,0,(struct sockaddr *)&addr,sizeof(addr))<0) goto out;
	for (;;) {
		socklen_t size=sizeof(addr);
		int n=recvfrom(fd,buf,32768,MSG_TRUNC,(struct sockaddr *)&addr,&size);
		if (n<=0 || n>32768 || addr.nl_pid) break;
		for (struct nlmsghdr *m=buf; NLMSG_OK(m,n); m=NLMSG_NEXT(m,n)) {
			if (m->nlmsg_seq!=1 || (m->nlmsg_flags & NLM_F_DUMP_INTR)) goto out;
			if (m->nlmsg_type==NLMSG_DONE) {
				if (m->nlmsg_len<NLMSG_LENGTH(sizeof(int)) || !*(int *)NLMSG_DATA(m)) ret=0;
				goto out;
			}
			if (type==RTM_GETLINK) {
				if (m->nlmsg_type!=RTM_NEWLINK || sqm_link(m,index,v)) goto out;
				continue;
			}
			if (type==RTM_GETACTION) {
				if (m->nlmsg_type!=RTM_GETACTION || sqm_actions(m,v)) goto out;
				continue;
			}
			if (m->nlmsg_type!=type-2 || m->nlmsg_len<NLMSG_LENGTH(sizeof(struct tcmsg))) goto out;
			struct tcmsg *t=NLMSG_DATA(m);
			if ((unsigned)t->tcm_ifindex==index && sqm_entry(v,parent,m)) goto out;
		}
		if (n) break;
	}
out:
	free(buf);
	close(fd);
	return ret;
}

static int sqm_dump(unsigned index, unsigned type, unsigned parent, struct sqm_view *v)
{
	struct { struct nlmsghdr n; struct tcmsg t; } req={
		.n={.nlmsg_len=NLMSG_LENGTH(sizeof(struct tcmsg)), .nlmsg_type=type,
		    .nlmsg_flags=NLM_F_REQUEST|NLM_F_DUMP, .nlmsg_seq=1},
		.t={.tcm_ifindex=index, .tcm_parent=parent}
	};
	return sqm_request(&req.n,index,parent,v);
}

static int sqm_referenced(unsigned ifb)
{
	struct {
		struct nlmsghdr n;
		struct tcamsg t;
		struct rtattr table, action, kind;
		char name[8];
	} req={
		.n={.nlmsg_len=sizeof(req), .nlmsg_type=RTM_GETACTION,
		    .nlmsg_flags=NLM_F_REQUEST|NLM_F_DUMP, .nlmsg_seq=1},
		.table={RTA_LENGTH(16),TCA_ACT_TAB}, .action={RTA_LENGTH(12),1},
		.kind={RTA_LENGTH(sizeof("mirred")),TCA_ACT_KIND}, .name="mirred"
	};
	/* cls_matchall releases actions via RCU work after filter deletion.
	 * Give that deferred release a short grace period. A persistent
	 * reference or a failed dump always keeps the IFB intact. */
	for (int i=0; i<4; i++) {
		struct sqm_view v={.check_ifb=ifb};
		if (i) usleep(40000);
		if (sqm_request(&req.n,0,0,&v)) return 1;
		if (!v.referenced) return 0;
	}
	return 1;
}

static int sqm_view(unsigned index, struct sqm_view *v, int check_tree)
{
	memset(v,0,sizeof(*v));
	if (sqm_dump(index,RTM_GETQDISC,0,v)) return -1;
	if (check_tree && v->root) {
		if ((v->root==SQM_HTB && sqm_dump(index,RTM_GETTCLASS,0,v)) ||
		    sqm_dump(index,RTM_GETTFILTER,SQM_ROOT,v) ||
		    (v->cls && sqm_dump(index,RTM_GETTFILTER,SQM_ROOT|1,v)) ||
		    (v->leaf && sqm_dump(index,RTM_GETTFILTER,SQM_LEAF,v))) return -1;
		if (v->other_filter) v->external=1;
		v->other_filter=0;
	}
	if (check_tree && v->ingress==1 && sqm_dump(index,RTM_GETTFILTER,SQM_ING,v)) return -1;
	return 0;
}

/* Absolute executables and argv only. The service can inherit init's signal
 * mask and SIGCHLD handler. Keep its reaper out of our short wait. */
static inline int sqm_exec(const char *const argv[])
{
	sigset_t mask, saved;
	sigemptyset(&mask);
	sigaddset(&mask,SIGCHLD);
	if (sigprocmask(SIG_BLOCK,&mask,&saved)) return -1;
	pid_t pid=fork();
	if (!pid) {
		sigemptyset(&mask);
		if (sigprocmask(SIG_SETMASK,&mask,NULL) || signal(SIGALRM,SIG_DFL)==SIG_ERR) _exit(126);
		alarm(3);
		execv(argv[0],(char *const *)argv);
		_exit(127);
	}
	int status=0;
	pid_t done=-1;
	if (pid>0) do done=waitpid(pid,&status,0); while (done<0 && errno==EINTR);
	sigprocmask(SIG_SETMASK,&saved,NULL);
	return pid>0 && done==pid && WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}
#ifndef SQM_EXEC
#define SQM_EXEC sqm_exec
#endif

#define SQM_TC(...) SQM_EXEC((const char *const[]){"/usr/sbin/tc",__VA_ARGS__,NULL})
#define SQM_IP(...) SQM_EXEC((const char *const[]){"/usr/sbin/ip",__VA_ARGS__,NULL})

static int sqm_rate_valid(unsigned rate)
{
	return !rate || (rate>=SQM_MIN_RATE && rate<=SQM_MAX_RATE);
}

static int sqm_read(struct sqm_state *s)
{
	struct stat st;
	memset(s,0,sizeof(*s));
	int fd=open(SQM_STATE,O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);
	if (fd<0) return errno==ENOENT ? 0 : -1;
	int ok=!fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_uid==geteuid() &&
	       !(st.st_mode & 077) && st.st_size==sizeof(*s) && read(fd,s,sizeof(*s))==sizeof(*s);
	close(fd);
	/* A pending IFB creation may have a rate without an index, never
	 * the reverse. Reject inconsistent journals before changing links. */
	return ok && !s->wan[IFNAMSIZ-1] && sqm_device(s->wan) && s->index &&
	       (s->mode==SQM_HTB || s->mode==SQM_CAKE) &&
	       sqm_rate_valid(s->up) && sqm_rate_valid(s->down) &&
	       (!s->ifb || (s->down && s->ifb!=s->index)) &&
	       (!s->ingress || (s->ifb && (s->ingress==1 || s->ingress==2))) ? 0 : -1;
}

static int sqm_save(const struct sqm_state *s)
{
	if (!s->up && !s->down && !s->ifb && !s->ingress)
		return !unlink(SQM_STATE) || errno==ENOENT ? 0 : -1;
	char tmp[]=SQM_STATE ".XXXXXX";
	int fd=mkstemp(tmp);
	if (fd<0) return -1;
	int ok=write(fd,s,sizeof(*s))==sizeof(*s);
	if (close(fd) || !ok || rename(tmp,SQM_STATE)) {
		unlink(tmp);
		return -1;
	}
	return 0;
}

static int sqm_root(const char *dev, unsigned mode, unsigned rate)
{
	if (mode==SQM_HTB)
		return SQM_TC("qdisc","add","dev",dev,"root","handle","b710:","htb","default","1","r2q","46864");
	char speed[24], limit[24];
	snprintf(speed,sizeof(speed),"%ukbit",rate);
	snprintf(limit,sizeof(limit),"%u",SQM_MEMORY);
	return SQM_TC("qdisc","add","dev",dev,"root","handle","b710:","cake",
	              "bandwidth",speed,"besteffort","memlimit",limit,
	              !strcmp(dev,SQM_IFB) ? "ingress" : "egress");
}

static int sqm_class(const char *dev, unsigned rate, int change)
{
	char speed[24], burst[24];
	/* About one millisecond at the requested rate with room for two MTUs. */
	snprintf(speed,sizeof(speed),"%ukbit",rate);
	snprintf(burst,sizeof(burst),"%u",rate<32768 ? 4096 : rate/8);
	return SQM_TC("class",change ? "change" : "add","dev",dev,"parent","b710:",
	              "classid","b710:1","htb","rate",speed,"burst",burst,"cburst",burst,"quantum","1514");
}

static int sqm_leaf(const char *dev, unsigned rate)
{
	char limit[24];
	snprintf(limit,sizeof(limit),"%u",SQM_MEMORY);
	if (sqm_class(dev,rate,0)) return -1;
	return SQM_TC("qdisc","add","dev",dev,"parent","b710:1","handle","b711:",
	              "fq_codel","target","5ms","interval","100ms","limit","1024","ecn",
	              "memory_limit",limit);
}

static int sqm_filter(const char *dev, int v6, int add)
{
	const char *pref=v6 ? "46865" : "46864", *proto=v6 ? "ipv6" : "ip";
	/* Linux 4.19 mall_delete() rejects deletion by handle. After the
	 * caller checks chain 0, handle and cookie, remove the single-rule
	 * matchall classifier at this exact parent, protocol and priority. */
	if (!add)
		return SQM_TC("filter","del","dev",dev,"parent","ffff:","protocol",proto,
		              "pref",pref,"matchall");
	return SQM_TC("filter","add","dev",dev,"parent","ffff:","protocol",proto,
	              "pref",pref,"handle",pref,"matchall","action","mirred","egress","redirect","dev",SQM_IFB,"cookie","4254313053514d31");
}

/* Return a unique matching IFB, zero if absent, or -1 on uncertainty. */
static int sqm_find_ifb(unsigned wan)
{
	struct { struct nlmsghdr n; struct ifinfomsg i; } req={
		.n={.nlmsg_len=sizeof(req), .nlmsg_type=RTM_GETLINK,
		    .nlmsg_flags=NLM_F_REQUEST|NLM_F_DUMP, .nlmsg_seq=1}
	};
	struct sqm_view v={0};
	return sqm_request(&req.n,wan,0,&v) ? -1 : (int)v.found_ifb;
}

/* A copied action cookie does not authorize detaching a redirect to
 * another target. Linux clears the target index on device removal. Those
 * dead redirects must still be removed or they can drop all WAN traffic. */
static unsigned sqm_detachable(const struct sqm_view *v, unsigned ifb)
{
	unsigned mask=v->filters;
	for (int i=0; i<2; i++)
		if (v->target[i] && v->target[i]!=ifb) mask &= ~(1U<<i);
	return mask;
}

static int sqm_redirecting(const struct sqm_view *v, unsigned ifb)
{
	return ifb && v->owned_ingress && !v->other_filter && v->filters==3 &&
	       v->target[0]==ifb && v->target[1]==ifb;
}

/* Never delete an unrelated qdisc or link, even after a WAN or QoS restart.
 * Detach the redirects first. If a third party has added filters, leave
 * their ingress qdisc in place. */
static int sqm_remove(struct sqm_state *s, int up, int down)
{
	struct sqm_view v;
	/* A renamed WAN retains its filters. Deleting the IFB while a redirect
	 * survives would drop all its packets. Only skip a confirmed gone link. */
	char dev[IFNAMSIZ];
	if (s->index && !if_indextoname(s->index,dev)) {
		if (errno!=ENXIO && errno!=ENODEV) return -1;
	} else if (s->index) {
		if (!sqm_device(dev) || sqm_view(s->index,&v,1)) return -1;
		if (down && s->ingress && v.ingress==1 && v.filters) {
			unsigned mask=sqm_detachable(&v,s->ifb);
			for (int i=0; i<2; i++)
				if ((mask & (1U<<i)) &&
				    (s->index!=if_nametoindex(dev) || sqm_filter(dev,i,0))) return -1;
			if (sqm_view(s->index,&v,1) || sqm_detachable(&v,s->ifb)) return -1;
		}
		if (down && s->ingress && v.owned_ingress && !v.other_filter && !v.filters &&
		    (s->index!=if_nametoindex(dev) ||
		     SQM_TC("qdisc","del","dev",dev,"handle","ffff:","ingress"))) return -1;
		/* Once detached, a later cleanup retry must leave a newly
		 * installed ingress alone, even if another IFB user persists. */
		if (down && s->ingress) {
			s->ingress=0;
			if (sqm_save(s)) return -1;
		}
		if (up && s->up && v.owned_root) {
			if (v.external || s->index!=if_nametoindex(dev) ||
			    SQM_TC("qdisc","del","dev",dev,"root","handle","b710:")) return -1;
		}
	}
	if (up) s->up=0;
	if (down) {
		s->ingress=0;
		if (s->down || s->ifb) {
			int index=sqm_find_ifb(s->index);
			if (index<0) return -1;
			s->ifb=s->ifb && s->ifb!=(unsigned)index ? 0 : (unsigned)index;
		}
		if (s->ifb && !if_indextoname(s->ifb,dev)) {
			if (errno!=ENXIO && errno!=ENODEV) return -1;
		} else if (s->ifb) {
			if ((strcmp(dev,SQM_IFB) && !sqm_device(dev)) || sqm_view(s->ifb,&v,1)) return -1;
			if (v.ingress || sqm_referenced(s->ifb)) {
				/* Release our rate limit but keep the link and the state
				 * file until the external rule has been removed. */
				if (v.owned_root && !v.external && s->ifb==if_nametoindex(dev))
					SQM_TC("qdisc","del","dev",dev,"root","handle","b710:");
				return -1;
			}
			if (v.external || s->ifb!=if_nametoindex(dev) ||
			    SQM_IP("link","del","dev",dev)) return -1;
		}
		s->ifb=s->down=0;
	}
	return 0;
}

static int sqm_ifb_up(unsigned index)
{
	if (!index || index!=if_nametoindex(SQM_IFB)) return 0;
	struct ifreq ifr={.ifr_name=SQM_IFB};
	int fd=socket(AF_INET,SOCK_DGRAM|SOCK_CLOEXEC,0);
	if (fd<0) return 0;
	int up=!ioctl(fd,SIOCGIFFLAGS,&ifr) && (ifr.ifr_flags & IFF_UP);
	close(fd);
	return up;
}

static int sqm_ready(const struct sqm_view *v, unsigned mode, unsigned kbit)
{
	return v->owned_root && (unsigned)v->root==mode && !v->external && v->rate==kbit*125ULL &&
	       (mode==SQM_CAKE || (v->cls && v->leaf));
}

static int sqm_update(struct sqm_state *s, const char *wan, unsigned up, unsigned down, unsigned mode)
{
	struct sqm_view v, mirror;
	unsigned index=wan ? if_nametoindex(wan) : 0;
	if (wan && !index) return -1;
	if (!wan || index!=s->index || strcmp(wan,s->wan) || s->mode!=mode ||
	    (mode==SQM_CAKE && (s->up!=up || s->down!=down))) {
		if (sqm_remove(s,1,1) || sqm_save(s)) return -1;
		if (!wan) return 0;
		strcpy(s->wan,wan);
		s->index=index;
		s->mode=mode;
	}
	if (sqm_view(index,&v,1)) return -1;
	int keep_up=up && s->up && sqm_ready(&v,mode,s->up);
	int keep_down=down && sqm_ifb_up(s->ifb) &&
	              s->ingress && sqm_redirecting(&v,s->ifb) &&
	              !sqm_view(s->ifb,&mirror,1) && !mirror.ingress && sqm_ready(&mirror,mode,s->down);
	if ((!keep_up && s->up) || (!keep_down && (s->down || s->ifb || s->ingress))) {
		if (sqm_remove(s,!keep_up,!keep_down) || sqm_save(s) || sqm_view(index,&v,1)) return -1;
	}
	if (v.external || v.ingress<0 || v.other_filter || (v.ingress && !keep_down) ||
	    (!keep_up && (v.root || v.leaf)) ||
	    (down && !keep_down && (v.ingress || if_nametoindex(SQM_IFB) || sqm_find_ifb(index))))
		return SQM_CONFLICT;
	/* Journal intent before each new, independently removable resource.
	 * A worker can be killed after tc/ip changes the kernel, even before
	 * the waitpid returns. All child qdiscs belong to a marked root. */
	if (up && !keep_up) {
		s->up=up;
		if (sqm_save(s) || index!=if_nametoindex(wan) || sqm_root(wan,mode,up) ||
		    (mode==SQM_HTB && sqm_leaf(wan,up))) return -1;
	}
	if (down && !keep_down) {
		unsigned char mac[6];
		char addr[18];
		sqm_ifb_mac(index,mac);
		snprintf(addr,sizeof(addr),"%02x:%02x:%02x:%02x:%02x:%02x",
		         mac[0],mac[1],mac[2],mac[3],mac[4],mac[5]);
		s->down=down;
		if (sqm_save(s) || SQM_IP("link","add","name",SQM_IFB,"address",addr,"type","ifb")) return -1;
		int created=sqm_find_ifb(index);
		if (created<=0 || (unsigned)created!=if_nametoindex(SQM_IFB)) return -1;
		s->ifb=created;
		if (sqm_save(s) ||
		    SQM_IP("link","set","dev",SQM_IFB,"up") || sqm_root(SQM_IFB,mode,down) ||
		    (mode==SQM_HTB && sqm_leaf(SQM_IFB,down))) return -1;
		if (index!=if_nametoindex(wan) || sqm_view(index,&v,0) || v.ingress) return -1;
		s->ingress=1;
		/* All ingress qdiscs use ffff:. Mark ours atomically with an
		 * identity size table. Slots 1..23, cell_log=0 and align=-1
		 * preserve every positive length, including beyond the table.
		 * The table MTU is metadata and never changes the link MTU. */
		if (sqm_save(s) || SQM_TC("qdisc","add","dev",wan,"handle","ffff:",
		                          "stab","mtu","18","tsize","23","mpu","1","ingress")) {
			/* An exclusive add that lost a race did not create this ingress. */
			s->ingress=0;
			sqm_save(s);
			return -1;
		}
		if (index!=if_nametoindex(wan) || !sqm_ifb_up(s->ifb) ||
		    sqm_view(index,&v,1) || !v.owned_ingress || v.other_filter ||
		    sqm_filter(wan,0,1) || sqm_filter(wan,1,1)) return -1;
		s->ingress=2;
		if (sqm_save(s)) return -1;
	}
	if (keep_up && up!=s->up && sqm_class(wan,up,1)) return -1;
	if (keep_down && down!=s->down && sqm_class(SQM_IFB,down,1)) return -1;
	if (index!=if_nametoindex(wan) || sqm_view(index,&v,1) ||
	    (up && !sqm_ready(&v,mode,up)) ||
	    (down && (!sqm_ifb_up(s->ifb) || !sqm_redirecting(&v,s->ifb) ||
	              sqm_view(s->ifb,&mirror,1) || mirror.ingress || !sqm_ready(&mirror,mode,down)))) return -1;
	if (up==s->up && down==s->down) return 0;
	s->up=up;
	s->down=down;
	return sqm_save(s);
}

static int bt10_sqm_apply(const char *wan, unsigned up_kbit, unsigned down_kbit, unsigned mode)
{
	if (!sqm_rate_valid(up_kbit) || !sqm_rate_valid(down_kbit) ||
	    (mode!=SQM_HTB && mode!=SQM_CAKE) ||
	    ((up_kbit || down_kbit) && !sqm_device(wan))) return -1;
	struct sqm_state s;
	/* Let ip/tc hold this lock until exit, even if the worker dies first.
	 * A successor must never finish cleanup ahead of a pending mutation. */
	int ret=-1, fd=open(SQM_STATE ".lock",O_RDWR|O_CREAT|O_NOFOLLOW,0600);
	if (fd<0) return -1;
	if (!flock(fd,LOCK_EX|LOCK_NB) && !sqm_read(&s)) {
		ret=sqm_update(&s,(up_kbit || down_kbit) ? wan : NULL,up_kbit,down_kbit,mode);
		if (ret && !sqm_remove(&s,1,1)) sqm_save(&s);
	}
	close(fd);
	return ret;
}

static int bt10_sqm_stop(void)
{
	return bt10_sqm_apply(NULL,0,0,SQM_HTB);
}

static int sqm_counters(const char *wan, int download, unsigned long long *bytes,
                          unsigned long long *packets, unsigned long long *redirected)
{
	struct sqm_state s;
	struct sqm_view v;
	if (!sqm_device(wan) || sqm_read(&s) || strcmp(wan,s.wan) ||
	    s.index!=if_nametoindex(wan) || !(download ? s.down : s.up)) return -1;
	/* A live IFB without both redirects (or an administratively down
	 * IFB) cannot account for downloads. Tell the controller to unwind. */
	if (sqm_view(s.index,&v,1) || v.external || (s.down ?
	    !sqm_redirecting(&v,s.ifb) : v.ingress)) return -1;
	/* Compare WAN RX against the redirect actions, before the IFB drops
	 * packets to shape downloads. Congestion is not evidence of bypass. */
	if (download && redirected) {
		if (v.counted!=2) return -1;
		*redirected=v.redirected;
	}
	if (download && (!sqm_ifb_up(s.ifb) || sqm_view(s.ifb,&v,1) || v.ingress)) return -1;
	if (!v.valid || !sqm_ready(&v,s.mode,download ? s.down : s.up)) return -1;
	if (bytes) *bytes=v.bytes;
	if (packets) *packets=v.packets;
	return 0;
}

static inline int bt10_sqm_stats(const char *wan, int download, unsigned long long *bytes,
                                 unsigned long long *packets)
{
	return sqm_counters(wan,download,bytes,packets,NULL);
}

#endif
