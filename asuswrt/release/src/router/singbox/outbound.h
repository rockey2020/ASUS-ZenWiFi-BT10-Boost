/* Typed, path-free subset of the sing-box 1.14 client options. Keep this
 * independent of the R20 on-disk reader: old catalogs must survive upgrades. */

static int opt_int(Json *o, const char *k, int lo, int hi)
{
	return !get(o,k) || integer(get(o,k),lo,hi);
}

static int opt_bool(Json *o, const char *k)
{
	return !get(o,k) || json_object_is_type(get(o,k),json_type_boolean);
}

static int opt_text(Json *o, const char *k, unsigned limit)
{
	return !get(o,k) || text_ok(get(o,k),limit);
}

static int opt_enum(Json *o, const char *k, const char *allowed)
{
	return !get(o,k) || (text_ok(get(o,k),64) && word(str(o,k),allowed));
}

/* Strict decimal parsing independent of the process locale, including
 * overflow checks on the router's 32-bit userspace. */
static int decimal_part(const char **s, int limit)
{
	int value = 0;
	if (!isdigit((unsigned char)**s)) return -1;
	do {
		int digit = **s-'0';
		if (value > (limit-digit)/10) return -1;
		value = value*10 + digit;
		++*s;
	} while (isdigit((unsigned char)**s));
	return value;
}

static int64_t duration_ms(Json *o, const char *k, int64_t fallback)
{
	if (!get(o,k)) return fallback;
	if (!text_ok(get(o,k),32)) return -1;
	const char *s = str(o,k);
	int64_t value = decimal_part(&s,2147483647);
	if (value<=0 || *str(o,k)=='0') return -1;
	if (!strcmp(s,"ms")) return value;
	if (!strcmp(s,"s")) return value*1000;
	if (!strcmp(s,"m") && value<=153722867) return value*60000;
	if (!strcmp(s,"h") && value<=2562047) return value*3600000;
	return -1;
}

static int bounded_list(Json *v, int limit)
{
	return json_object_is_type(v,json_type_array) &&
	       json_object_array_length(v)>0 && (int)json_object_array_length(v)<=limit;
}

static int text_list(Json *v, int limit, unsigned width, int allow_empty)
{
	if (!bounded_list(v,limit)) return 0;
	for (int i=0; i<(int)json_object_array_length(v); ++i) {
		Json *item=json_object_array_get_idx(v,i);
		if (!text_ok(item,width) || (!allow_empty && !json_object_get_string_len(item))) return 0;
	}
	return 1;
}

static int valid_identifiers(Json *list, int limit, unsigned width)
{
	if (!list) return 1;
	if (!text_list(list,limit,width,0)) return 0;
	for (int i=0; i<(int)json_object_array_length(list); ++i) {
		const char *value=json_object_get_string(json_object_array_get_idx(list,i));
		for (const unsigned char *s=(const unsigned char *)value; *s; ++s)
			if (*s<33 || *s>126 || *s==',') return 0;
		for (int j=0; j<i; ++j)
			if (!strcmp(value,json_object_get_string(json_object_array_get_idx(list,j)))) return 0;
	}
	return 1;
}

static int outbound_tls(Json *tls, int quic)
{
	if (!tls) return !quic;
	Json *utls=get(tls,"utls"), *reality=get(tls,"reality");
	Json *pins=get(tls,"certificate_public_key_sha256");
	const char *versions="1.0 1.1 1.2 1.3";
	if (!fields(tls,"enabled server_name disable_sni alpn min_version max_version handshake_timeout "
	                "cipher_suites curve_preferences utls reality certificate_public_key_sha256") ||
	    !json_object_is_type(get(tls,"enabled"),json_type_boolean)) return 0;
	if (!json_object_get_boolean(get(tls,"enabled"))) return !quic && fields(tls,"enabled");
	if ((get(tls,"server_name") && (!text_ok(get(tls,"server_name"),253) || !host(str(tls,"server_name")))) ||
	    !opt_bool(tls,"disable_sni") || !valid_identifiers(get(tls,"alpn"),32,255) ||
	    !opt_enum(tls,"min_version",versions) || !opt_enum(tls,"max_version",versions) ||
	    (get(tls,"max_version") && strcmp(str(tls,"min_version"),str(tls,"max_version"))>0) ||
	    duration_ms(tls,"handshake_timeout",1)<1 ||
	    !valid_identifiers(get(tls,"cipher_suites"),32,128) ||
	    !valid_identifiers(get(tls,"curve_preferences"),5,32)) return 0;
	/* The QUIC transports require STDConfig(), which the uTLS and REALITY
	 * clients cannot provide. A bare 'sing-box check' misses this. */
	if (quic && (utls || reality || !opt_enum(tls,"max_version","1.3"))) return 0;
	if (utls && (!fields(utls,"enabled fingerprint") ||
	    !json_object_is_type(get(utls,"enabled"),json_type_boolean) || !json_object_get_boolean(get(utls,"enabled")) ||
	    !text_ok(get(utls,"fingerprint"),64) ||
	    !word(str(utls,"fingerprint"),"chrome firefox edge safari 360 qq ios android random randomized"))) return 0;
	if (reality) {
		const char *sid=str(reality,"short_id");
		if (!utls || pins || !*str(tls,"server_name") || json_object_get_boolean(get(tls,"disable_sni")) ||
		    !fields(reality,"enabled public_key short_id") ||
		    !json_object_is_type(get(reality,"enabled"),json_type_boolean) ||
		    !json_object_get_boolean(get(reality,"enabled")) ||
		    !text_ok(get(reality,"public_key"),43) || strlen(str(reality,"public_key"))!=43 ||
		    strspn(str(reality,"public_key"),"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-")!=43 ||
		    !opt_text(reality,"short_id",16) || strlen(sid)%2 ||
		    strspn(sid,"0123456789abcdefABCDEF")!=strlen(sid)) return 0;
	}
	return !pins || valid_pins(pins);
}

static int http_token(const char *s)
{
	if (!*s || strlen(s)>128) return 0;
	for (; *s; ++s)
		if (!isalnum((unsigned char)*s) && !strchr("!#$%&'*+-.^_`|~",*s)) return 0;
	return 1;
}

static int valid_headers(Json *headers)
{
	if (!headers) return 1;
	if (!json_object_is_type(headers,json_type_object) || json_object_object_length(headers)>32) return 0;
	json_object_object_foreach(headers,key,value) {
		if (!http_token(key) || !strcasecmp(key,"__proto__") ||
		    !strcasecmp(key,"constructor") || !strcasecmp(key,"prototype")) return 0;
		json_object_object_foreach(headers,other,unused) {
			(void)unused;
			if (key!=other && !strcasecmp(key,other)) return 0;
		}
		if (!text_ok(value,2048) && !text_list(value,32,2048,1)) return 0;
		if (json_object_is_type(value,json_type_array)) {
			for (int i=0; i<(int)json_object_array_length(value); ++i)
				if (!strcmp(json_object_get_string(json_object_array_get_idx(value,i)),MASK)) return 0;
		}
	}
	return 1;
}

static int http_hosts(Json *hosts)
{
	if (!hosts) return 1;
	if (!text_list(hosts,32,256,0)) return 0;
	for (int i=0; i<(int)json_object_array_length(hosts); ++i)
		if (strpbrk(json_object_get_string(json_object_array_get_idx(hosts,i))," ,")) return 0;
	return 1;
}

static int valid_transport(Json *t)
{
	if (!t) return 1; /* Native TCP has no transport object. */
	const char *type=str(t,"type");
	if (!text_ok(get(t,"type"),16) || !valid_headers(get(t,"headers")) ||
	    !opt_text(t,"path",1024) || duration_ms(t,"idle_timeout",1)<1 ||
	    duration_ms(t,"ping_timeout",1)<1) return 0;
	if (strcmp(type,"ws") && get(t,"headers")) {
		Json *headers=get(t,"headers");
		json_object_object_foreach(headers,name,v) {
			(void)v;
			if (!strcasecmp(name,"Host")) return 0;
		}
	}
	if (!strcmp(type,"ws"))
		return fields(t,"type path headers max_early_data early_data_header_name") &&
		       opt_int(t,"max_early_data",0,65535) && opt_text(t,"early_data_header_name",128) &&
		       (!get(t,"early_data_header_name") || http_token(str(t,"early_data_header_name")));
	if (!strcmp(type,"http"))
		return fields(t,"type host path method headers idle_timeout ping_timeout") &&
		       http_hosts(get(t,"host")) &&
		       opt_text(t,"method",128) && (!get(t,"method") || http_token(str(t,"method")));
	if (!strcmp(type,"httpupgrade"))
		return fields(t,"type host path headers") && opt_text(t,"host",256) &&
		       (!get(t,"host") || (*str(t,"host") && !strpbrk(str(t,"host")," ,")));
	if (!strcmp(type,"grpc"))
		return fields(t,"type service_name idle_timeout ping_timeout permit_without_stream") &&
		       opt_text(t,"service_name",1024) && opt_bool(t,"permit_without_stream");
	return !strcmp(type,"quic") && fields(t,"type");
}

static int valid_mux(Json *mux)
{
	if (!mux) return 1;
	return fields(mux,"enabled protocol max_connections min_streams max_streams padding") &&
	       json_object_is_type(get(mux,"enabled"),json_type_boolean) &&
	       opt_enum(mux,"protocol","h2mux smux yamux") && opt_bool(mux,"padding") &&
	       opt_int(mux,"max_connections",0,65535) && opt_int(mux,"min_streams",0,65535) &&
	       opt_int(mux,"max_streams",0,65535) &&
	       (!json_object_get_int(get(mux,"max_streams")) ||
	        (!json_object_get_int(get(mux,"max_connections")) && !json_object_get_int(get(mux,"min_streams"))));
}

static int valid_obfs(Json *o)
{
	if (!o) return 1;
	if (!text_ok(get(o,"password"),1024) || !*str(o,"password") || !text_ok(get(o,"type"),10)) return 0;
	if (!strcmp(str(o,"type"),"salamander")) return fields(o,"type password");
	return !strcmp(str(o,"type"),"gecko") && fields(o,"type password min_packet_size max_packet_size") &&
	       opt_int(o,"min_packet_size",1,65535) && opt_int(o,"max_packet_size",1,65535) &&
	       (get(o,"min_packet_size") ? json_object_get_int(get(o,"min_packet_size")) : 512) <=
	       (get(o,"max_packet_size") ? json_object_get_int(get(o,"max_packet_size")) : 1200);
}

static int valid_window(Json *v)
{
	if (!v || integer(v,1,2147483647)) return 1;
	if (!text_ok(v,32)) return 0;
	const char *s=json_object_get_string(v);
	int value=decimal_part(&s,2147483647);
	if (value<1 || *json_object_get_string(v)=='0') return 0;
	if (*s==' ') ++s;
	return !strcmp(s,"B") || (!strcmp(s,"KB") && value<=2097151) ||
	       (!strcmp(s,"MB") && value<=2047) || (!strcmp(s,"GB") && value<=1);
}

static int ports(Json *o, int *from, int *to)
{
	Json *ranges=get(o,"server_ports");
	if (!ranges) {
		from[0]=to[0]=json_object_get_int(get(o,"server_port"));
		return !get(o,"hop_interval") && !get(o,"hop_interval_max");
	}
	int64_t min=duration_ms(o,"hop_interval",30000);
	if (min<1000 || duration_ms(o,"hop_interval_max",min)<min || !text_list(ranges,32,11,0)) return 0;
	for (int i=0; i<(int)json_object_array_length(ranges); ++i) {
		const char *s=json_object_get_string(json_object_array_get_idx(ranges,i));
		if (strcspn(s,":")>5) return 0;
		from[i]=decimal_part(&s,65535);
		if (from[i]<1 || *s!=':') return 0;
		++s;
		if (strlen(s)>5) return 0;
		to[i]=decimal_part(&s,65535);
		/* The core ignores server_port when server_ports is present.
		 * Check every possible destination, including local DoH listeners. */
		if (*s || to[i]<from[i] || (from[i]<=53 && to[i]>=53) ||
		    (from[i]<=853 && to[i]>=853) ||
		    (from[i]<SB_DOH_PORT+SB_DOH_COUNT && to[i]>=SB_DOH_PORT)) return 0;
		for (int j=0; j<i; ++j)
			if (from[i]<=to[j] && from[j]<=to[i]) return 0;
	}
	return (int)json_object_array_length(ranges);
}


static int valid_hops(Json *o)
{
	int from[32],to[32];
	return ports(o,from,to)>0;
}

/* Compare literal addresses without resolving names (including IPv4
 * mapped IPv6) and allow the DNS root dot on an absolute host name. */
static void endpoint_host(const char *name, char host[254], int draft)
{
	struct in6_addr ip;
	if (inet_pton(AF_INET6,name,&ip)==1) {
		if (draft && IN6_IS_ADDR_V4MAPPED(&ip))
			inet_ntop(AF_INET,&ip.s6_addr[12],host,254);
		else
			inet_ntop(AF_INET6,&ip,host,254);
	} else {
		size_t n=strlen(name); /* valid_outbound bounded this to 253. */
		if (draft && n && name[n-1]=='.') n--;
		memcpy(host,name,n);
		host[n]='\0';
	}
}

/* For port hopping server_port is only the link's representative port.
 * Never use it to decide whether two live endpoints can coincide. */
static int overlapping_endpoints(Json *a, Json *b, int draft)
{
	/* Keep pre-existing catalogs readable, but reject aliases and
	 * overlapping endpoints across protocols on a new selection. */
	if (!draft && strcmp(str(a,"type"),str(b,"type"))) return 0;
	char left[254],right[254];
	endpoint_host(str(a,"server"),left,draft);
	endpoint_host(str(b,"server"),right,draft);
	if (strcasecmp(left,right)) return 0;
	int af[32],at[32],bf[32],bt[32];
	int n=ports(a,af,at), m=ports(b,bf,bt);
	for (int i=0; i<n; ++i)
		for (int j=0; j<m; ++j)
			if (af[i]<=bt[j] && bf[j]<=at[i]) return 1;
	return 0;
}

static int uses_quic(Json *o)
{
	return !strcmp(str(o,"type"),"hysteria2") || !strcmp(str(get(o,"transport"),"type"),"quic");
}

static int supports_network(Json *o, const char *name)
{
	/* Legacy HTTP CONNECT only carries TCP. Its missing network option
	 * must not make it eligible to replace a UDP-capable exit. */
	if (!strcmp(str(o,"type"),"http")) return !strcmp(name,"tcp");
	Json *n=get(o,"network");
	if (!n) return 1;
	if (json_object_is_type(n,json_type_string)) return !strcmp(str(o,"network"),name);
	if (!bounded_list(n,2)) return 0;
	for (int i=0; i<(int)json_object_array_length(n); ++i)
		if (!strcmp(json_object_get_string(json_object_array_get_idx(n,i)),name)) return 1;
	return 0;
}

static int valid_network(Json *o)
{
	Json *n=get(o,"network");
	if (!n || opt_enum(o,"network","tcp udp")) return 1;
	if (!text_list(n,2,3,0)) return 0;
	return supports_network(o,"tcp") + supports_network(o,"udp") == (int)json_object_array_length(n);
}

static int client_outbound(Json *o)
{
	Json *tls=get(o,"tls"), *t=get(o,"transport");
	const char *type=str(o,"type");
	if (!text_ok(get(o,"type"),10) || !text_ok(get(o,"server"),253) || !host(str(o,"server")) ||
	    !integer(get(o,"server_port"),1,65535) || !opt_text(o,"tag",1024) ||
	    !valid_network(o) || !outbound_tls(tls,uses_quic(o)) ||
	    (get(o,"bt10_cert_sha256") && !valid_cert_fingerprint(o))) return 0;
	if (!strcmp(type,"vless")) {
		if (!fields(o,"type tag server server_port uuid flow network packet_encoding tcp_fast_open multiplex transport tls bt10_cert_sha256") ||
		    !opt_bool(o,"tcp_fast_open") || (get(o,"tcp_fast_open") && uses_quic(o)) ||
		    !text_ok(get(o,"uuid"),1024) || !*str(o,"uuid") || !valid_transport(t) || !valid_mux(get(o,"multiplex")) ||
		    !opt_text(o,"packet_encoding",16) ||
		    (*str(o,"packet_encoding") && !word(str(o,"packet_encoding"),"packetaddr xudp"))) return 0;
		return opt_text(o,"flow",32) && (!*str(o,"flow") ||
		       (!strcmp(str(o,"flow"),"xtls-rprx-vision") && !t &&
		        json_object_get_boolean(get(tls,"enabled")) &&
		        !json_object_get_boolean(get(get(o,"multiplex"),"enabled"))));
	}
	return !strcmp(type,"hysteria2") &&
	       fields(o,"type tag server server_port password network tls bt10_cert_sha256 server_ports hop_interval "
	                "hop_interval_max up_mbps down_mbps obfs bbr_profile brutal_debug disable_chrome_parrot "
	                "idle_timeout keep_alive_period stream_receive_window connection_receive_window "
	                "max_concurrent_streams initial_packet_size disable_path_mtu_discovery") &&
	       text_ok(get(o,"password"),1024) && *str(o,"password") && valid_hops(o) && valid_obfs(get(o,"obfs")) &&
	       /* 1.14.11 multiplies Mbps in a native int on ARMv7. Bound it
	        * at the BT10's 10 GbE line rate before converting to bytes/s. */
	       opt_int(o,"up_mbps",0,10000) && opt_int(o,"down_mbps",0,10000) &&
	       opt_bool(o,"brutal_debug") && opt_bool(o,"disable_chrome_parrot") &&
	       opt_enum(o,"bbr_profile","standard aggressive conservative") &&
	       duration_ms(o,"idle_timeout",1)>0 && duration_ms(o,"keep_alive_period",1)>0 &&
	       valid_window(get(o,"stream_receive_window")) && valid_window(get(o,"connection_receive_window")) &&
	       opt_int(o,"max_concurrent_streams",0,65535) && opt_int(o,"initial_packet_size",1200,65535) &&
	       opt_bool(o,"disable_path_mtu_discovery");
}
