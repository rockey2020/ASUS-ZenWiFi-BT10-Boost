/* All executable paths are private and volatile. Only a checked archive is
 * persisted. No URL, path, hash or command is accepted from a web client. */
#ifndef BT10_CORE_STATE_H
#define BT10_CORE_STATE_H
#include "../geo/store.h"
#include "fetch.h"
#include <errno.h>
#include <sys/file.h>

#define CORE_RUN SB_RUNTIME "/core"
#define CORE_LOCK CORE_RUN "/worker.lock"
#define CORE_GATE CORE_RUN "/apply.lock"
#define CORE_STATUS CORE_RUN "/status"
#define CORE_CURRENT CORE_RUN "/current"
#define CORE_LATEST CORE_RUN "/latest"
#define CORE_NEXT CORE_RUN "/candidate"
#define CORE_PREVIOUS CORE_RUN "/previous"
#define CORE_REQUEST CORE_RUN "/activate"
#define CORE_SUCCESS CORE_RUN "/accepted"
#define CORE_REJECT CORE_RUN "/rejected"
#define CORE_CACHE SB_DIR "/core.xz"
#define CORE_R16_CACHE SB_DIR "/core.tar.gz"
#define CORE_META SB_DIR "/core.asset"
#define CORE_META_BUILD SB_DIR "/core.build"
#define CORE_BASE_SHA "14b4b9b4a8a78660f5a2ba0f093e6aafee24e84daa9ad4806f826d329b7947ff"
#define CORE_BASE_SIZE 8551920UL
#define CORE_LEGACY_SHA "6987de7ebdf2335cd495ab0cab81695978e94297f3719a112f7beecf40562d6d"
#define CORE_LEGACY_SIZE 14543980UL
#define CORE_R16_SHA "5f33cc0f630952d4440ab578e52155c58db344dfaaae1375c91af99ae8f40f4f"
#define CORE_R16_SIZE 23966696UL
#ifndef CORE_WORKER
#define CORE_WORKER "/usr/sbin/bt10-core"
#endif
enum core_phase { C_MISSING,C_WAITING,C_DOWNLOADING,C_CHECKING,C_APPLYING,C_READY,C_FAILED };
enum core_error { C_OK,C_NETWORK,C_VERIFY,C_STORAGE,C_MEMORY,C_CHECK,C_BUSY,C_DNS,
                  C_INTERRUPTED,C_ROLLBACK,C_CACHE,C_CLOCK };
struct core_status { int phase, error, progress; int64_t updated; };

static inline int core_parts(const char *s, int parts[3])
{
	for (int i=0; i<3; i++) {
		const char *p=s;
		int value=0;
		while (*s>='0' && *s<='9') {
			if (s-p>=6) return 0;
			value=value*10+(*s++-'0');
		}
		if (s==p || (*p=='0' && s-p>1) || *s!=(i==2 ? 0 : '.')) return 0;
		parts[i]=value;
		s++;
	}
	return 1;
}

static inline int core_newer(const char *a, const char *b)
{
	int x[3],y[3];
	if (!core_parts(a,x) || !core_parts(b,y)) return 0;
	for (int i=0; i<3; i++) if (x[i]!=y[i]) return x[i]>y[i];
	return 0;
}

static inline int core_newer_asset(const struct core_asset *next, const struct core_asset *cur)
{
	return core_newer(next->version, cur->version) ||
	       (!strcmp(next->version, cur->version) && next->build > cur->build);
}

static inline int core_valid(const struct core_asset *a)
{
	if (a->version[31] || a->digest[64] ||
	    strspn(a->digest,"0123456789abcdef")!=64 || a->program[64] ||
	    strspn(a->program,"0123456789abcdef")!=64 || !a->size || a->size>CORE_ARCHIVE_MAX ||
	    a->build>CORE_BUILD_MAX)
		return 0;
	if (a->build == 0) {
		return core_newer(a->version,CORE_LEGACY_VERSION) ||
		       (!strcmp(a->version,CORE_LEGACY_VERSION) &&
		        !strcmp(a->digest,CORE_LEGACY_SHA) &&
		        !strcmp(a->program,CORE_LEGACY_PROGRAM) &&
		        a->size==CORE_LEGACY_SIZE);
	}
	return core_newer(a->version,CORE_BASE_VERSION) ||
	       (!strcmp(a->version,CORE_BASE_VERSION) &&
	        (a->build > CORE_BASE_BUILD ||
	         (a->build == CORE_BASE_BUILD &&
	          !strcmp(a->digest,CORE_BASE_SHA) &&
	          !strcmp(a->program,CORE_BASE_PROGRAM) &&
	          a->size==CORE_BASE_SIZE)));
}

static inline int core_read_build(const char *path, const char digest[65], unsigned int *out_build)
{
	struct stat st;
	char buf[96];
	int fd=open(path,O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);
	if (fd<0) return 0;
	int ok=!fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_uid==geteuid() &&
	       !(st.st_mode&077) && st.st_nlink==1 &&
	       st.st_size>=67 && st.st_size<(off_t)sizeof(buf);
	ssize_t n=ok ? read(fd,buf,(size_t)st.st_size) : -1;
	close(fd);
	if (!ok || n!=(ssize_t)st.st_size) return 0;
	buf[n]=0;
	if (buf[64]!=' ' || memcmp(buf,digest,64)!=0) return 0;
	char *p=buf+65;
	size_t digits=strspn(p,"0123456789");
	if (!digits || digits>6 || (digits>1 && p[0]=='0')) return 0;
	if (p[digits]!='\n' || p[digits+1]!='\0') return 0;
	unsigned long val=strtoul(p,NULL,10);
	if (val>CORE_BUILD_MAX) return 0;
	*out_build=(unsigned int)val;
	return 1;
}

static inline int core_publish_meta(const struct core_asset *a)
{
	struct core_asset_v1 v1={0};
	char line[96];
	int n;
	memcpy(v1.version,a->version,sizeof(v1.version));
	memcpy(v1.digest,a->digest,sizeof(v1.digest));
	v1.size=a->size;
	memcpy(v1.program,a->program,sizeof(v1.program));
	n=snprintf(line,sizeof(line),"%s %u\n",a->digest,a->build);
	if (n<67 || n>=(int)sizeof(line)) return 0;
	return geo_publish(CORE_META,&v1,sizeof(v1)) &&
	       geo_publish(CORE_META_BUILD,line,(size_t)n);
}

static inline int core_read(const char *path, struct core_asset *a)
{
	memset(a, 0, sizeof(*a));
	if (!strcmp(path, CORE_META)) {
		struct core_asset_v1 v1;
		if (geo_read(path, &v1, sizeof(v1))) {
			memcpy(a->version, v1.version, sizeof(v1.version));
			memcpy(a->digest, v1.digest, sizeof(v1.digest));
			a->size = v1.size;
			memcpy(a->program, v1.program, sizeof(v1.program));
			a->build = 0;
			if (sizeof(struct core_asset_v1) == sizeof(*a)) {
				/* On 64-bit test hosts build fits in v1 tail padding; preserve
				 * historical v2 in-struct build if no sidecar core.build matches. */
				struct core_asset v2;
				if (geo_read(path, &v2, sizeof(v2)))
					a->build = v2.build;
			}
			(void)core_read_build(CORE_META_BUILD, a->digest, &a->build);
			return core_valid(a);
		}
		if (sizeof(struct core_asset_v1) != sizeof(*a) && geo_read(path, a, sizeof(*a)))
			return core_valid(a);
		return 0;
	}
	if (geo_read(path, a, sizeof(*a)))
		return core_valid(a);
	if (sizeof(struct core_asset_v1) != sizeof(*a)) {
		struct core_asset_v1 v1;
		if (geo_read(path, &v1, sizeof(v1))) {
			memcpy(a->version, v1.version, sizeof(v1.version));
			memcpy(a->digest, v1.digest, sizeof(v1.digest));
			a->size = v1.size;
			memcpy(a->program, v1.program, sizeof(v1.program));
			a->build = 0;
			return core_valid(a);
		}
	}
	return 0;
}

static inline int core_same(const struct core_asset *a, const struct core_asset *b)
{
	return a->size==b->size && a->build==b->build && !strcmp(a->version,b->version) &&
	       !strcmp(a->digest,b->digest) && !strcmp(a->program,b->program);
}

/* An R16 installation may be booting offline with its original tar.gz.
 * Only accept the exact pinned release and its old native metadata layout.
 * Never send a request for a legacy archive. */
static inline int core_r16_metadata(void)
{
	struct { char version[32],digest[65]; unsigned long size; } old;
	return geo_private(SB_DIR) && geo_read(CORE_META,&old,sizeof(old)) && !old.version[31] &&
	       !strcmp(old.version,CORE_LEGACY_VERSION) && !memcmp(old.digest,CORE_R16_SHA,65) &&
	       old.size==CORE_R16_SIZE;
}

static inline int core_r16_cached(const struct core_asset *a)
{
	struct stat st;
	return a->build==0 && !strcmp(a->version,CORE_LEGACY_VERSION) && core_r16_metadata() &&
	       !lstat(CORE_R16_CACHE,&st) && S_ISREG(st.st_mode) &&
	       st.st_uid==geteuid() && !(st.st_mode&077) && st.st_nlink==1 && st.st_size==CORE_R16_SIZE;
}

static inline int core_cached(const struct core_asset *a)
{
	struct stat st;
	struct core_asset meta;
	if (core_r16_cached(a)) return 1;
	return geo_private(SB_DIR) && core_read(CORE_META,&meta) && core_same(&meta,a) &&
	       !lstat(CORE_CACHE,&st) && S_ISREG(st.st_mode) && st.st_uid==geteuid() &&
	       !(st.st_mode&077) && st.st_size==(off_t)a->size;
}

static inline int core_enter(const char *path)
{
	int fd=open(path,O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
	if (fd<0) return -1;
	if (flock(fd,LOCK_EX|LOCK_NB)) { close(fd); return -1; }
	return fd;
}

static inline int core_busy(void)
{
	int fd=open(CORE_LOCK,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
	if (fd<0) return 0;
	int busy=flock(fd,LOCK_EX|LOCK_NB) && errno==EWOULDBLOCK;
	close(fd);
	return busy;
}
#endif
