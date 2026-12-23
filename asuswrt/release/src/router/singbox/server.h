/* BT10 authenticated inbound servers. Included by config.c so the web and
 * PID 1 paths share validation, private-file handling and sing-box check. */
#include "server_keys.h"
#define SRV_FIELDS "name type scope port host enabled path sni"
#define SRV_SECRETS "uuid password private_key public_key short_id certificate key pin fingerprint"

static void srv_string(Json *o, const char *key, const char *value)
{
	json_object_object_add(o,key,json_object_new_string(value));
}

static void srv_flag(Json *o, const char *key, int value)
{
	json_object_object_add(o,key,json_object_new_boolean(value));
}

static int srv_on(Json *o)
{
	return json_object_get_boolean(get(o,"enabled"));
}

static int srv_wan(Json *o)
{
	return !strcmp(str(o,"scope"),"wan");
}

static int srv_lan_ip(const char *ip)
{
	struct in_addr addr;
	if (!ip || inet_pton(AF_INET,ip,&addr)!=1) return 0;
	unsigned first=ntohl(addr.s_addr)>>24;
	return first && first!=127 && first<224;
}

/* Only a bare DNS name or IPv4 address can be advertised. Neither one can
 * select a listen address, an interface, or an executable argument. */
static int srv_host(Json *o, const char *field, int dns_only)
{
	const char *v=str(o,field);
	struct in_addr addr;
	if (!text_ok(get(o,field),253) || !*v) return 0;
	if (inet_pton(AF_INET,v,&addr)==1) {
		unsigned n=ntohl(addr.s_addr);
		return !dns_only && n>>24 && n>>24!=127 && n>>24<224;
	}
	if (!strchr(v,'.') || !v[strspn(v,"0123456789.")]) return 0;
	for (const char *p=v; *p; ) {
		size_t n=strcspn(p,".");
		if (!n || n>63 || p[0]=='-' || p[n-1]=='-') return 0;
		for (size_t i=0;i<n;i++)
			if (!isalnum((unsigned char)p[i]) && p[i]!='-') return 0;
		p+=n;
		if (*p && !*++p) return 0;
	}
	return 1;
}

static int srv_options(Json *o)
{
	const char *type=str(o,"type");
	int port=number(o,"port");
	if (!text_ok(get(o,"type"),9) || !word(type,"reality ws hysteria2") ||
	    !text_ok(get(o,"scope"),3) || !word(str(o,"scope"),"lan wan") ||
	    !text_ok(get(o,"name"),64) || !*str(o,"name") ||
	    !json_object_is_type(get(o,"enabled"),json_type_boolean) ||
	    !integer(get(o,"port"),1024,65535) || port==17300 || port==SB_TRANSPARENT_PORT ||
	    !srv_host(o,"host",0)) return 0;
	if (!strcmp(type,"reality"))
		return !get(o,"path") && srv_host(o,"sni",1) &&
		       strcasecmp(str(o,"host"),str(o,"sni"));
	if (get(o,"sni")) return 0;
	if (!strcmp(type,"ws")) {
		const char *path=str(o,"path");
		return text_ok(get(o,"path"),128) && path[0]=='/' &&
		       strspn(path,"/0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-._~")==strlen(path);
	}
	return !get(o,"path");
}

static Json *srv_find(Json *profile, int id)
{
	Json *items=get(profile,"items");
	for (int i=0;i<count(items);i++) {
		Json *item=json_object_array_get_idx(items,i);
		if (number(item,"id")==id) return item;
	}
	return NULL;
}

static int srv_valid(Json *profile)
{
	Json *items=get(profile,"items");
	int revision=number(profile,"revision");
	if (!fields(profile,"revision generation items") || !integer(get(profile,"revision"),0,SB_MAX_ID) ||
	    !integer(get(profile,"generation"),0,revision) || count(items)<0 || count(items)>SB_SERVER_MAX)
		return 0;
	for (int i=0;i<count(items);i++) {
		Json *o=json_object_array_get_idx(items,i);
		if (!fields(o,"id " SRV_FIELDS " " SRV_SECRETS) ||
		    !integer(get(o,"id"),1,revision) || !srv_options(o) || !srv_material_ok(o) ||
		    srv_find(profile,number(o,"id"))!=o) return 0;
		for (int j=0;j<i;j++)
			if (number(json_object_array_get_idx(items,j),"port")==number(o,"port")) return 0;
	}
	return 1;
}

static Json *srv_read(void)
{
	Json *o=read_private_json(SB_SERVER_PROFILE);
	if (!o && access(SB_SERVER_PROFILE,F_OK) && errno==ENOENT)
		return parse("{\"revision\":0,\"generation\":0,\"items\":[]}");
	if (!srv_valid(o)) {
		if (o) json_object_put(o);
		return NULL;
	}
	return o;
}

static int srv_store(Json *profile)
{
	return srv_valid(profile) && strlen(encode(profile))<=PROFILE_MAX &&
	       private_dir(SB_DIR) && !replace(SB_SERVER_PROFILE,profile);
}

/* Only called for existing, validated LAN items. Don't rotate a password,
 * UUID or key just because the main bridge moved to a different subnet. */
static int srv_readdress(Json *o, const char *ip)
{
	return srv_lan_ip(ip) && srv_key_put(o,"host",ip) &&
	       (!strcmp(str(o,"type"),"reality") || srv_tls(o,1));
}

static void srv_plan(Json *profile, struct sb_server_plan *plan)
{
	memset(plan,0,sizeof(*plan));
	plan->revision=number(profile,"generation");
	Json *items=get(profile,"items");
	for (int i=0;i<count(items);i++) {
		Json *item=json_object_array_get_idx(items,i);
		if (!srv_on(item)) continue;
		struct sb_server_port *p=&plan->entries[plan->count++];
		p->id=number(item,"id");
		p->port=number(item,"port");
		p->wan=srv_wan(item);
		p->udp=!strcmp(str(item,"type"),"hysteria2");
		p->tcp=!p->udp;
	}
}

int sb_server_settings(struct sb_server_plan *plan)
{
	Json *p=srv_read();
	if (!p) return -1;
	srv_plan(p,plan);
	json_object_put(p);
	return 0;
}

static int srv_port_reserved(int port)
{
	Json *p=srv_read();
	if (!p) return 0;
	Json *items=get(p,"items");
	int found=0;
	for (int i=0;i<count(items);i++)
		if (number(json_object_array_get_idx(items,i),"port")==port) found=1;
	json_object_put(p);
	return found;
}

static void srv_add_ws(Json *o, Json *server)
{
	Json *ws=json_object_new_object();
	srv_string(ws,"type","ws");
	copy_key(ws,server,"path");
	json_object_object_add(o,"transport",ws);
}

/* Never share the private key, private PEM, or the router's management
 * certificate. The exported outbound contains only the client credential
 * and the public verification material for this specific server. */
static Json *srv_outbound(Json *server)
{
	Json *o=json_object_new_object(), *tls=json_object_new_object();
	const char *type=str(server,"type");
	int hy=!strcmp(type,"hysteria2");
	srv_string(o,"type",hy ? "hysteria2" : "vless");
	srv_string(o,"tag",str(server,"name"));
	srv_string(o,"server",str(server,"host"));
	put_number(o,"server_port",number(server,"port"));
	copy_key(o,server,hy ? "password" : "uuid");
	srv_flag(tls,"enabled",1);
	if (!strcmp(type,"reality")) {
		Json *r=json_object_new_object();
		srv_string(o,"flow","xtls-rprx-vision");
		srv_string(tls,"server_name",str(server,"sni"));
		json_object_object_add(tls,"utls",parse("{\"enabled\":true,\"fingerprint\":\"chrome\"}"));
		srv_flag(r,"enabled",1);
		copy_key(r,server,"public_key");
		copy_key(r,server,"short_id");
		json_object_object_add(tls,"reality",r);
	} else {
		Json *pins=json_object_new_array();
		json_object_array_add(pins,json_object_get(get(server,"pin")));
		json_object_object_add(tls,"certificate_public_key_sha256",pins);
		srv_string(tls,"server_name",str(server,"host"));
		Json *alpn=json_object_new_array();
		json_object_array_add(alpn,json_object_new_string(hy ? "h3" : "http/1.1"));
		json_object_object_add(tls,"alpn",alpn);
		if (!hy) {
			Json *headers=json_object_new_object();
			srv_string(headers,"Host",str(server,"host"));
			srv_add_ws(o,server);
			json_object_object_add(get(o,"transport"),"headers",headers);
		}
	}
	json_object_object_add(o,"tls",tls);
	return o;
}

static void srv_inbound(Json *root, Json *s, const char *ip, const char *iface)
{
	int hy=!strcmp(str(s,"type"),"hysteria2");
	Json *in=json_object_new_object(), *user=json_object_new_object();
	Json *users=json_object_new_array(), *tls=json_object_new_object();
	char tag[32];
	snprintf(tag,sizeof(tag),"server-%d",number(s,"id"));
	srv_string(in,"type",hy ? "hysteria2" : "vless");
	srv_string(in,"tag",tag);
	srv_string(in,"listen",ip);
	srv_string(in,"bind_interface",iface);
	put_number(in,"listen_port",number(s,"port"));
	srv_flag(tls,"enabled",1);
	srv_string(user,"name",tag);
	copy_key(user,s,hy ? "password" : "uuid");
	if (!strcmp(str(s,"type"),"reality")) {
		Json *r=json_object_new_object(), *hello=json_object_new_object();
		srv_string(user,"flow","xtls-rprx-vision");
		srv_string(tls,"server_name",str(s,"sni"));
		srv_flag(r,"enabled",1);
		copy_key(r,s,"private_key");
		copy_key(r,s,"short_id");
		srv_string(hello,"server",str(s,"sni"));
		put_number(hello,"server_port",443);
		srv_string(hello,"domain_resolver","adguard");
		json_object_object_add(r,"handshake",hello);
		json_object_object_add(tls,"reality",r);
	} else {
		copy_key(tls,s,"certificate");
		copy_key(tls,s,"key");
		if (!hy) srv_add_ws(in,s);
	}
	json_object_array_add(users,user);
	json_object_object_add(in,"users",users);
	json_object_object_add(in,"tls",tls);
	json_object_array_add(get(root,"inbounds"),in);
}

/* Authenticated clients have the router's reach to the LAN and Internet.
 * Keep loopback-only services local and send plain DNS to AdGuard Home. */
static Json *srv_base(void)
{
	Json *root=parse(base_config);
	json_object_object_add(root,"route",parse(
		"{\"default_domain_resolver\":\"adguard\",\"final\":\"home\",\"rules\":"
		"[{\"port\":53,\"action\":\"hijack-dns\"},{\"port\":853,\"action\":\"reject\"},"
		"{\"action\":\"resolve\",\"server\":\"adguard\",\"strategy\":\"prefer_ipv4\"},"
		"{\"ip_cidr\":[\"0.0.0.0/8\",\"127.0.0.0/8\",\"::/128\",\"::1/128\"],\"action\":\"reject\"}]}"));
	json_object_array_add(get(root,"outbounds"),parse("{\"type\":\"direct\",\"tag\":\"home\"}"));
	return root;
}

int sb_server_render(const struct sb_server_plan *plan, const char *lan_ip,
                     const char *wan_ip, const char *wan_if)
{
	struct sb_server_plan current;
	Json *profile=srv_read(), *root=srv_base();
	int result=-1, lock=-1, changed=0;
	if (!profile || !plan || plan->count<1 || plan->count>SB_SERVER_MAX) goto done;
	/* Only serialize with CGI writes when the LAN endpoint actually
	 * changed. Re-read under the lock so a concurrent save cannot be lost. */
	for (int i=0;i<plan->count;i++) {
		const struct sb_server_port *e=&plan->entries[i];
		if (e->wan) continue;
		if (!srv_lan_ip(lan_ip)) goto done;
		if (!strcmp(str(srv_find(profile,e->id),"host"),lan_ip)) continue;
		if (!private_dir(SB_RUNTIME) || (lock=open(SB_RUNTIME "/lock",
		    O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600))<0 || flock(lock,LOCK_EX|LOCK_NB)) goto done;
		json_object_put(profile);
		profile=srv_read();
		if (!profile) goto done;
		break;
	}
	srv_plan(profile,&current);
	if (memcmp(plan,&current,sizeof(current))) goto done;
	for (int i=0;i<current.count;i++) {
		struct sb_server_port *e=&current.entries[i];
		const char *ip=e->wan ? wan_ip : lan_ip;
		const char *iface=e->wan ? wan_if : "br0";
		struct in_addr addr;
		if (e->wan && (!wan_ip || !*wan_ip)) continue;
		if (!ip || !iface || !*iface || strlen(iface)>15 ||
		    strspn(iface,"0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-_.")!=strlen(iface) ||
		    inet_pton(AF_INET,ip,&addr)!=1 || !(ntohl(addr.s_addr)>>24) ||
		    ntohl(addr.s_addr)>>24==127 || ntohl(addr.s_addr)>>24>=224) goto done;
		Json *entry=srv_find(profile,e->id);
		if (!e->wan && strcmp(ip,str(entry,"host"))) {
			if (lock<0 || !srv_readdress(entry,ip)) goto done;
			changed=1;
		}
		srv_inbound(root,entry,ip,iface);
	}
	if (changed && !srv_store(profile)) goto done;
	if (count(get(root,"inbounds")) && private_dir(SB_RUNTIME) && private_dir(SB_SERVER_DIR))
		result=replace(SB_SERVER_CONFIG,root);
done:
	if (lock>=0) close(lock);
	if (profile) json_object_put(profile);
	json_object_put(root);
	return result;
}

static Json *srv_status(const char *ip)
{
	Json *profile=srv_read(), *out=json_object_new_object(), *list=json_object_new_array();
	Json *items=get(profile,"items");
	struct sb_server_live live={0};
	int fd=open(SB_SERVER_STATE,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
	int running=fd>=0 && read(fd,&live,sizeof(live))==sizeof(live) && sb_process(live.pid,SB_SERVER_CONFIG);
	int active=0, failed=!access(SB_SERVER_FAILED,F_OK);
	if (fd>=0) close(fd);
	for (int i=0;i<count(items);i++) {
		Json *entry=json_object_array_get_idx(items,i), *pub=json_object_new_object();
		json_object_object_foreach(entry,k,v) {
			if (word(k,"id " SRV_FIELDS)) json_object_object_add(pub,k,json_object_get(v));
		}
		/* Status polling is read-only, even for a disabled LAN entry. */
		if (!srv_wan(entry)) srv_string(pub,"host",srv_lan_ip(ip) ? ip : "");
		if (srv_on(entry)) active++;
		json_object_array_add(list,pub);
	}
	json_object_object_add(out,"items",list);
	put_number(out,"revision",number(profile,"revision"));
	srv_flag(out,"unreadable",!profile);
	srv_flag(out,"running",running);
	srv_flag(out,"failed",failed);
	srv_flag(out,"wan_ready",running && !failed && live.wan_ready);
	srv_flag(out,"applied",profile && !failed &&
	         (active ? running && live.revision==number(profile,"generation") : !running));
	if (profile) json_object_put(profile);
	return out;
}

static int srv_conflicts(Json *items, int id, int port, int http, int https)
{
	if (port==http || port==https) return 1;
	for (int i=0;i<count(items);i++) {
		Json *o=json_object_array_get_idx(items,i);
		if (number(o,"id")!=id && number(o,"port")==port) return 1;
	}
	Json *client=read_profile();
	int conflict=client && (mode_of(client)&SB_MIXED) && number(client,"port")==port;
	if (client) json_object_put(client);
	return conflict;
}

/* Only edit the in-memory profile under the CGI lock. Validate the new
 * listeners together, then let srv_request commit and notify rc once. */
static const char *srv_toggle_items(Json *items, const unsigned char *selected, Json *p,
                                    const char *ip, int http, int https, int *affected)
{
	int enable=srv_on(p);
	for (int i=0;i<count(items);i++) {
		Json *o=json_object_array_get_idx(items,i);
		if (!selected[i]) continue;
		if (enable && srv_wan(o) && !json_object_get_boolean(get(p,"confirm_wan")))
			return "Confirm WAN access";
		if (srv_on(o)==enable) continue;
		if (enable && srv_conflicts(items,number(o,"id"),number(o,"port"),http,https))
			return "Server port already in use";
		if (enable && !srv_wan(o)) {
			if (!srv_lan_ip(ip)) return "LAN address unavailable";
			if (strcmp(str(o,"host"),ip) && !srv_readdress(o,ip))
				return "Server key generation failed";
		}
		srv_flag(o,"enabled",enable);
		*affected=1;
	}
	if (enable && *affected) {
		Json *root=srv_base();
		for (int i=0;i<count(items);i++)
			if (selected[i]) srv_inbound(root,json_object_array_get_idx(items,i),ip,"br0");
		if (!check_config(root)) return "Server configuration check failed";
	}
	return NULL;
}

static Json *srv_request(Json *p, const char *ip, int http, int https, int *notify, const char **err)
{
	const char *action=str(p,"action");
	int save=!strcmp(action,"srv_save"), toggle=word(action,"srv_toggle srv_toggle_many");
	int stop=!strcmp(action,"srv_stop"), reset=!strcmp(action,"srv_reset");
	int del=word(action,"srv_delete srv_delete_many"), id=number(p,"id");
	int many=word(action,"srv_delete_many srv_toggle_many");
	Json *profile=NULL, *out=NULL, *edit=get(p,"server");
	*err="Invalid server request";
	if (!(save || toggle || stop || reset || del || !strcmp(action,"srv_share")) ||
	    !fields(p,save ? "action srv_revision id server confirm_wan" :
	              toggle && many ? "action srv_revision ids enabled confirm_wan" :
	              toggle ? "action srv_revision id enabled confirm_wan" :
	              many ? "action srv_revision ids" :
	              stop ? "action srv_revision" : "action srv_revision id") ||
	    (!stop && !many && !integer(get(p,"id"),save ? 0 : 1,SB_MAX_ID)) ||
	    (toggle && !json_object_is_type(get(p,"enabled"),json_type_boolean)) ||
	    (get(p,"confirm_wan") && !json_object_is_type(get(p,"confirm_wan"),json_type_boolean)))
		return NULL;
	profile=srv_read();
	if (!profile) {
		if (stop) *notify=-2;
		*err="Server profile unreadable";
		return NULL;
	}
	int rev=number(profile,"revision");
	if (!integer(get(p,"srv_revision"),rev,rev)) {
		*err="Server changed, reload first";
		goto done;
	}
	Json *items=get(profile,"items"), *old=srv_find(profile,id);
	if (id && !old) { *err="Server not found"; goto done; }
	if (!strcmp(action,"srv_share")) {
		if (!srv_wan(old)) {
			if (!srv_lan_ip(ip)) { *err="LAN address unavailable"; goto done; }
			if (strcmp(str(old,"host"),ip)) {
				/* Wait for the watchdog to replace an old live listener.
				 * Offline entries can refresh their leaf under the CGI lock. */
				if (srv_on(old) && !access(SB_SERVER_STATE,F_OK)) {
					*err="LAN address unavailable";
					goto done;
				}
				if (!srv_readdress(old,ip) || !srv_store(profile)) {
					*err="Could not save server settings";
					goto done;
				}
			}
		}
		out=json_object_new_object();
		put_number(out,"id",id);
		json_object_object_add(out,"node",srv_outbound(old));
		srv_string(out,"fingerprint",str(old,"fingerprint"));
		/* Official Hysteria clients also require a trusted leaf. Only expose
		 * the validated public certificate in this explicit share response. */
		if (strcmp(str(old,"type"),"reality"))
			srv_string(out,"public_certificate",str(old,"certificate"));
		*err=NULL;
		goto done;
	}
	if (rev>=SB_MAX_ID) goto done;
	int affected=stop;
	if (stop) {
		for (int i=0;i<count(items);i++)
			srv_flag(json_object_array_get_idx(items,i),"enabled",0);
	} else if (del || toggle) {
		unsigned char selected[SB_SERVER_MAX];
		if (!select_items(items,p,selected,SB_SERVER_MAX)) goto done;
		if (del) {
			for (int i=0;i<count(items);i++)
				if (selected[i] && srv_on(json_object_array_get_idx(items,i))) affected=1;
			remove_items(profile,"items",selected);
		} else {
			*err=srv_toggle_items(items,selected,p,ip,http,https,&affected);
			if (*err) goto done;
			if (!affected) goto success;
		}
	} else {
		if (save) {
			*err="Invalid server settings";
			if (!fields(edit,SRV_FIELDS)) goto done;
			if (!strcmp(str(edit,"scope"),"lan")) {
				/* Accept an old UI's IPv4 snapshot, never use it as an endpoint. */
				if (get(edit,"host") && (!text_ok(get(edit,"host"),15) ||
				    !srv_lan_ip(str(edit,"host")))) goto done;
				if (!srv_lan_ip(ip)) { *err="LAN address unavailable"; goto done; }
				srv_string(edit,"host",ip);
			}
			if (!srv_options(edit)) goto done;
		}
		if (!id && count(items)>=SB_SERVER_MAX) { *err="Server limit reached"; goto done; }
		Json *o=save ? edit : old;
		affected=srv_on(old) || srv_on(o);
		if (!reset && srv_on(o) && srv_wan(o) && !json_object_get_boolean(get(p,"confirm_wan"))) {
			*err="Confirm WAN access";
			goto done;
		}
		if ((save || srv_on(o)) && srv_conflicts(items,id,number(o,"port"),http,https)) {
			*err="Server port already in use";
			goto done;
		}
		if (!id) id=rev+1;
		if (save) put_number(o,"id",id);
		if (!srv_wan(o) && !srv_lan_ip(ip)) {
			*err="LAN address unavailable";
			goto done;
		}
		if (reset && !srv_wan(o)) srv_string(o,"host",ip);
		if (reset || !old || strcmp(str(old,"type"),str(o,"type")) ||
		    srv_wan(old)!=srv_wan(o) || (srv_wan(o) && strcmp(str(old,"host"),str(o,"host")))) {
			if (!srv_generate(o)) { *err="Server key generation failed"; goto done; }
		} else {
			if (save) {
				json_object_object_foreach(old,k,v) {
					if (word(k,SRV_SECRETS)) json_object_object_add(o,k,json_object_get(v));
				}
			}
			if (!srv_wan(o) && strcmp(str(old,"host"),ip) &&
			    !srv_readdress(o,ip)) {
				*err="Server key generation failed";
				goto done;
			}
		}
		Json *root=srv_base();
		srv_inbound(root,o,ip,"br0");
		if (!check_config(root)) { *err="Server configuration check failed"; goto done; }
		if (save) {
			int index=0;
			while (index<count(items) && json_object_array_get_idx(items,index)!=old) index++;
			json_object_array_put_idx(items,index,json_object_get(o));
		}
	}
	put_number(profile,"revision",++rev);
	if (affected) put_number(profile,"generation",rev);
	if (!srv_store(profile)) {
		*err="Could not save server settings";
		goto done;
	}
	if (affected) {
		struct sb_server_plan plan;
		srv_plan(profile,&plan);
		*notify=plan.count ? 2 : -2;
	}
success:
	out=json_object_new_object();
	put_number(out,"id",id);
	put_number(out,"srv_revision",rev);
	*err=NULL;
done:
	json_object_put(profile);
	return out;
}
