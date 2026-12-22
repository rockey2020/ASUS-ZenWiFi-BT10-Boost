/* Shared by the GeoIP worker, httpd and rc. All on-disk paths are fixed.
 * The version marker commits a complete, immutable slot in a single rename. */
#ifndef BT10_GEO_STORE_H
#define BT10_GEO_STORE_H
#include "../config.h"
#include "regions.h"
#include <fcntl.h>
#include <openssl/evp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define GEO_BUILTIN 202612
#define GEO_SLOT_A SB_DIR "/geo-a"
#define GEO_SLOT_B SB_DIR "/geo-b"
#define GEO_MARKER SB_DIR "/geo.active"
#define GEO_LOCK SB_RUNTIME "/geo.lock"
#define GEO_STATUS SB_RUNTIME "/geo.status"
#ifndef GEO_WORKER
#define GEO_WORKER "/usr/sbin/bt10-geo-update"
#endif
#ifndef SB_GEO_DIR
#define SB_GEO_DIR "/usr/share/sing-box/geo"
#endif

enum geo_state { GEO_IDLE, GEO_UPDATING, GEO_CURRENT, GEO_UPDATED, GEO_FAILED, GEO_WAITING };
enum geo_error { GEO_OK, GEO_CLOCK, GEO_DOWNLOAD, GEO_VERIFY, GEO_CONVERT, GEO_STORAGE,
                 GEO_INSTALL, GEO_CHECK, GEO_INTERRUPTED };
struct geo_status { int64_t checked; int32_t state, error; };
struct geo_marker { int32_t version, slot; unsigned char digest[32]; };

static inline int geo_month(time_t now)
{
	struct tm t;
	if (!gmtime_r(&now,&t) || t.tm_year < 126 || t.tm_year > 199) return 0;
	return (1900+t.tm_year)*100+t.tm_mon+1;
}

static inline void geo_name(char name[8], int version)
{
	snprintf(name,8,"%04u-%02u",(unsigned)version/100%10000,(unsigned)version%100);
}

static inline const char *geo_slot(int slot)
{
	return slot ? GEO_SLOT_B : GEO_SLOT_A;
}

static inline int geo_private(const char *dir)
{
	struct stat st;
	return !lstat(dir,&st) && S_ISDIR(st.st_mode) && st.st_uid==geteuid() && !(st.st_mode&077);
}

static inline int geo_read(const char *path, void *buf, size_t len)
{
	struct stat st;
	int fd = open(path,O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);
	if (fd<0) return 0;
	int ok = !fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_uid==geteuid() &&
		!(st.st_mode&077) && st.st_size==(off_t)len && read(fd,buf,len)==(ssize_t)len;
	close(fd);
	return ok;
}

static inline int geo_publish(const char *path, const void *buf, size_t len)
{
	char tmp[512];
	if (snprintf(tmp,sizeof(tmp),"%s.XXXXXX",path)>=(int)sizeof(tmp)) return 0;
	int fd = mkstemp(tmp);
	if (fd<0) return 0;
	int ok = write(fd,buf,len)==(ssize_t)len && !fsync(fd);
	if (close(fd) || !ok || rename(tmp,path)) {
		unlink(tmp);
		return 0;
	}
	return 1;
}

/* Hash the complete ordered set, including file boundaries. Cache verification
 * in each reader, never across reboots. The installer also verifies the copy. */
static inline int geo_digest(const char *dir, const struct geo_marker *id, unsigned char digest[32])
{
	EVP_MD_CTX *ctx = EVP_MD_CTX_new();
	unsigned char buf[4096];
	char path[512];
	int ok = ctx && EVP_DigestInit_ex(ctx,EVP_sha256(),NULL)==1 &&
		EVP_DigestUpdate(ctx,&id->version,sizeof(id->version))==1 &&
		EVP_DigestUpdate(ctx,&id->slot,sizeof(id->slot))==1;
	for (const char *p=SB_REGIONS; ok && *p; p+=p[2] ? 3 : 2) {
		if (snprintf(path,sizeof(path),"%s/%.2s.srs",dir,p)>=(int)sizeof(path)) {
			ok=0;
			break;
		}
		int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
		if (fd<0) { ok=0; break; }
		struct stat st;
		ok = !fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_uid==geteuid() &&
			st.st_size>4 && st.st_size<=12*1024*1024;
		if (ok) {
			uint32_t size=st.st_size;
			ok = EVP_DigestUpdate(ctx,p,2)==1 && EVP_DigestUpdate(ctx,&size,sizeof(size))==1;
			while (ok && size) {
				ssize_t n=read(fd,buf,size<sizeof(buf)?size:sizeof(buf));
				ok=n>0 && EVP_DigestUpdate(ctx,buf,n)==1;
				if (ok) size-=n;
			}
		}
		close(fd);
	}
	ok=ok && EVP_DigestFinal_ex(ctx,digest,NULL)==1;
	EVP_MD_CTX_free(ctx);
	return ok;
}

static inline struct geo_marker geo_active(int recheck)
{
	static struct geo_marker cached;
	static time_t verified;
	time_t now=time(NULL);
	struct geo_marker m;
	unsigned char digest[32];
	if (geo_private(SB_DIR) && geo_read(GEO_MARKER,&m,sizeof(m)) &&
	    m.version>GEO_BUILTIN && m.version<=209912 && m.version%100>=1 &&
	    m.version%100<=12 && (m.slot==0 || m.slot==1) && geo_private(geo_slot(m.slot))) {
		if (!recheck && verified<=now && now-verified<3600 && !memcmp(&cached,&m,sizeof(m)))
			return m;
		if (geo_digest(geo_slot(m.slot),&m,digest) && !memcmp(digest,m.digest,32)) {
			verified=now;
			cached=m;
			return m;
		}
	}
	cached=(struct geo_marker){.version=GEO_BUILTIN,.slot=-1};
	return cached;
}
#endif
