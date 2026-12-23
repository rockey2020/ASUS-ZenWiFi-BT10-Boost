/* Runtime-only failover. Choice is per exit, independent of its relay.
 * Only loopback can reach the controller. A fresh per-launch capability is
 * kept in the private runtime config, never in arguments, JFFS or status. */
#include <poll.h>
#include <openssl/rand.h>
#include <sys/socket.h>
#include "health_udp.h"
#define HEALTH_STATE SB_RUNTIME "/health.json"
#define HEALTH_LOCK SB_RUNTIME "/health.lock"
#define HEALTH_PERIOD 15
#define HEALTH_FAILURES 3
#define HEALTH_RESTORE 60

static int health_config(Json *root, Json *p)
{
	Json *nodes=get(p,"nodes"), *out=get(root,"outbounds");
	int active=number(p,"active"), spares[SB_NODE_LIMIT]={0}, any=0;
	if (!nodes || !json_object_get_boolean(get(p,"enabled"))) return 1;
	for (int i=0;i<count(nodes);++i) {
		int id=number(json_object_array_get_idx(nodes,i),"id");
		int spare=backup_for(p,id);
		if (spare && eligible_pair(find_node(p,id),find_node(p,spare)) &&
		    dns_pinned(p,spare) && dns_pinned(p,id)) {
			spares[i]=spare;
			any=1;
		}
	}
	if (!any) return 1;
	for (int i=0;i<count(nodes);++i) {
		int id=number(json_object_array_get_idx(nodes,i),"id");
		char tag[32], physical[32], backup[32];
		node_tag(tag,sizeof(tag),id,active,0);
		snprintf(physical,sizeof(physical),"line-%d",id);
		for (int j=0;j<count(out);++j) {
			Json *pair=json_object_array_get_idx(out,j);
			if (strcmp(str(pair,"tag"),tag)) continue;
			json_object_object_add(pair,"tag",json_object_new_string(physical));
			if (!scheduled(p,id)) break;
			Json *group=parse("{\"type\":\"selector\",\"interrupt_exist_connections\":false}");
			Json *members=json_object_new_array();
			json_object_object_add(group,"tag",json_object_new_string(tag));
			json_object_array_add(members,json_object_new_string(physical));
			if (spares[i]) {
				snprintf(backup,sizeof(backup),"line-%d",spares[i]);
				json_object_array_add(members,json_object_new_string(backup));
			}
			json_object_object_add(group,"outbounds",members);
			json_object_array_add(out,group);
			break;
		}
	}
	unsigned char random[24];
	char key[49],addr[32];
	if (RAND_bytes(random,sizeof(random))!=1) return 0;
	for (size_t i=0;i<sizeof(random);++i) snprintf(key+2*i,3,"%02x",random[i]);
	snprintf(addr,sizeof(addr),"127.0.0.1:%d",SB_HEALTH_PORT);
	Json *exp=json_object_new_object(), *api=json_object_new_object();
	json_object_object_add(root,"experimental",exp);
	json_object_object_add(exp,"clash_api",api);
	json_object_object_add(api,"external_controller",json_object_new_string(addr));
	json_object_object_add(api,"secret",json_object_new_string(key));
	return health_udp_config(root,p);
}

static int health_time(void)
{
	struct timespec t;
	return clock_gettime(CLOCK_MONOTONIC,&t) ? 0 : (int)t.tv_sec;
}

/* The URL tests run inside the core on the physical outbound (including
 * its relay). A controller error doesn't count as a failed Internet path. */
static int health_http(const char *secret,const char *tag,int alternate,const char *choice)
{
	char request[640], path[192],body[64]={0};
	if (choice) {
		snprintf(path,sizeof(path),"/proxies/%s",tag);
		snprintf(body,sizeof(body),"{\"name\":\"%s\"}",choice);
	} else {
		snprintf(path,sizeof(path),"/proxies/%s/delay?timeout=5000&url=https://%s",tag,
		         alternate ? "www.gstatic.com/generate_204" : "cp.cloudflare.com/generate_204");
	}
	int n=snprintf(request,sizeof(request),"%s %s HTTP/1.1\r\nHost: 127.0.0.1\r\n"
		"Authorization: Bearer %s\r\nContent-Type: application/json\r\n"
		"Content-Length: %zu\r\nConnection: close\r\n\r\n%s",
		choice?"PUT":"GET",path,secret,strlen(body),body);
	if (n<=0 || n>=(int)sizeof(request)) return -1;
	struct sockaddr_in addr={.sin_family=AF_INET,.sin_port=htons(SB_HEALTH_PORT),
	                         .sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
	int fd=socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC,0);
	if (fd<0) return -1;
	struct timeval tv={.tv_sec=1};
	setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&tv,sizeof(tv));
	setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&tv,sizeof(tv));
	if (connect(fd,(struct sockaddr *)&addr,sizeof(addr)) || send(fd,request,n,MSG_NOSIGNAL)!=n) {
		close(fd);
		return -1;
	}
	return fd;
}

static int health_reply(int fd)
{
	char buf[13]={0};
	ssize_t n=recv(fd,buf,12,MSG_WAITALL);
	close(fd);
	if (n!=12 || strncmp(buf,"HTTP/1.",7)) return -1;
	int status=atoi(buf+9);
	if (status==200 || status==204) return 1;
	return status==504 || status==503 ? 0 : -1;
}

static int health_decide(Json *state,int up,int spare_up,int now)
{
	if (up<0) return number(state,"using");
	int failed=up ? 0 : number(state,"failures")+1;
	if (failed>HEALTH_FAILURES) failed=HEALTH_FAILURES;
	put_number(state,"failures",failed);
	int recovered=number(state,"recovered");
	if (!up) recovered=0;
	else if (!recovered) recovered=now;
	put_number(state,"recovered",recovered);
	if (!number(state,"using")) return failed>=HEALTH_FAILURES && spare_up==1;
	if (up && (spare_up==0 || now-recovered>=HEALTH_RESTORE)) return 0;
	return 1;
}

static Json *health_find(Json *state, int id)
{
	for (int i=0;i<count(state);++i) {
		Json *row=json_object_array_get_idx(state,i);
		if (number(row,"id")==id) return row;
	}
	return NULL;
}

static int health_line(Json *members, int idx)
{
	if (idx>=count(members)) return 0;
	const char *tag=json_object_get_string(json_object_array_get_idx(members,idx));
	return tag && !strncmp(tag,"line-",5) ? atoi(tag+5) : 0;
}

/* The stamped DoH tunnels, including the optional safe-browsing service,
 * use the primary. Other groups carry DNS only through explicit detours.
 * Restarting AGH for an unrelated selector discards every cached answer. */
static int health_dns_exit(Json *config, const char *tag)
{
	if (!strcmp(tag,"proxy")) return 1;
	Json *servers=get(get(config,"dns"),"servers");
	for (int i=0;i<count(servers);++i)
		if (!strcmp(tag,str(json_object_array_get_idx(servers,i),"detour"))) return 1;
	return 0;
}

struct health_pair {
	Json *group, *row;
	int probe[2];
};

static void health_select(Json *config, Json *state, struct health_pair *pair, const int *results, int now)
{
	Json *row=pair->row;
	int up=results[pair->probe[0]], spare=results[pair->probe[1]];
	int use=health_decide(row,up,spare,now);
	put_number(row,"available",up);
	put_number(row,"spare_available",spare);
	/* PUT of an unchanged choice is a no-op in Selector. Reconcile after
	 * interruption between a successful switch and the state rename. */
	if (use!=number(row,"using") || !number(state,"checked") || now-number(row,"confirmed")>=120) {
		const char *secret=str(get(get(config,"experimental"),"clash_api"),"secret");
		const char *tag=str(pair->group,"tag");
		const char *target=json_object_get_string(json_object_array_get_idx(get(pair->group,"outbounds"),use));
		int fd=health_http(secret,tag,0,target);
		if (fd>=0 && health_reply(fd)==1) {
			if (number(row,"using")!=use && health_dns_exit(config,tag))
				dns_flag(SB_RUNTIME "/dns-refresh");
			put_number(row,"using",use);
			put_number(row,"confirmed",now);
		}
	}
}

static int health_cycle(void)
{
	struct stat initial,latest;
	if (stat(SB_CONFIG,&initial)) return 0;
	Json *config=read_private_json(SB_CONFIG);
	const char *secret=str(get(get(config,"experimental"),"clash_api"),"secret");
	if (strlen(secret)!=48) { if(config) json_object_put(config); return 0; }
	Json *out=get(config,"outbounds"), *state=read_private_json(HEALTH_STATE);
	int now=health_time(), session=(int)initial.st_ino;
	if (!state || number(state,"session")!=session) {
		if (state) json_object_put(state);
		state=json_object_new_object();
		put_number(state,"session",session);
		json_object_object_add(state,"paths",json_object_new_array());
	}
	Json *paths=get(state,"paths");
	struct pollfd fds[SB_NODE_LIMIT];
	struct health_pair pairs[SB_NODE_LIMIT];
	int ids[SB_NODE_LIMIT],results[SB_NODE_LIMIT],n=0,total=0;
	for (int i=0;i<count(out) && total<SB_NODE_LIMIT;++i) {
		Json *group=json_object_array_get_idx(out,i), *members=get(group,"outbounds");
		if (count(members)!=2) continue;
		int id=health_line(members,0), backup=health_line(members,1);
		if (!id || !backup) continue;
		struct health_pair *pair=&pairs[total];
		int j;
		for (j=0;j<2;++j) {
			int line=j ? backup : id, k=0;
			while (k<n && ids[k]!=line) ++k;
			if (k==SB_NODE_LIMIT) break;
			pair->probe[j]=k;
			if (k<n) continue;
			ids[n]=line;
			results[n]=-1;
			fds[n].events=POLLIN;
			fds[n].fd=health_http(secret,json_object_get_string(json_object_array_get_idx(members,j)),
			                      number(state,"alternate"),NULL);
			++n;
		}
		if (j!=2) continue;
		pair->group=group;
		pair->row=health_find(paths,id);
		if (!pair->row) {
			pair->row=json_object_new_object();
			put_number(pair->row,"id",id);
			put_number(pair->row,"backup",backup);
			json_object_array_add(paths,pair->row);
		}
		++total;
	}
	put_number(state,"alternate",!number(state,"alternate"));
	int deadline=now+7;
	for (;;) {
		/* Resolve each pair exactly once as soon as both results are known.
		 * A stalled unrelated line must not delay DNS or application failover.
		 * A controller timeout stays inconclusive, never a failed path. */
		int expired=health_time()>=deadline, waiting=0;
		for (int i=0;i<total;++i) {
			struct health_pair *pair=pairs+i;
			if (!pair->group) continue;
			if (!expired && (fds[pair->probe[0]].fd>=0 || fds[pair->probe[1]].fd>=0)) {
				waiting=1;
				continue;
			}
			health_select(config,state,pair,results,now);
			pair->group=NULL;
		}
		if (!waiting) break;
		if (poll(fds,n,1000)<0) {
			if (errno!=EINTR) deadline=0;
			continue;
		}
		for (int i=0;i<n;++i) if (fds[i].fd>=0 && fds[i].revents) {
			results[i]=health_reply(fds[i].fd);
			fds[i].fd=-1;
		}
	}
	for (int i=0;i<n;++i) if (fds[i].fd>=0) close(fds[i].fd);
	health_udp_cycle(config,state,now);
	put_number(state,"checked",now);
	int ok=!stat(SB_CONFIG,&latest) && initial.st_ino==latest.st_ino && !replace(HEALTH_STATE,state);
	json_object_put(state);
	json_object_put(config);
	return ok;
}

#define HEALTH_ENABLED SB_RUNTIME "/monitor"
#define HEALTH_CURSOR SB_RUNTIME "/peers-cursor"

static void health_arm(Json *profile, Json *config)
{
	int missing=0;
	unlink(HEALTH_STATE);
	Json *nodes=get(profile,"nodes");
	for (int i=0;i<count(nodes);++i) {
		Json *peer=json_object_array_get_idx(nodes,i);
		int id=number(peer,"id");
		if ((scheduled(profile,id) || is_spare(profile,id)) && !entry_error(peer) &&
		    supports_network(get(peer,"outbound"),"tcp") && !dns_pinned(profile,id)) missing=1;
	}
	if (missing) dns_flag(SB_WARM_NEEDED);
	else { unlink(SB_WARM_NEEDED); unlink(HEALTH_CURSOR); }
	if (get(config,"experimental")) dns_flag(HEALTH_ENABLED);
	else unlink(HEALTH_ENABLED);
}

static void health_warm(void)
{
	Json *p=read_profile();
	if (!p) return;
	Json *nodes=get(p,"nodes");
	int total=count(nodes), active=number(p,"active");
	if (!json_object_get_boolean(get(p,"enabled")) || !total) goto done;
	warm_entries(p);
	Json *entry=get(p,"entry");
	if (!entry) {
		entry=json_object_new_object();
		if (!entry) goto done;
		json_object_object_add(p,"entry",entry);
	}
	if (!json_object_is_type(entry,json_type_object)) goto done;
	Json *cursor=read_private_json(HEALTH_CURSOR);
	int first=number(cursor,"next");
	if (first<0 || first>=total) first=0;
	if (cursor) json_object_put(cursor);
	int start=health_time();
	for (int i=0;i<total && health_time()-start<3;++i) {
		int pos=(first+i)%total;
		Json *peer=json_object_array_get_idx(nodes,pos);
		int id=number(peer,"id");
		if (id==active || (!scheduled(p,id) && !is_spare(p,id)) || entry_error(peer) ||
		    !supports_network(get(peer,"outbound"),"tcp") || dns_pinned(p,id)) continue;
		/* Advance before calling the resolver. Even a timeout longer than the
		 * worker's lifetime must not starve the remaining standby addresses. */
		cursor=json_object_new_object();
		if (!cursor) break;
		put_number(cursor,"next",(pos+1)%total);
		replace(HEALTH_CURSOR,cursor);
		json_object_put(cursor);
		int old=json_object_object_length(entry);
		pin_pair(p,peer,entry,1,0);
		if (json_object_object_length(entry)>old) {
			Json *cache=json_object_new_object();
			if (!cache) break;
			copy_key(cache,p,"generation");
			copy_key(cache,p,"entry");
			if (!replace(SB_WARM,cache)) dns_flag(SB_RUNTIME "/reload");
			json_object_put(cache);
		}
	}
done:
	json_object_put(p);
}

void sb_health_schedule(void)
{
	static int next, retry;
	int now=health_time();
	if (now<next) return;
	next=now+HEALTH_PERIOD;
	int monitor=!access(HEALTH_ENABLED,F_OK);
	int warm=now>=retry && !access(SB_WARM_NEEDED,F_OK);
	if (!monitor && !warm) return;
	if (warm) retry=now+180;
	int fd=open(HEALTH_LOCK,O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
	if (fd<0) return;
	if (!flock(fd,LOCK_EX|LOCK_NB) && fork()==0) {
		if (dup2(fd,3)<0) _exit(1);
		for (int i=4;i<1024;++i) close(i);
		signal(SIGALRM,SIG_DFL);
		signal(SIGPIPE,SIG_IGN);
		sigset_t empty;
		sigemptyset(&empty);
		sigprocmask(SIG_SETMASK,&empty,NULL);
		alarm(13);
		int ok=!monitor || health_cycle();
		if (warm) health_warm();
		_exit(ok?0:1);
	}
	close(fd);
}

static void health_status(Json *response)
{
	struct stat st;
	Json *state=read_private_json(HEALTH_STATE);
	if (!state) return;
	if (!stat(SB_CONFIG,&st) && number(state,"session")==(int)st.st_ino &&
	    health_time()-number(state,"checked")<90)
		copy_key(response,state,"paths");
	json_object_put(state);
}
