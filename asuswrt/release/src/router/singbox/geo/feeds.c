/* Only the named upstream files can reach the staging directory. URLs in
 * GitHub metadata are never used for requests. */
#include "feeds.h"
#include <curl/curl.h>
#include <errno.h>
#include <fcntl.h>
#include <json.h>
#include <openssl/evp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>

#ifndef GEO_CA_FILE
#define GEO_CA_FILE "/rom/etc/ssl/certs/ca-certificates.crt"
#endif
#define DW_REPO "DustinWin/ruleset_geodata"
#define DW_TAG "sing-box-ruleset"
#define DW_API "https://api.github.com/repos/" DW_REPO "/releases/tags/" DW_TAG
#define DW_RAW "https://raw.githubusercontent.com/" DW_REPO "/" DW_TAG "/"
#define LS_API "https://api.github.com/repos/Loyalsoldier/geoip/contents/srs/cn.srs?ref=release"
#define LS_RAW "https://raw.githubusercontent.com/Loyalsoldier/geoip/release/srs/cn.srs"
#define META_MAX (512 * 1024)
#define SRS_MAX (2 * 1024 * 1024)
#define EXPANDED_MAX (4 * 1024 * 1024)

struct file {
	const char *name, *url;
	int selector;
};

static const struct file files[] = {
	{ "dw-cn.srs",    DW_RAW "cn.srs",    2 },
	{ "dw-cnip.srs",  DW_RAW "cnip.srs",  6 },
	{ "dw-proxy.srs", DW_RAW "proxy.srs", 2 },
	{ "ls-cn.srs",    LS_RAW,               6 }
};
#define DW_COUNT 3
#define FILE_COUNT (sizeof(files)/sizeof(files[0]))

struct expected { size_t len; char digest[65]; };
struct buffer { unsigned char *data; size_t len, max; };

static size_t receive(char *bytes, size_t size, size_t count, void *opaque)
{
	struct buffer *b=opaque;
	if (!size || count>(b->max-b->len)/size) return 0;
	size_t n=size*count;
	memcpy(b->data+b->len,bytes,n);
	b->len+=n;
	b->data[b->len]=0;
	return n;
}

/* Get raw branch files rather than following GitHub asset redirects.
 * A release in progress may not match the branch yet. Reject that batch. */
static int download(const char *url, struct buffer *b)
{
	b->len=0;
	long code=0;
	CURL *c=curl_easy_init();
	if (!c) return -1;
	CURLcode proxy=curl_easy_setopt(c,CURLOPT_PROXY,"");
	int failed=(proxy!=CURLE_OK && proxy!=CURLE_NOT_BUILT_IN && proxy!=CURLE_UNKNOWN_OPTION) ||
		curl_easy_setopt(c,CURLOPT_URL,url) ||
		curl_easy_setopt(c,CURLOPT_PROTOCOLS_STR,"https") ||
		curl_easy_setopt(c,CURLOPT_FOLLOWLOCATION,0L) ||
		curl_easy_setopt(c,CURLOPT_CAINFO,GEO_CA_FILE) ||
		curl_easy_setopt(c,CURLOPT_CAPATH,(char *)NULL) ||
		curl_easy_setopt(c,CURLOPT_SSL_VERIFYPEER,1L) ||
		curl_easy_setopt(c,CURLOPT_SSL_VERIFYHOST,2L) ||
		curl_easy_setopt(c,CURLOPT_CONNECTTIMEOUT,8L) ||
		curl_easy_setopt(c,CURLOPT_TIMEOUT,20L) ||
		curl_easy_setopt(c,CURLOPT_MAXFILESIZE,(long)b->max) ||
		curl_easy_setopt(c,CURLOPT_FAILONERROR,1L) ||
		curl_easy_setopt(c,CURLOPT_USERAGENT,"BT10-Boost/1.0") ||
		curl_easy_setopt(c,CURLOPT_WRITEFUNCTION,receive) ||
		curl_easy_setopt(c,CURLOPT_WRITEDATA,b) ||
		curl_easy_perform(c) || curl_easy_getinfo(c,CURLINFO_RESPONSE_CODE,&code);
	curl_easy_cleanup(c);
	return failed || code!=200 || !b->len ? -1 : 0;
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
	const char *s=json_object_get_string(v);
	return s && strlen(s)==(size_t)json_object_get_string_len(v) ? s : "";
}

/* Bind release asset names to the SHA-256 digests published by GitHub.
 * The release branch publishes a Git blob ID instead for Loyalsoldier. */
static int describe(struct json_object *o, int dw, struct expected *e)
{
	struct json_object *size=field(o,"size",json_type_int);
	const char *sum=string(o,dw ? "digest" : "sha");
	if (dw) {
		if (strncmp(sum,"sha256:",7)) return -2;
		sum+=7;
	}
	size_t len=dw ? 64 : 40;
	if (!size || e->len || json_object_get_int64(size)<16 || json_object_get_int64(size)>SRS_MAX ||
	    strlen(sum)!=len || strspn(sum,"0123456789abcdef")!=len) return -2;
	e->len=json_object_get_int(size);
	memcpy(e->digest,sum,len+1);
	return 0;
}

static int metadata(struct buffer *b, int dw, struct expected *e)
{
	if (memchr(b->data,0,b->len)) return -2;
	struct json_tokener *tok=json_tokener_new_ex(12);
	if (!tok) return -1;
	json_tokener_set_flags(tok,JSON_TOKENER_STRICT);
	struct json_object *obj=json_tokener_parse_ex(tok,(char *)b->data,b->len+1);
	int valid=obj && json_tokener_get_error(tok)==json_tokener_success;
	json_tokener_free(tok);
	int ret=-2;
	if (!valid) goto finish;
	if (dw) {
		struct json_object *list=field(obj,"assets",json_type_array);
		if (!list || strcmp(string(obj,"tag_name"),DW_TAG)) goto finish;
		size_t count=json_object_array_length(list);
		for (size_t i=0;i<count;i++) {
			struct json_object *item=json_object_array_get_idx(list,i);
			for (unsigned j=0;j<DW_COUNT;j++) {
				if (strcmp(string(item,"name"),files[j].name+3)) continue;
				if (describe(item,1,&e[j])) goto finish;
			}
		}
		for (unsigned j=0;j<DW_COUNT;j++) if (!e[j].len) goto finish;
		ret=0;
	} else if (!strcmp(string(obj,"type"),"file") && !strcmp(string(obj,"path"),"srs/cn.srs") &&
	           !strcmp(string(obj,"download_url"),LS_RAW)) {
		ret=describe(obj,0,&e[DW_COUNT]);
	}
finish:
	if (obj) json_object_put(obj);
	return ret;
}

static int checksum(const struct buffer *b, int dw, const struct expected *e)
{
	if (b->len!=e->len) return 0;
	unsigned char digest[EVP_MAX_MD_SIZE];
	unsigned size=0;
	char prefix[32], hex[2*EVP_MAX_MD_SIZE+1];
	int n=snprintf(prefix,sizeof(prefix),"blob %zu",b->len);
	EVP_MD_CTX *ctx=EVP_MD_CTX_new();
	if (!ctx) return 0;
	int ok=EVP_DigestInit_ex(ctx,dw ? EVP_sha256() : EVP_sha1(),NULL)==1 &&
		(dw || EVP_DigestUpdate(ctx,prefix,n+1)==1) &&
		EVP_DigestUpdate(ctx,b->data,b->len)==1 && EVP_DigestFinal_ex(ctx,digest,&size)==1;
	EVP_MD_CTX_free(ctx);
	if (!ok) return 0;
	for (unsigned i=0;i<size;i++) snprintf(hex+i*2,3,"%02x",digest[i]);
	return !strcmp(hex,e->digest);
}

/* Bound expansion before invoking sing-box. Expect a single default rule
 * beginning with either a domain matcher (2) or destination IP set (6). */
static int valid_srs(struct buffer *b, int selector)
{
	if (b->len<16 || memcmp(b->data,"SRS",3) || !b->data[3] || b->data[3]>2) return 0;
	z_stream s={.next_in=b->data+4,.avail_in=b->len-4};
	if (inflateInit(&s)!=Z_OK) return 0;
	unsigned char block[8192];
	int code=Z_OK;
	while (code==Z_OK && s.total_out<=EXPANDED_MAX) {
		int first=!s.total_out;
		s.next_out=block;
		s.avail_out=sizeof(block);
		code=inflate(&s,Z_NO_FLUSH);
		if (first && (s.total_out<3 || block[0]!=1 || block[1]!=0 || block[2]!=selector)) {
			code=Z_DATA_ERROR;
			break;
		}
	}
	int ok=code==Z_STREAM_END && !s.avail_in && s.total_out<=EXPANDED_MAX;
	return inflateEnd(&s)==Z_OK && ok;
}

static int save(int dir, const char *name, const struct buffer *b)
{
	int fd=openat(dir,name,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
	if (fd<0) return -1;
	size_t pos=0;
	while (pos<b->len) {
		ssize_t n=write(fd,b->data+pos,b->len-pos);
		if (n<0 && errno==EINTR) continue;
		if (n<=0) break;
		pos+=n;
	}
	if (!close(fd) && pos==b->len) return 0;
	unlinkat(dir,name,0);
	return -1;
}

int feeds_fetch(const char *stage)
{
	if (!stage) return -1;
	int dir=open(stage,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
	if (dir<0) return -1;
	int ret=-1;
	struct stat st;
	if (fstat(dir,&st) || st.st_uid!=geteuid() || (st.st_mode&077) ||
	    curl_global_init(CURL_GLOBAL_DEFAULT)) goto done;
	struct buffer b={.data=malloc(SRS_MAX+1),.max=META_MAX};
	if (b.data) {
		struct expected e[FILE_COUNT]={0};
		ret=download(DW_API,&b);
		if (!ret) ret=metadata(&b,1,e);
		if (!ret) ret=download(LS_API,&b);
		if (!ret) ret=metadata(&b,0,e);
		b.max=SRS_MAX;
		unsigned i=0;
		while (!ret && i<FILE_COUNT) {
			ret=download(files[i].url,&b);
			if (!ret && (!checksum(&b,i<DW_COUNT,&e[i]) || !valid_srs(&b,files[i].selector)))
				ret=-2;
			if (!ret) ret=save(dir,files[i].name,&b);
			if (!ret) i++;
		}
		if (ret) while (i) unlinkat(dir,files[--i].name,0);
		free(b.data);
	}
	curl_global_cleanup();
done:
	close(dir);
	return ret;
}
