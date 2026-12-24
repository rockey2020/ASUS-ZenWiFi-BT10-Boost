/* Versioned supplemental rules, distributed as immutable SHA-256 objects.
 * Keep the entire four-file set consistent across CDN caches and failures. */
#include "feeds.h"
#include "cdn.h"
#include <zlib.h>

#define SRS_MAX (2 * 1024 * 1024)
#define EXPANDED_MAX (4 * 1024 * 1024)
struct buffer { unsigned char *data; size_t len; };
static const struct { const char *name; int selector; } files[] = {
	{ "dw-cn.srs", 2 }, { "dw-cnip.srs", 6 }, { "dw-proxy.srs", 2 }, { "ls-cn.srs", 6 }
};
#define FILE_COUNT (sizeof(files)/sizeof(files[0]))

static int metadata(struct json_object *obj,int current,int *next,struct object_key *keys)
{
	struct json_object *rev=rules_field(obj,"revision",json_type_int);
	struct json_object *list=rules_field(obj,"files",json_type_object);
	if (json_object_object_length(obj)!=2 || !rev || json_object_get_int64(rev)<2 ||
	    json_object_get_int64(rev)<current || json_object_get_int64(rev)>INT32_MAX ||
	    !list || json_object_object_length(list)!=(int)FILE_COUNT) return -2;
	for (unsigned i=0;i<FILE_COUNT;i++) {
		struct json_object *item=rules_field(list,files[i].name,json_type_object);
		if (!item || json_object_object_length(item)!=2 ||
		    !rules_object(item,SRS_MAX,&keys[i])) return -2;
	}
	*next=json_object_get_int(rev);
	return 0;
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

/* Compare the manifest to the bytes in the verified active slot, including
 * the offline firmware snapshot. Never hardlink into either writable slot. */
static int reuse(int dir,const char *name,const struct object_key *key,struct buffer *b)
{
	if (dir<0) return 0;
	int fd=openat(dir,name,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
	if (fd<0) return 0;
	struct stat st;
	size_t pos=0;
	if (!fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_size==(off_t)key->size) {
		while (pos<key->size) {
			ssize_t n=read(fd,b->data+pos,key->size-pos);
			if (n<0 && errno==EINTR) continue;
			if (n<=0) break;
			pos+=n;
		}
	}
	close(fd);
	if (pos!=key->size) return 0;
	EVP_MD_CTX *ctx=EVP_MD_CTX_new();
	if (!ctx) return 0;
	int ok=EVP_DigestInit_ex(ctx,EVP_sha256(),NULL)==1 &&
	       EVP_DigestUpdate(ctx,b->data,pos)==1 && !rules_finish(ctx,key->sha256);
	EVP_MD_CTX_free(ctx);
	return ok;
}

int feeds_fetch(const char *stage,const char *active,int current_version,int *new_version)
{
	if (!stage || !new_version || current_version<1) return -1;
	int dir=open(stage,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
	if (dir<0) return -1;
	int ret=-1, revision=0;
	struct stat st;
	if (fstat(dir,&st) || st.st_uid!=geteuid() || (st.st_mode&077) ||
	    curl_global_init(CURL_GLOBAL_DEFAULT)) goto done;
	struct object_key keys[FILE_COUNT];
	struct json_object *obj=NULL;
	ret=rules_manifest(RULES_CDN "feeds.json",14,&obj);
	if (!ret) {
		ret=metadata(obj,current_version,&revision,keys);
		json_object_put(obj);
	}
	if (ret) goto cleanup;
	struct buffer b={.data=malloc(SRS_MAX)};
	if (!b.data) { ret=-1; goto cleanup; }
	int src=active ? open(active,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC) : -1;
	unsigned i=0;
	int changed=0;
	while (i<FILE_COUNT) {
		const struct object_key *key=&keys[i];
		b.len=key->size;
		if (!reuse(src,files[i].name,key,&b)) {
			if (revision==current_version) { ret=-2; break; }
			char url[sizeof(RULES_CDN "feeds/.srs")+64];
			snprintf(url,sizeof(url),RULES_CDN "feeds/%s.srs",key->sha256);
			ret=rules_fetch_object(url,key,b.data,-1);
			if (ret) break;
			changed=1;
		}
		if (!valid_srs(&b,files[i].selector)) { ret=-2; break; }
		ret=save(dir,files[i].name,&b);
		if (ret) break;
		i++;
	}
	if (src>=0) close(src);
	if (!ret) {
		*new_version=revision;
		if (!changed) ret=1;
	}
	if (ret) while (i) unlinkat(dir,files[--i].name,0);
	free(b.data);
cleanup:
	curl_global_cleanup();
done:
	close(dir);
	return ret;
}
