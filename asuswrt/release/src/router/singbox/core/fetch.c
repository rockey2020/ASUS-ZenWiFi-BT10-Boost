/* BT10 sing-box release client. The API supplies a version, byte count and
 * digest only. No user or metadata URL is ever used for a request. */
#include "fetch.h"
#include <curl/curl.h>
#include <errno.h>
#include <json.h>
#include <openssl/evp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#ifndef CORE_CA_FILE
#define CORE_CA_FILE "/rom/etc/ssl/certs/ca-certificates.crt"
#endif
/* Only the small distribution branch is served. Release attachments are
 * not repository files, and the upstream gzip exceeds the CDN file limit. */
#define RELEASE_BASE "https://cdn.jsdelivr.net/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/"
#define RELEASE_API RELEASE_BASE "latest-neon.json"
#define LEGACY_RELEASE_API RELEASE_BASE "latest.json"
#define FILE_NAME "sing-box-%s-bt10.%u-linux-armv7.xz"
#define LEGACY_FILE_NAME "sing-box-%s-linux-armv7.xz"
#define META_LIMIT 2048
#define ARCHIVE_LIMIT CORE_ARCHIVE_MAX

static int valid_version(const char *p)
{
	for (int i=0; i<3; ++i) {
		size_t n=strspn(p,"0123456789");
		if (!n || n>6 || (n>1 && *p=='0')) return 0;
		p+=n;
		if (i!=2 && *p++!='.') return 0;
	}
	return !*p;
}

static int valid_digest(const char *p)
{
	return strlen(p)==64 && strspn(p,"0123456789abcdef")==64;
}

static struct json_object *field(struct json_object *o, const char *name, enum json_type type)
{
	struct json_object *v=NULL;
	return o && json_object_is_type(o,json_type_object) &&
	       json_object_object_get_ex(o,name,&v) && v && json_object_is_type(v,type) ? v : NULL;
}

static const char *string(struct json_object *o, const char *name)
{
	struct json_object *v=field(o,name,json_type_string);
	if (!v) return "";
	const char *p=json_object_get_string(v);
	return p && strlen(p)==(size_t)json_object_get_string_len(v) ? p : "";
}

static int describe(struct json_object *release, struct core_asset *out, int legacy)
{
	const char *version=string(release,"version");
	const char *digest=string(release,"sha256");
	const char *program=string(release,"program_sha256");
	struct json_object *size=field(release,"size",json_type_int);
	struct json_object *build=legacy ? NULL : field(release,"build",json_type_int);
	if (!valid_version(version) || !valid_digest(digest) || !valid_digest(program) ||
	    !size || json_object_get_int64(size)<=0 || json_object_get_int64(size)>(int64_t)ARCHIVE_LIMIT ||
	    strcmp(string(release,"arch"),"linux-armv7") || strcmp(string(release,"format"),"xz"))
		return -2;
	if (legacy) {
		if (json_object_object_length(release)!=6) return -2;
	} else {
		if (!build || json_object_get_int64(build)<1 ||
		    json_object_get_int64(build)>(int64_t)CORE_BUILD_MAX ||
		    json_object_object_length(release)!=7) return -2;
	}
	struct core_asset a={0};
	strcpy(a.version,version);
	strcpy(a.digest,digest);
	strcpy(a.program,program);
	a.size=(unsigned long)json_object_get_int64(size);
	a.build=legacy ? 0U : (unsigned int)json_object_get_int64(build);
	*out=a;
	return 0;
}

struct sink {
	CURL *curl;
	char *metadata;
	int fd, invalid, percent, http_err;
	long http_code;
	size_t used, limit;
	EVP_MD_CTX *sha;
	void (*report)(int);
};

static size_t receive(char *bytes, size_t size, size_t count, void *data)
{
	struct sink *s=data;
	long code=0;
	if (!size || count>(s->limit-s->used)/size) {
		s->invalid=1;
		return 0;
	}
	size_t n=size*count;
	if (curl_easy_getinfo(s->curl,CURLINFO_RESPONSE_CODE,&code)) return 0;
	if (code!=200) return 0;
	if (s->metadata) {
		if (memchr(bytes,0,n)) {
			s->invalid=1;
			return 0;
		}
		memcpy(s->metadata+s->used,bytes,n);
	} else {
		size_t pos=0;
		while (pos<n) {
			ssize_t w=write(s->fd,bytes+pos,n-pos);
			if (w<0 && errno==EINTR) continue;
			if (w<=0) return 0;
			pos+=w;
		}
		if (!EVP_DigestUpdate(s->sha,bytes,n)) return 0;
	}
	s->used+=n;
	if (s->report) {
		int percent=(int)(s->used*99/s->limit);
		if (percent>s->percent) {
			s->percent=percent;
			s->report(percent);
		}
	}
	return n;
}

/* During recovery, an enabled profile blocks DNS until sing-box runs.
 * Abort any resolver cache miss before a DNS packet can be emitted. */
static int no_lookup(void *resolver, void *reserved, void *data)
{
	(void)resolver;
	(void)reserved;
	(void)data;
	return 1;
}

static int transfer(const char *url, struct sink *s, int bootstrap)
{
	if (curl_global_init(CURL_GLOBAL_DEFAULT)) return -1;
	int ret=-1;
	struct curl_slist *hosts=NULL;
	CURL *c=s->curl=curl_easy_init();
	if (!c) goto done;
	if (bootstrap) {
		hosts=curl_slist_append(NULL,"cdn.jsdelivr.net:443:104.16.179.112,104.16.180.112");
		if (!hosts ||
		    curl_easy_setopt(c,CURLOPT_RESOLVE,hosts) ||
		    curl_easy_setopt(c,CURLOPT_IPRESOLVE,CURL_IPRESOLVE_V4) ||
		    curl_easy_setopt(c,CURLOPT_RESOLVER_START_FUNCTION,no_lookup)) goto done;
	}
	/* The router builds libcurl without proxy support. On hosts with proxy
	 * support, ignore environment variables as well. */
	CURLcode proxy=curl_easy_setopt(c,CURLOPT_PROXY,"");
	if ((proxy!=CURLE_OK && proxy!=CURLE_NOT_BUILT_IN && proxy!=CURLE_UNKNOWN_OPTION) ||
	    curl_easy_setopt(c,CURLOPT_URL,url) ||
	    curl_easy_setopt(c,CURLOPT_PROTOCOLS_STR,"https") ||
	    curl_easy_setopt(c,CURLOPT_FOLLOWLOCATION,0L) ||
	    curl_easy_setopt(c,CURLOPT_CAINFO,CORE_CA_FILE) ||
	    curl_easy_setopt(c,CURLOPT_CAPATH,(char *)NULL) ||
	    curl_easy_setopt(c,CURLOPT_SSL_VERIFYPEER,1L) ||
	    curl_easy_setopt(c,CURLOPT_SSL_VERIFYHOST,2L) ||
	    curl_easy_setopt(c,CURLOPT_CONNECTTIMEOUT,10L) ||
	    curl_easy_setopt(c,CURLOPT_TIMEOUT,s->metadata ? 20L : 120L) ||
	    curl_easy_setopt(c,CURLOPT_MAXFILESIZE,(long)s->limit) ||
	    curl_easy_setopt(c,CURLOPT_FAILONERROR,1L) ||
	    curl_easy_setopt(c,CURLOPT_USERAGENT,"BT10-Boost/1.0") ||
	    curl_easy_setopt(c,CURLOPT_WRITEFUNCTION,receive) ||
	    curl_easy_setopt(c,CURLOPT_WRITEDATA,s)) goto done;

	long code=0;
	CURLcode err=curl_easy_perform(c);
	if (curl_easy_getinfo(c,CURLINFO_RESPONSE_CODE,&code)==CURLE_OK)
		s->http_code=code;
	s->http_err=(err==CURLE_HTTP_RETURNED_ERROR);
	if (err==CURLE_FILESIZE_EXCEEDED || err==CURLE_PARTIAL_FILE || s->invalid)
		ret=-2;
	else if (!err && s->http_code==200 && s->used)
		ret=0;
done:
	if (c) curl_easy_cleanup(c);
	curl_slist_free_all(hosts);
	curl_global_cleanup();
	return ret;
}

int core_latest(struct core_asset *out, int bootstrap)
{
	if (!out) return -2;
	struct sink s={.limit=META_LIMIT,.metadata=malloc(META_LIMIT+1)};
	if (!s.metadata) return -1;
	int legacy=0;
	int ret=transfer(RELEASE_API,&s,bootstrap);
	/* Fall back to legacy latest.json ONLY on a clean HTTP 404 from latest-neon.json. */
	if (ret==-1 && s.http_err && !s.invalid && s.http_code==404) {
		s.used=0;
		s.invalid=0;
		s.http_code=0;
		s.http_err=0;
		legacy=1;
		ret=transfer(LEGACY_RELEASE_API,&s,bootstrap);
	}
	if (!ret) {
		s.metadata[s.used]=0;
		struct json_tokener *tok=json_tokener_new_ex(16);
		if (tok) {
			json_tokener_set_flags(tok,JSON_TOKENER_STRICT);
			struct json_object *o=json_tokener_parse_ex(tok,s.metadata,s.used+1);
			ret=o && json_tokener_get_error(tok)==json_tokener_success ? describe(o,out,legacy) : -2;
			if (o) json_object_put(o);
			json_tokener_free(tok);
		} else ret=-1;
	}
	free(s.metadata);
	return ret;
}

static int fetch(const struct core_asset *a, int fd, void (*progress)(int), int bootstrap)
{
	if (!a || !memchr(a->version,0,sizeof(a->version)) || !valid_version(a->version) ||
	    a->digest[64] || !valid_digest(a->digest) || !a->size || a->size>ARCHIVE_LIMIT ||
	    a->build>CORE_BUILD_MAX) return -2;
	struct stat st;
	if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size || lseek(fd,0,SEEK_CUR)!=0) return -1;
	char url[224];
	if (a->build > 0)
		snprintf(url,sizeof(url),RELEASE_BASE FILE_NAME,a->version,a->build);
	else
		snprintf(url,sizeof(url),RELEASE_BASE LEGACY_FILE_NAME,a->version);
	struct sink s={.fd=fd,.limit=a->size,.sha=EVP_MD_CTX_new(),.report=progress};
	if (!s.sha) return -1;
	int ret=EVP_DigestInit_ex(s.sha,EVP_sha256(),NULL)==1 ? transfer(url,&s,bootstrap) : -1;
	if (!ret) {
		unsigned char hash[EVP_MAX_MD_SIZE];
		unsigned len=0;
		char hex[65];
		ret=-2;
		if (s.used==s.limit && EVP_DigestFinal_ex(s.sha,hash,&len)==1 && len==32) {
			for (unsigned i=0; i<len; ++i) snprintf(hex+i*2,3,"%02x",hash[i]);
			if (!strcmp(hex,a->digest)) {
				if (progress) progress(100);
				ret=0;
			}
		}
	}
	EVP_MD_CTX_free(s.sha);
	return ret;
}

int core_fetch(const struct core_asset *a, int fd, void (*progress)(int))
{
	return fetch(a,fd,progress,0);
}

int core_bootstrap(const struct core_asset *a, int fd, void (*progress)(int))
{
	return fetch(a,fd,progress,1);
}
