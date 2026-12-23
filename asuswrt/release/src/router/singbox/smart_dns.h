/* Private to config.c. AdGuard Home still filters and caches every ordinary
 * client request. Only its upstream socket can enter this local DNS route;
 * sing-box's own ordinary resolver stays on AdGuard Home, port 53. */
#define SB_SMART_MARK SB_RUNTIME "/smart-dns"

int sb_smart_dns(void)
{
	return access(SB_SMART_MARK,F_OK)==0;
}

/* Publish only on a real render, never while checking a draft. rc starts
 * AdGuard Home after verifying ownership of the selected listener. */
static int smart_dns_commit(Json *root)
{
	if (get(get(root,"dns"),"rules")) return dns_flag(SB_SMART_MARK);
	return !unlink(SB_SMART_MARK) || errno==ENOENT;
}

/* A legacy profile may only have boot addresses for the main pair.
 * A secondary transport resolving its own hostname through AGH would
 * recurse. Require both hops to have independently usable addresses. */
static int dns_pinned(Json *profile, int id)
{
	Json *node=find_node(profile,id);
	if (!node || entry_error(node) || !supports_network(get(node,"outbound"),"tcp")) return 0;
	Json *entries=json_object_new_object();
	if (!entries) return 0;
	int ok=pin_pair(profile,node,entries,0,0);
	json_object_put(entries);
	return ok;
}

struct smart_provider { const char *ip, *host, *path; };

/* Literal dial destinations eliminate bootstrap recursion. Preserve HTTPS
 * authority, SNI, and system certificate validation for every provider. */
static void smart_server(Json *servers, const char *tag, const char *out,
                         const struct smart_provider *provider)
{
	for (int i=0; i<count(servers); ++i)
		if (!strcmp(tag,str(json_object_array_get_idx(servers,i),"tag"))) return;
	Json *server=parse("{\"type\":\"https\",\"tls\":{\"enabled\":true}}");
	json_object_object_add(server,"tag",json_object_new_string(tag));
	json_object_object_add(server,"server",json_object_new_string(provider->ip));
	if (provider->path) json_object_object_add(server,"path",json_object_new_string(provider->path));
	json_object_object_add(get(server,"tls"),"server_name",json_object_new_string(provider->host));
	/* An explicit direct rule uses the native DNS transport's direct dialer.
	 * Do not require a direct application outbound or change business routes. */
	if (strcmp(out,"direct")) json_object_object_add(server,"detour",json_object_new_string(out));
	json_object_array_add(servers,server);
}

/* Accept NOERROR (including NODATA) or NXDOMAIN. The default international
 * group has two alternates. Only after its primary fails, race those two
 * on the same exit with their full timeout. A custom order stays serial. */
static void smart_path(Json *dns, Json *profile, int target, const char *field,
                       const char *name, int domestic, int low_latency)
{
	static const struct smart_provider standard[]={
		{"1.1.1.1","dns.cloudflare.com",NULL}, {"8.8.8.8","dns.google",NULL},
		{"208.67.222.222","doh.opendns.com",NULL}
	};
	static const struct smart_provider mainland[]={
		{"223.5.5.5","dns.alidns.com",NULL}, {"1.12.12.12","doh.pub",NULL}
	};
	Json *rules=get(dns,"rules");
	char out[32], tag[48];
	if (target>0 && !dns_pinned(profile,target)) target=-1;
	node_tag(out,sizeof(out),target,number(profile,"active"),0);
	int local=domestic && !target;
	Json *providers=get(get(get(profile,"routing"),"doh"),local ? "cn" : "global");
	/* A configured group replaces all defaults for this path. Never
	 * append public resolvers when the user's last provider fails. */
	int n=providers ? count(providers) : (local ? 2 : 3);
	int race=low_latency && !providers && n==3;
	for (int i=0; i<n; ++i) {
		snprintf(tag,sizeof(tag),"dns-%s-%d",local ? "cn" : out,i);
		if (providers) {
			Json *item=json_object_array_get_idx(providers,i);
			struct smart_provider custom={str(item,"ip"),str(item,"host"),doh_path(item)};
			smart_server(get(dns,"servers"),tag,out,&custom);
		} else smart_server(get(dns,"servers"),tag,out,(local ? mainland : standard)+i);
		Json *rule=parse("{\"inbound\":\"smart-dns\",\"remove_client_subnet\":true,\"timeout\":\"2s\"}");
		if (field) json_object_object_add(rule,field,json_object_new_string(name));
		int evaluate=i+1<n || race;
		json_object_object_add(rule,"action",json_object_new_string(evaluate ? "evaluate" : "route"));
		json_object_object_add(rule,"server",json_object_new_string(tag));
		if (race && i==2) json_object_object_add(rule,"speculative",json_object_new_boolean(1));
		json_object_array_add(rules,rule);
		if (evaluate) {
			for (int j=0; j<2; ++j) {
				Json *reply=parse("{\"match_response\":true,\"action\":\"respond\"}");
				json_object_object_add(reply,"response_rcode",json_object_new_string(j ? "NXDOMAIN" : "NOERROR"));
				if (race && i>0) json_object_object_add(reply,"race",json_object_new_boolean(1));
				json_object_array_add(rules,reply);
			}
		}
	}
	if (race) {
		/* Wait for both pending replies before failing. Keep this terminal
		 * scoped exactly like its queries; never fall through to another
		 * path or the local AdGuard resolver on a transport failure. */
		Json *fail=parse("{\"inbound\":\"smart-dns\",\"action\":\"predefined\",\"rcode\":\"SERVFAIL\"}");
		if (field) json_object_object_add(fail,field,json_object_new_string(name));
		json_object_array_add(rules,fail);
	}
}

static int smart_dns(Json *root, Json *profile, int low_latency)
{
	Json *policy=get(profile,"routing"), *custom=get(policy,"custom"), *geo=get(policy,"rules");
	int regional=json_object_get_boolean(get(policy,"enabled"));
	const char *mode=str(policy,"dns");
	Json *standard=get(get(policy,"doh"),"global");
	int proxy_only=!strcmp(mode,"proxy");
	if (!get(profile,"nodes") || !json_object_get_boolean(get(profile,"enabled")) ||
	    (proxy_only && !standard)) return 1;

	Json *dns=get(root,"dns");
	Json *rules=json_object_new_array();
	json_object_object_add(dns,"rules",rules);
	if (proxy_only || !strcmp(mode,"direct")) {
		smart_path(dns,profile,proxy_only ? -1 : 0,NULL,NULL,0,low_latency);
	} else {
		/* Addresses are unknown before lookup. Only explicit domain rules
		 * are eligible here, in exactly the same order as business rules. */
		for (int i=0; i<count(custom); ++i) {
			Json *item=json_object_array_get_idx(custom,i);
			const char *value=str(item,"value");
			if (!is_network(value))
				smart_path(dns,profile,number(item,"target"),"domain_suffix",value,0,low_latency);
		}
		int fallback=-1;
		if (regional) {
			int cn=-1, explicit_cn=0;
			for (int i=0; i<count(geo); ++i) {
				Json *item=json_object_array_get_idx(geo,i);
				const char *country=str(item,"country");
				int target=number(item,"target");
				char suffix[3]={tolower((unsigned char)country[0]),tolower((unsigned char)country[1]),0};
				/* Country codes are only a DNS hint. Never derive a
				 * business route or grant direct access to an IP here. */
				if (!strcmp(country,"GB")) strcpy(suffix,"uk");
				if (!strcmp(country,"CN")) {
					cn=target;
					explicit_cn=1;
				} else if (!target) {
					/* Generic ccTLDs such as .io or .co cannot safely
					 * authorize a DNS exception to the default proxy. */
					continue;
				}
				if (target) smart_path(dns,profile,target,"domain_suffix",suffix,0,low_latency);
			}
			if (number(policy,"fallback")>0) fallback=number(policy,"fallback");
			if (explicit_cn) {
				if (!cn) {
					/* A proxy-domain overlap wins over a direct CN
					 * allowlist, just as it does on mixed ingress. */
					smart_path(dns,profile,fallback,"rule_set",SB_PROXY_FEED,0,low_latency);
					smart_path(dns,profile,0,"domain_suffix","cn",1,low_latency);
				}
				smart_path(dns,profile,cn,"rule_set","dw-cn",1,low_latency);
			}
		}
		/* Keep the R32 stamped tunnel for global/default-only routing. A
		 * direct regional fallback is NOT an opt-in to disclose unknown names. */
		if (!count(rules) && fallback==-1 && !standard) {
			json_object_object_del(dns,"rules");
			return 1;
		}
		smart_path(dns,profile,fallback,NULL,NULL,0,low_latency);
	}

	Json *in=parse("{\"type\":\"direct\",\"tag\":\"smart-dns\",\"listen\":\"127.0.0.1\","
	               "\"bind_interface\":\"lo\",\"network\":\"tcp\"}");
	put_number(in,"listen_port",SB_SMART_DNS_PORT);
	json_object_array_add(get(root,"inbounds"),in);
	Json *route=get(root,"route"), *previous=get(route,"rules"), *next=json_object_new_array();
	json_object_array_add(next,parse("{\"inbound\":\"smart-dns\",\"action\":\"hijack-dns\"}"));
	for (int i=0; i<count(previous); ++i)
		json_object_array_add(next,json_object_get(json_object_array_get_idx(previous,i)));
	json_object_object_add(route,"rules",next);
	return 1;
}
