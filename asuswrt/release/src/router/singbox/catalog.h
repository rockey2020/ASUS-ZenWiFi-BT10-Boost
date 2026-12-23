/* Private helpers for config.c. Node IDs are never array indexes, tags or paths.
 * Old single-node profiles are normalized in memory on read. */
#include "geo/regions.h"
#define SB_RULE_LIMIT 64
#define SB_MAX_ID 2147483646

static int number(Json *obj, const char *key)
{
	return json_object_get_int(get(obj,key));
}

static void put_number(Json *obj, const char *key, int value)
{
	json_object_object_add(obj,key,json_object_new_int(value));
}

static void copy_key(Json *to, Json *from, const char *key)
{
	if (get(from,key)) json_object_object_add(to,key,json_object_get(get(from,key)));
}

static int count(Json *array)
{
	return array && json_object_is_type(array,json_type_array)
		? (int)json_object_array_length(array) : -1;
}

/* Resolve the entire request against the locked, revision-checked list.
 * Both clients and servers use stable IDs, never UI row indexes. */
static int select_items(Json *items, Json *request, unsigned char *selected, int capacity)
{
	Json *ids=get(request,"ids");
	int n=count(items), wanted=ids ? count(ids) : 1;
	if (wanted<1 || wanted>n || n>capacity) return 0;
	memset(selected,0,n);
	for (int i=0;i<wanted;i++) {
		Json *id=ids ? json_object_array_get_idx(ids,i) : get(request,"id");
		if (!integer(id,1,SB_MAX_ID)) return 0;
		int j=0;
		while (j<n && number(json_object_array_get_idx(items,j),"id")!=json_object_get_int(id)) j++;
		if (j==n || selected[j]) return 0;
		selected[j]=1;
	}
	return wanted;
}

/* The SDK uses json-c 0.12, which lacks json_object_array_del_idx. */
static void remove_items(Json *profile, const char *key, const unsigned char *selected)
{
	Json *items=get(profile,key), *remain=json_object_new_array();
	for (int i=0;i<count(items);i++)
		if (!selected[i]) json_object_array_add(remain,json_object_get(json_object_array_get_idx(items,i)));
	json_object_object_add(profile,key,remain);
}

static Json *find_node(Json *profile, int id)
{
	Json *nodes = get(profile,"nodes");
	for (int i=0; i<count(nodes); ++i) {
		Json *node = json_object_array_get_idx(nodes,i);
		if (number(node,"id")==id) return node;
	}
	return NULL;
}

static Json *make_node(Json *single, int id)
{
	Json *node = json_object_new_object();
	put_number(node,"id",id);
	copy_key(node,single,"outbound");
	copy_key(node,single,"relay");
	return node;
}

static Json *new_catalog(Json *single)
{
	Json *p = parse("{\"mode\":\"both\",\"port\":7890,\"enabled\":false,"
		"\"nodes\":[],\"active\":0,\"revision\":0,\"generation\":0,"
		"\"routing\":{\"enabled\":false,\"fallback\":-1,\"rules\":[]}}");
	if (p && single) {
		copy_key(p,single,"enabled");
		copy_key(p,single,"mode");
		copy_key(p,single,"port");
		put_number(p,"revision",1);
		put_number(p,"generation",1);
		put_number(p,"active",1);
		json_object_array_add(get(p,"nodes"),make_node(single,1));
	}
	return p;
}

static int valid_target(Json *catalog, Json *value)
{
	if (!integer(value,-1,SB_MAX_ID)) return 0;
	int id = json_object_get_int(value);
	return id <= 0 || find_node(catalog,id) != NULL;
}

/* R10 and earlier stored independent feed overrides. Accept only their
 * original schema on disk and retire the overrides in memory. A normal
 * save persists the migration; a status read must never rewrite JFFS. */
static int retire_boost(Json *catalog)
{
	Json *routing=get(catalog,"routing"), *boost=get(routing,"boost");
	if (!boost) return 1;
	if (count(boost)<0 || count(boost)>4) return 0;
	for (int i=0; i<count(boost); ++i) {
		Json *rule=json_object_array_get_idx(boost,i);
		const char *name=str(rule,"source");
		if (!fields(rule,"source target") || !text_ok(get(rule,"source"),8) ||
		    !word(name,SB_FEEDS) || !valid_target(catalog,get(rule,"target"))) return 0;
		for (int j=0; j<i; ++j)
			if (!strcmp(name,str(json_object_array_get_idx(boost,j),"source"))) return 0;
	}
	json_object_object_del(routing,"boost");
	return 1;
}

#include "policy.h"

static int valid_regions(Json *catalog, Json *routing)
{
	Json *rules = get(routing,"rules");
	if (!fields(routing,"enabled rules fallback custom bypass guard fast dns doh backups") ||
	    !smart_settings_valid(catalog,routing) || count(rules)<0 ||
	    count(rules)>SB_RULE_LIMIT || !valid_target(catalog,get(routing,"fallback")) ||
	    !json_object_is_type(get(routing,"enabled"),json_type_boolean)) return 0;
	for (int i=0; i<count(rules); ++i) {
		Json *rule = json_object_array_get_idx(rules,i);
		const char *country = str(rule,"country");
		if (!fields(rule,"country target") || !text_ok(get(rule,"country"),2) ||
		    strlen(country)!=2 || !word(country,SB_REGIONS) ||
		    !valid_target(catalog,get(rule,"target"))) return 0;
		for (int j=0; j<i; ++j)
			if (!strcmp(country,str(json_object_array_get_idx(rules,j),"country"))) return 0;
	}
	return 1;
}

static int referenced(Json *routing, int id)
{
	if (uses_custom(routing,id)) return 1;
	Json *rules = get(routing,"rules");
	if (number(routing,"fallback")==id) return 1;
	for (int i=0; i<count(rules); ++i)
		if (number(json_object_array_get_idx(rules,i),"target")==id) return 1;
	return 0;
}

static int valid_catalog(Json *p)
{
	Json *nodes = get(p,"nodes");
	int n = count(nodes), active = number(p,"active");
	if (!fields(p,"enabled mode port nodes active revision generation routing entry") ||
	    !valid_service(p) || n<0 || n>SB_NODE_LIMIT ||
	    !integer(get(p,"revision"),0,SB_MAX_ID) ||
	    !integer(get(p,"generation"),0,SB_MAX_ID) ||
	    !integer(get(p,"active"),0,SB_MAX_ID) ||
	    (n ? !find_node(p,active) : (active || json_object_get_boolean(get(p,"enabled")))))
		return 0;
	for (int i=0; i<n; ++i) {
		Json *node = json_object_array_get_idx(nodes,i);
		if (!fields(node,"id outbound relay") || !integer(get(node,"id"),1,SB_MAX_ID) ||
		    number(node,"id")>number(p,"revision") ||
		    node!=find_node(p,number(node,"id")) || !valid_pair(node) || chain_error(node,0)) return 0;
	}
	Json *policy=get(p,"routing");
	return valid_regions(p,policy) && valid_doh(get(policy,"doh")) && valid_bypass(get(policy,"bypass")) &&
	       valid_custom(p,get(policy,"custom"));
}

static Json *region_list(void)
{
	Json *codes = json_object_new_array();
	for (const char *p=SB_REGIONS; *p; p+=strcspn(p," ")) {
		p += strspn(p," ");
		if (*p) json_object_array_add(codes,json_object_new_string_len(p,2));
	}
	return codes;
}

/* Replace an existing node in place, or append a new ID. */
static void change_node(Json *profile, int id, Json *replacement)
{
	Json *nodes=get(profile,"nodes");
	int index=0;
	while (index<count(nodes) && number(json_object_array_get_idx(nodes,index),"id")!=id) index++;
	json_object_array_put_idx(nodes,index,make_node(replacement,id));
	if (!number(profile,"active")) put_number(profile,"active",id);
}
