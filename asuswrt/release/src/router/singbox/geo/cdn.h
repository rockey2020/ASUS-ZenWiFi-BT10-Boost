/* Only fixed jsDelivr paths and lower-case SHA-256 object keys are used.
 * Both rule updaters reject redirects, including same-host redirects. */
#ifndef BT10_RULES_CDN_H
#define BT10_RULES_CDN_H
#include <curl/curl.h>
#include <errno.h>
#include <fcntl.h>
#include <json.h>
#include <openssl/evp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#ifndef GEO_CA_FILE
#define GEO_CA_FILE "/rom/etc/ssl/certs/ca-certificates.crt"
#endif
#define RULES_CDN "https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/"
#define MANIFEST_MAX 4096
struct object_key { size_t size; char sha256[65]; };
struct rules_sink {
	unsigned char *data;
	int fd;
	size_t used,limit;
	int invalid;
	EVP_MD_CTX *ctx;
};

static inline size_t rules_receive(char *bytes,size_t size,size_t count,void *opaque)
{
	struct rules_sink *s=opaque;
	if (!size || count>(s->limit-s->used)/size) {
		s->invalid=1;
		return 0;
	}
	size_t n=size*count;
	if (s->data) memcpy(s->data+s->used,bytes,n);
	else {
		for (size_t pos=0;pos<n;) {
			ssize_t w=write(s->fd,bytes+pos,n-pos);
			if (w<0 && errno==EINTR) continue;
			if (w<=0) return 0;
			pos+=w;
		}
	}
	if (s->ctx && EVP_DigestUpdate(s->ctx,bytes,n)!=1) return 0;
	s->used+=n;
	return n;
}

static inline int rules_download(const char *url,struct rules_sink *s)
{
	CURL *c=curl_easy_init();
	if (!c) return -1;
	long code=0;
	int result=-1;
	CURLcode proxy=curl_easy_setopt(c,CURLOPT_PROXY,"");
	if ((proxy!=CURLE_OK && proxy!=CURLE_NOT_BUILT_IN && proxy!=CURLE_UNKNOWN_OPTION) ||
	    curl_easy_setopt(c,CURLOPT_URL,url) ||
	    curl_easy_setopt(c,CURLOPT_PROTOCOLS_STR,"https") ||
	    curl_easy_setopt(c,CURLOPT_FOLLOWLOCATION,0L) ||
	    curl_easy_setopt(c,CURLOPT_CAINFO,GEO_CA_FILE) ||
	    curl_easy_setopt(c,CURLOPT_CAPATH,(char *)NULL) ||
	    curl_easy_setopt(c,CURLOPT_SSL_VERIFYPEER,1L) ||
	    curl_easy_setopt(c,CURLOPT_SSL_VERIFYHOST,2L) ||
	    curl_easy_setopt(c,CURLOPT_CONNECTTIMEOUT,10L) ||
	    curl_easy_setopt(c,CURLOPT_TIMEOUT,s->data ? 20L : 90L) ||
	    curl_easy_setopt(c,CURLOPT_MAXFILESIZE,(long)s->limit) ||
	    curl_easy_setopt(c,CURLOPT_FAILONERROR,1L) ||
	    curl_easy_setopt(c,CURLOPT_USERAGENT,"BT10-Boost/1.0") ||
	    curl_easy_setopt(c,CURLOPT_WRITEFUNCTION,rules_receive) ||
	    curl_easy_setopt(c,CURLOPT_WRITEDATA,s)) goto done;
	CURLcode err=curl_easy_perform(c);
	if (s->invalid || err==CURLE_FILESIZE_EXCEEDED || err==CURLE_PARTIAL_FILE) result=-2;
	else if (!err && !curl_easy_getinfo(c,CURLINFO_RESPONSE_CODE,&code) && code==200 && s->used)
		result=0;
done:
	curl_easy_cleanup(c);
	return result;
}

static inline struct json_object *rules_field(struct json_object *obj,const char *name,enum json_type type)
{
	struct json_object *value=NULL;
	return obj && json_object_is_type(obj,json_type_object) &&
	       json_object_object_get_ex(obj,name,&value) &&
	       value && json_object_is_type(value,type) ? value : NULL;
}

static inline const char *rules_string(struct json_object *obj,const char *name)
{
	struct json_object *v=rules_field(obj,name,json_type_string);
	return v ? json_object_get_string(v) : "";
}

/* These schemas contain no escaped strings or colons in values. Counting
 * fields before parsing also rejects duplicate keys collapsed by json-c. */
static inline int rules_manifest(const char *url,size_t fields,struct json_object **out)
{
	unsigned char buf[MANIFEST_MAX+1];
	struct rules_sink sink={.data=buf,.limit=MANIFEST_MAX};
	int ret=rules_download(url,&sink);
	if (ret) return ret;
	buf[sink.used]=0;
	size_t count=0;
	for (size_t i=0;i<sink.used;i++) {
		if (!buf[i] || buf[i]=='\\') return -2;
		if (buf[i]==':') count++;
	}
	if (count!=fields) return -2;
	struct json_tokener *tok=json_tokener_new_ex(8);
	if (!tok) return -1;
	json_tokener_set_flags(tok,JSON_TOKENER_STRICT);
	struct json_object *obj=json_tokener_parse_ex(tok,(char *)buf,sink.used+1);
	int valid=json_tokener_get_error(tok)==json_tokener_success &&
	          obj && json_object_is_type(obj,json_type_object);
	json_tokener_free(tok);
	if (!valid) {
		if (obj) json_object_put(obj);
		return -2;
	}
	*out=obj;
	return 0;
}

static inline int rules_object(struct json_object *obj,int max,struct object_key *key)
{
	struct json_object *size=rules_field(obj,"size",json_type_int);
	const char *hex=rules_string(obj,"sha256");
	if (!size || json_object_get_int64(size)<16 || json_object_get_int64(size)>max ||
	    strlen(hex)!=64 || strspn(hex,"0123456789abcdef")!=64) return 0;
	key->size=json_object_get_int(size);
	memcpy(key->sha256,hex,65);
	return 1;
}

static inline int rules_finish(EVP_MD_CTX *ctx,const char *expected)
{
	unsigned char digest[EVP_MAX_MD_SIZE];
	unsigned len=0;
	char hex[65];
	if (EVP_DigestFinal_ex(ctx,digest,&len)!=1 || len!=32) return -1;
	for (int i=0;i<32;i++) snprintf(hex+2*i,3,"%02x",digest[i]);
	return strcmp(hex,expected) ? -2 : 0;
}

static inline int rules_fetch_object(const char *url,const struct object_key *key,
                                     unsigned char *data,int fd)
{
	struct rules_sink sink={.data=data,.fd=fd,.limit=key->size,.ctx=EVP_MD_CTX_new()};
	if (!sink.ctx) return -1;
	int ret=EVP_DigestInit_ex(sink.ctx,EVP_sha256(),NULL)==1 ? rules_download(url,&sink) : -1;
	if (!ret) ret=sink.used==key->size ? rules_finish(sink.ctx,key->sha256) : -2;
	EVP_MD_CTX_free(sink.ctx);
	return ret;
}
#endif
