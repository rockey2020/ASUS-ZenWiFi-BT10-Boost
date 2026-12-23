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
#define CORE_BASE_SHA "33b4e11316941dc74a06af2140ca2081e6df832b047670ff5aa5feebdf6a0b97"
#define CORE_BASE_SIZE 14532464UL
#define CORE_11410_PROGRAM "661a57d858cfd91d46ab56d03ff9454e1d42fea0706697fd217fbbc80c0d6165"
#define CORE_R16_SHA "5f33cc0f630952d4440ab578e52155c58db344dfaaae1375c91af99ae8f40f4f"
#define CORE_R16_SIZE 23966696UL

/* R16 tar.gz and subsequent XZ caches contain the same executable.
 * Keep the old pin for local restores without lowering the download floor. */
static const struct core_asset core_11410={
	"1.14.10","6987de7ebdf2335cd495ab0cab81695978e94297f3719a112f7beecf40562d6d",
	14543980UL,CORE_11410_PROGRAM
};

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

static inline int core_valid(const struct core_asset *a)
{
	return !a->version[31] && !a->digest[64] &&
		strspn(a->digest,"0123456789abcdef")==64 && !a->program[64] &&
		strspn(a->program,"0123456789abcdef")==64 && a->size && a->size<=CORE_ARCHIVE_MAX &&
		(core_newer(a->version,SB_VERSION) ||
		 (!strcmp(a->version,SB_VERSION) && !strcmp(a->digest,CORE_BASE_SHA) &&
		  !strcmp(a->program,CORE_BASE_PROGRAM) && a->size==CORE_BASE_SIZE));
}

static inline int core_same(const struct core_asset *a, const struct core_asset *b)
{
	return a->size==b->size && !strcmp(a->version,b->version) &&
	       !strcmp(a->digest,b->digest) && !strcmp(a->program,b->program);
}

static inline int core_read(const char *path, struct core_asset *a)
{
	if (!geo_read(path,a,sizeof(*a))) return 0;
	if (core_valid(a)) return 1;
	return (!strcmp(path,CORE_META) || !strcmp(path,CORE_CURRENT)) &&
	       !a->version[31] && !a->digest[64] && !a->program[64] && core_same(a,&core_11410);
}

/* An R16 installation may be booting offline with its original tar.gz.
 * Only accept the exact pinned release and its old native metadata layout.
 * Never send a request for a legacy archive. */
static inline int core_r16_cached(void)
{
	struct { char version[32],digest[65]; unsigned long size; } old;
	struct stat st;
	return geo_private(SB_DIR) && geo_read(CORE_META,&old,sizeof(old)) && !old.version[31] &&
	       !strcmp(old.version,core_11410.version) && !memcmp(old.digest,CORE_R16_SHA,65) &&
	       old.size==CORE_R16_SIZE && !lstat(CORE_R16_CACHE,&st) && S_ISREG(st.st_mode) &&
	       st.st_uid==geteuid() && !(st.st_mode&077) && st.st_nlink==1 && st.st_size==CORE_R16_SIZE;
}

static inline int core_cached(const struct core_asset *a)
{
	struct stat st;
	struct core_asset meta;
	if (core_same(a,&core_11410) && core_r16_cached()) return 1;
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
