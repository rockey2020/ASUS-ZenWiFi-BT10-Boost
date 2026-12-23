/* A selector only ever points at physical pairs, never at another selector.
 * Keep the user's primary and all region assignments intact in JFFS. */
static int scheduled(Json *p, int id)
{
	Json *r=get(p,"routing");
	return id==number(p,"active") || uses_custom(r,id) ||
	       (json_object_get_boolean(get(r,"enabled")) && referenced(r,id));
}

static int eligible_pair(Json *node, Json *other)
{
	Json *a=get(node,"outbound"), *b=get(other,"outbound");
	return a && b && !overlapping_endpoints(a,b,1) && !entry_error(other) &&
	       supports_network(a,"tcp") && supports_network(b,"tcp") &&
	       (!supports_network(a,"udp") || supports_network(b,"udp"));
}

static size_t pool_length(const char *s)
{
	size_t n=strlen(s);
	while (n && (isdigit((unsigned char)s[n-1]) || strchr(" -_#",s[n-1]))) --n;
	return n;
}

/* A numbered pair of names (e.g. 香港 01 and 香港 02) can provide a
 * local spare. Don't silently move fixed regions to an unrelated exit. */
static int same_pool(Json *a, Json *b)
{
	const char *s=str(get(a,"outbound"),"tag"), *t=str(get(b,"outbound"),"tag");
	size_t n=pool_length(s);
	return n>=2 && n==pool_length(t) && isdigit((unsigned char)s[strlen(s)-1]) &&
	       isdigit((unsigned char)t[strlen(t)-1]) && !strncasecmp(s,t,n) && strcmp(s,t);
}

static int backup_for(Json *p, int id)
{
	Json *r=get(p,"routing"), *list=get(r,"backups"), *nodes=get(p,"nodes"), *node=find_node(p,id);
	if (!scheduled(p,id)) return 0;
	for (int i=0;i<count(list);++i) {
		Json *b=json_object_array_get_idx(list,i);
		if (number(b,"id")==id) return number(b,"target");
	}
	int spare=0;
	for (int i=0;i<count(nodes);++i) {
		Json *other=json_object_array_get_idx(nodes,i);
		int key=number(other,"id");
		if (id==key || !eligible_pair(node,other)) continue;
		/* Don't infer a shared region from names when both exits
		 * already have independent geographic assignments. */
		if (same_pool(node,other) &&
		    !(json_object_get_boolean(get(r,"enabled")) && referenced(r,id) && referenced(r,key)))
			return key;
		if (!spare && id==number(p,"active") && scheduled(p,key) && !uses_custom(r,id) &&
		    !(json_object_get_boolean(get(r,"enabled")) && referenced(r,id))) spare=key;
	}
	return spare;
}

static int is_spare(Json *p,int id)
{
	Json *nodes=get(p,"nodes");
	for (int i=0;i<count(nodes);++i)
		if (backup_for(p,number(json_object_array_get_idx(nodes,i),"id"))==id) return 1;
	return 0;
}

static int valid_backups(Json *p)
{
	Json *list=get(get(p,"routing"),"backups");
	for (int i=0;i<count(list);++i) {
		Json *b=json_object_array_get_idx(list,i);
		if (number(b,"target") && !eligible_pair(find_node(p,number(b,"id")),find_node(p,number(b,"target"))))
			return 0;
	}
	return 1;
}
