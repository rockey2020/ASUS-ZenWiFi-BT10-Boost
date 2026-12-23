/* Private to config.c. Validate both API writes and profiles loaded from JFFS.
 * The persistent device list contains exceptions only. Never retain a DHCP IP. */
#define SB_CUSTOM_MAX 64

static int parse_mac(Json *value, unsigned char mac[6])
{
	if (!text_ok(value,17)) return 0;
	const char *s=json_object_get_string(value);
	if (strlen(s)!=17) return 0;
	int any=0;
	for (int i=0; i<6; ++i,s+=3) {
		if ((i<5 && s[2]!=':') || !isxdigit((unsigned char)s[0]) ||
		    !isxdigit((unsigned char)s[1])) return 0;
		mac[i]=(unsigned char)strtoul(s,NULL,16);
		any |= mac[i];
	}
	return any && !(mac[0]&1);
}

static int valid_bypass(Json *list)
{
	if (!list) return 1;
	int n=count(list);
	if (n<0 || n>SB_BYPASS_MAX) return 0;
	for (int i=0; i<n; ++i) {
		unsigned char mac[6];
		char name[18];
		Json *v=json_object_array_get_idx(list,i);
		if (!parse_mac(v,mac)) return 0;
		snprintf(name,sizeof(name),"%02X:%02X:%02X:%02X:%02X:%02X",
		         mac[0],mac[1],mac[2],mac[3],mac[4],mac[5]);
		for (int j=0; j<i; ++j)
			if (!strcmp(name,json_object_get_string(json_object_array_get_idx(list,j)))) return 0;
		if (strcmp(name,json_object_get_string(v)))
			json_object_array_put_idx(list,i,json_object_new_string(name));
	}
	return 1;
}

static int normalize_domain(char *name)
{
	if (strlen(name)>253 || !strchr(name,'.')) return 0;
	int label=0, letters=0;
	for (char *c=name; *c; ++c) {
		if (*c=='.') {
			if (!label || c[-1]=='-') return 0;
			label=letters=0;
			continue;
		}
		if (*c>='A' && *c<='Z') *c+='a'-'A';
		if (*c>='a' && *c<='z') letters=1;
		else if (!(*c>='0' && *c<='9') && !(*c=='-' && label)) return 0;
		if (++label>63) return 0;
	}
	return letters && name[strlen(name)-1]!='-';
}

/* Normalize suffixes, literals and networks before checking for duplicates.
 * Never silently broaden a mistyped host/prefix to its enclosing network. */
static int normalize_destination(Json *rule)
{
	char name[255];
	if (!text_ok(get(rule,"value"),sizeof(name)-1)) return 0;
	strcpy(name,str(rule,"value"));
	char *bits=strchr(name,'/');
	if (bits) *bits++=0;
	struct in6_addr addr;
	int af=strchr(name,':') ? AF_INET6 : AF_INET;
	if (inet_pton(af,name,&addr)==1) {
		unsigned width=af==AF_INET ? 32 : 128;
		if (af==AF_INET6 && IN6_IS_ADDR_V4MAPPED(&addr)) return 0;
		if (!inet_ntop(af,&addr,name,INET6_ADDRSTRLEN)) return 0;
		if (bits) {
			/* Read the original suffix: inet_ntop may change the length. */
			bits=strchr(str(rule,"value"),'/')+1;
			if (!*bits || *bits=='0' || strlen(bits)>3 ||
			    strspn(bits,"0123456789")!=strlen(bits)) return 0;
			unsigned prefix=(unsigned)atoi(bits);
			if (prefix>width) return 0;
			for (unsigned bit=prefix; bit<width; ++bit)
				if (addr.s6_addr[bit/8] & (0x80 >> (bit%8))) return 0;
			if (prefix<width) snprintf(name+strlen(name),sizeof(name)-strlen(name),"/%u",prefix);
		}
	} else {
		if (bits || af==AF_INET6) return 0;
		size_t len=strlen(name);
		if (len && name[len-1]=='.') name[--len]=0;
		if (!normalize_domain(name)) return 0;
	}
	if (strcmp(name,str(rule,"value")))
		json_object_object_add(rule,"value",json_object_new_string(name));
	return 1;
}

static int valid_custom(Json *catalog, Json *list)
{
	if (!list) return 1;
	int n=count(list);
	if (n<0 || n>SB_CUSTOM_MAX) return 0;
	for (int i=0; i<n; ++i) {
		Json *r=json_object_array_get_idx(list,i);
		if (!fields(r,"value target") || !valid_target(catalog,get(r,"target")) ||
		    !normalize_destination(r)) return 0;
		for (int j=0; j<i; ++j)
			if (!strcmp(str(r,"value"),str(json_object_array_get_idx(list,j),"value"))) return 0;
	}
	return 1;
}

static int uses_custom(Json *routing, int id)
{
	Json *list=get(routing,"custom");
	for (int i=0;i<count(list);++i)
		if (number(json_object_array_get_idx(list,i),"target")==id) return 1;
	return 0;
}

/* A provider is a public HTTPS endpoint, never a system resolver, LAN
 * service or loopback listener. Pin the dial address to avoid DNS recursion. */
static int doh_address(const char *ip, char *canonical)
{
	struct in_addr v4;
	struct in6_addr v6;
	if (inet_pton(AF_INET,ip,&v4)==1) {
		const unsigned char *a=(const unsigned char *)&v4.s_addr;
		if (!a[0] || a[0]==10 || a[0]==127 || a[0]>=224 ||
		    (a[0]==100 && (a[1]&192)==64) ||
		    (a[0]==169 && a[1]==254) || (a[0]==172 && (a[1]&240)==16) ||
		    (a[0]==192 && (a[1]==168 || (!a[1] && (!a[2] || a[2]==2)) ||
		                   (a[1]==88 && a[2]==99))) ||
		    (a[0]==198 && ((a[1]&254)==18 || (a[1]==51 && a[2]==100))) ||
		    (a[0]==203 && !a[1] && a[2]==113)) return 0;
		return inet_ntop(AF_INET,&v4,canonical,INET6_ADDRSTRLEN)!=NULL;
	}
	if (inet_pton(AF_INET6,ip,&v6)!=1) return 0;
	const unsigned char *a=v6.s6_addr;
	if ((a[0]&224)!=32 || (a[0]==0x20 && a[1]==2) ||
	    (a[0]==0x20 && a[1]==1 && (a[2]<2 || (a[2]==0x0d && a[3]==0xb8))) ||
	    (a[0]==0x3f && a[1]==0xff && a[2]<16)) return 0;
	return inet_ntop(AF_INET6,&v6,canonical,INET6_ADDRSTRLEN)!=NULL;
}

static const char *doh_path(Json *item)
{
	return get(item,"path") ? str(item,"path") : "/dns-query";
}

static int valid_doh_group(Json *list)
{
	if (!list) return 1;
	int n=count(list);
	if (n<1 || n>3) return 0;
	for (int i=0; i<n; ++i) {
		Json *item=json_object_array_get_idx(list,i);
		char name[254], ip[INET6_ADDRSTRLEN];
		if (!fields(item,"host ip path") || !text_ok(get(item,"host"),sizeof(name)-1) ||
		    !text_ok(get(item,"ip"),sizeof(ip)-1) || !doh_address(str(item,"ip"),ip) ||
		    (get(item,"path") && !text_ok(get(item,"path"),128))) return 0;
		strcpy(name,str(item,"host"));
		if (!normalize_domain(name)) return 0;
		const char *path=doh_path(item);
		if (*path!='/' || path[strspn(path,"/ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")])
			return 0;
		for (const char *part=path+1; *part; ) {
			size_t len=strcspn(part,"/");
			if (!len || (len==1 && *part=='.') || (len==2 && !strncmp(part,"..",2))) return 0;
			part+=len;
			if (*part) ++part;
		}
		for (int j=0; j<i; ++j) {
			Json *old=json_object_array_get_idx(list,j);
			if (!strcmp(name,str(old,"host")) && !strcmp(ip,str(old,"ip")) &&
			    !strcmp(path,doh_path(old))) return 0;
		}
		if (strcmp(name,str(item,"host"))) json_object_object_add(item,"host",json_object_new_string(name));
		if (strcmp(ip,str(item,"ip"))) json_object_object_add(item,"ip",json_object_new_string(ip));
	}
	return 1;
}

static int valid_doh(Json *doh)
{
	return !doh || (fields(doh,"cn global") && valid_doh_group(get(doh,"cn")) &&
	                valid_doh_group(get(doh,"global")));
}

static int smart_settings_valid(Json *catalog, Json *policy)
{
	Json *dns=get(policy,"dns"), *guard=get(policy,"guard"), *fast=get(policy,"fast");
	Json *backups=get(policy,"backups");
	if ((dns && (!text_ok(dns,8) || !word(str(policy,"dns"),"auto proxy direct"))) ||
	    (guard && !integer(guard,0,2)) ||
	    (fast && !json_object_is_type(fast,json_type_boolean))) return 0;
	if (!backups) return 1;
	if (count(backups)<0 || count(backups)>SB_NODE_LIMIT) return 0;
	for (int i=0;i<count(backups);++i) {
		Json *b=json_object_array_get_idx(backups,i);
		int id=number(b,"id"), target=number(b,"target");
		if (!fields(b,"id target") || !integer(get(b,"id"),1,SB_MAX_ID) ||
		    !find_node(catalog,id) || !valid_target(catalog,get(b,"target")) ||
		    target<0 || id==target) return 0;
		for (int j=0;j<i;++j)
			if (number(json_object_array_get_idx(backups,j),"id")==id) return 0;
	}
	return 1;
}

/* Never accelerate past a higher-priority domain exception. An earlier
 * direct domain cannot turn any subsequent direct match into a proxy. */
static void fast_policy(Json *policy, struct sb_bypass *out)
{
	out->guard=get(policy,"guard") ? number(policy,"guard") : 1;
	if (get(policy,"fast") && !json_object_get_boolean(get(policy,"fast"))) return;
	Json *custom=get(policy,"custom");
	for (int i=0;i<count(custom);++i) {
		Json *r=json_object_array_get_idx(custom,i);
		const char *value=str(r,"value");
		int proxy=number(r,"target")!=0;
		struct in_addr v4;
		if (!strpbrk(value,":/") && inet_pton(AF_INET,value,&v4)!=1) {
			if (proxy) return;
			continue;
		}
		if (strlen(value)>=sizeof(out->fast[0].cidr)) return;
		out->fast[out->fast_count].proxy=proxy;
		strcpy(out->fast[out->fast_count++].cidr,value);
	}
	if (!json_object_get_boolean(get(policy,"enabled"))) return;
	Json *rules=get(policy,"rules");
	for (int i=0;i<count(rules);++i) {
		Json *r=json_object_array_get_idx(rules,i);
		if (!strcmp(str(r,"country"),"CN") && !number(r,"target")) out->fast_cn=1;
	}
}
