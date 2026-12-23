/* Optional UDP diagnostics for physical members of active failover pairs.
 * These loopback sockets have exactly one destination. No client flow or
 * selector decision depends on receiving an NTP reply. */
#include <poll.h>
#include <openssl/rand.h>
#include <sys/socket.h>

static int health_udp_member(Json *out, const char *tag)
{
	for (int i=0;i<count(out);++i) {
		Json *members=get(json_object_array_get_idx(out,i),"outbounds");
		if (count(members)!=2) continue;
		for (int j=0;j<2;++j)
			if (!strcmp(tag,json_object_get_string(json_object_array_get_idx(members,j)))) return 1;
	}
	return 0;
}

static int health_udp_config(Json *root, Json *profile)
{
	Json *nodes=get(profile,"nodes"), *out=get(root,"outbounds");
	Json *route=get(root,"route"), *old=get(route,"rules"), *next=json_object_new_array();
	for (int i=0;i<count(nodes) && i<SB_NODE_LIMIT;++i) {
		Json *node=json_object_array_get_idx(nodes,i), *peer=get(node,"outbound");
		int id=number(node,"id"), port=SB_HEALTH_UDP_PORT+i;
		char line[32],tag[32];
		snprintf(line,sizeof(line),"line-%d",id);
		if (!word(str(peer,"type"),"vless hysteria2") || !supports_network(peer,"udp") ||
		    !health_udp_member(out,line)) continue;
		/* Leave the diagnostic disabled if another service owns this port. */
		struct sockaddr_in addr={.sin_family=AF_INET,.sin_port=htons(port),
		                         .sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
		int fd=socket(AF_INET,SOCK_DGRAM|SOCK_CLOEXEC,0);
		if (fd<0) continue;
		int busy=bind(fd,(struct sockaddr *)&addr,sizeof(addr));
		close(fd);
		if (busy) continue;
		snprintf(tag,sizeof(tag),"udp-test-%d",id);
		Json *in=parse("{\"type\":\"direct\",\"network\":\"udp\",\"listen\":\"127.0.0.1\","
		               "\"bind_interface\":\"lo\",\"override_address\":\"162.159.200.1\",\"override_port\":123}");
		json_object_object_add(in,"tag",json_object_new_string(tag));
		put_number(in,"listen_port",port);
		json_object_array_add(get(root,"inbounds"),in);
		Json *r=parse("{\"action\":\"route\"}");
		json_object_object_add(r,"inbound",json_object_new_string(tag));
		json_object_object_add(r,"outbound",json_object_new_string(line));
		json_object_array_add(next,r);
	}
	for (int i=0;i<count(old);++i)
		json_object_array_add(next,json_object_get(json_object_array_get_idx(old,i)));
	json_object_object_add(route,"rules",next);
	return 1;
}

/* RFC 5905 client mode. Use an unpredictable transmit nonce, not the
 * router's clock. Never set time or retain timestamps from the wire. */
static int health_udp_send(int port, unsigned char *nonce)
{
	unsigned char request[48]={0x23};
	if (RAND_bytes(nonce,8)!=1) return -1;
	memcpy(request+40,nonce,8);
	struct sockaddr_in addr={.sin_family=AF_INET,.sin_port=htons(port),
	                         .sin_addr.s_addr=htonl(INADDR_LOOPBACK)};
	int fd=socket(AF_INET,SOCK_DGRAM|SOCK_CLOEXEC,0);
	if (fd<0) return -1;
	if (!connect(fd,(struct sockaddr *)&addr,sizeof(addr)) &&
	    send(fd,request,sizeof(request),MSG_DONTWAIT)==sizeof(request)) return fd;
	close(fd);
	return -1;
}

static int health_udp_result(Json *history, int id)
{
	char name[32];
	snprintf(name,sizeof(name),"udp-test-%d",id);
	Json *item=get(history,name);
	return item ? number(item,"ok") : -1;
}

static long long health_udp_ms(void)
{
	struct timespec t;
	if (clock_gettime(CLOCK_MONOTONIC,&t)) return -1;
	return (long long)t.tv_sec*1000+t.tv_nsec/1000000;
}

static void health_udp_cycle(Json *config, Json *state, int now)
{
	Json *ins=get(config,"inbounds"), *history=get(state,"udp"), *paths=get(state,"paths");
	if (!history) {
		history=json_object_new_object();
		json_object_object_add(state,"udp",history);
	}
	int cursor=number(state,"udp_cursor"), total=count(ins), used=0;
	struct pollfd fds[2];
	unsigned char nonce[2][8];
	Json *items[2];
	if (cursor<0 || cursor>=total) cursor=0;
	for (int k=0;k<total && used<2;++k) {
		int i=(cursor+k)%total;
		Json *in=json_object_array_get_idx(ins,i);
		const char *tag=str(in,"tag");
		int port=number(in,"listen_port");
		if (strncmp(tag,"udp-test-",9) || port<SB_HEALTH_UDP_PORT ||
		    port>=SB_HEALTH_UDP_PORT+SB_NODE_LIMIT) continue;
		Json *item=get(history,tag);
		if (item && now-number(item,"checked")<120) continue;
		if (!item) {
			item=json_object_new_object();
			json_object_object_add(history,tag,item);
		}
		put_number(state,"udp_cursor",(i+1)%total);
		int fd=health_udp_send(port,nonce[used]);
		put_number(item,"checked",now);
		put_number(item,"ok",fd<0 ? -1 : 0);
		if (fd<0) continue;
		fds[used]=(struct pollfd){.fd=fd,.events=POLLIN};
		items[used++]=item;
	}
	long long start=health_udp_ms();
	int pending=used;
	while (pending && start>=0) {
		long long elapsed=health_udp_ms()-start;
		if (elapsed<0 || elapsed>=2000 || poll(fds,used,2000-(int)elapsed)<=0) break;
		for (int i=0;i<used;++i) if (fds[i].fd>=0 && fds[i].revents) {
			unsigned char reply[512];
			ssize_t n=recv(fds[i].fd,reply,sizeof(reply),MSG_DONTWAIT);
			if (n>=48 && (reply[0]&7)==4 && ((reply[0]>>3)&7)==4 &&
			    !memcmp(reply+24,nonce[i],8)) put_number(items[i],"ok",1);
			close(fds[i].fd);
			fds[i].fd=-1;
			--pending;
		}
	}
	for (int i=0;i<used;++i) if (fds[i].fd>=0) close(fds[i].fd);
	for (int i=0;i<count(paths);++i) {
		Json *row=json_object_array_get_idx(paths,i);
		put_number(row,"udp",health_udp_result(history,number(row,"id")));
		put_number(row,"spare_udp",health_udp_result(history,number(row,"backup")));
	}
}
