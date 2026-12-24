/* BT10-only asynchronous worker. No URLs, paths or commands come from the UI. */
#include "store.h"
#include "convert.h"
#include "fetch.h"
#include "feeds.h"
#include <errno.h>
#include <signal.h>
#include <sys/file.h>
#include <sys/statvfs.h>
#include <sys/wait.h>
#include <syslog.h>

#define ARCHIVE SB_RUNTIME "/country.csv.gz"
/* One exec per job. Distinct slots, locks and status keep both update
 * schedules independent even when one source is offline. */
struct collection {
	const char *names, *stage, *check, *marker, *lock, *status;
};
static const struct collection dbip={
	SB_REGIONS, SB_RUNTIME "/geo-stage", SB_RUNTIME "/geo-check.json",
	GEO_MARKER, GEO_LOCK, GEO_STATUS
};
static const struct collection extra={
	SB_FEEDS, SB_RUNTIME "/feeds-stage", SB_RUNTIME "/feeds-check.json",
	FEEDS_MARKER, FEEDS_LOCK, FEEDS_STATUS
};
static const struct collection *job;

static int ensure_dir(const char *dir)
{
	return (!mkdir(dir,0700) || errno==EEXIST) && geo_private(dir);
}

/* Never recurse or follow directory links. Only touch our known file names. */
static int clear_sets(const char *dir)
{
	if (!geo_private(dir)) return 0;
	int fd=open(dir,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
	if (fd<0) return 0;
	int ok=1;
	for (const char *p=job->names; *p; p=set_next(p)) {
		char name[16];
		set_name(name,p);
		if (unlinkat(fd,name,0) && errno!=ENOENT) ok=0;
	}
	close(fd);
	return ok;
}

/* sing-box opens all local sets during check. This validation is independent
 * of the current user profile and never binds listeners or starts a proxy. */
static int check_batch(const char *codes, const char *end)
{
	FILE *fp=fopen(job->check,"wx");
	if (!fp) return 0;
	fputs("{\"route\":{\"rule_set\":[",fp);
	for (const char *p=codes; p<end; p=set_next(p))
		fprintf(fp,"%s{\"type\":\"local\",\"format\":\"binary\",\"tag\":\"%.*s\","
		        "\"path\":\"%s/%.*s.srs\"}",p==codes ? "" : ",",(int)strcspn(p," "),p,
		        job->stage,(int)strcspn(p," "),p);
	fputs("]}}",fp);
	int bad=ferror(fp);
	if (fclose(fp) || bad) return 0;
	pid_t pid=fork();
	if (!pid) {
		close(STDIN_FILENO);
		alarm(60);
		execl(SB_BINARY,"sing-box","check","-c",job->check,(char *)NULL);
		_exit(127);
	}
	if (pid<0) return 0;
	int status;
	while (waitpid(pid,&status,0)<0) if (errno!=EINTR) return 0;
	return WIFEXITED(status) && !WEXITSTATUS(status);
}

/* Avoid loading the entire world's ranges alongside an active proxy. */
static int check_sets(void)
{
	const char *start=job->names;
	while (*start) {
		const char *end=start;
		off_t size=0;
		do {
			char path[512];
			struct stat st;
			snprintf(path,sizeof(path),"%s/%.*s.srs",job->stage,(int)strcspn(end," "),end);
			if (lstat(path,&st) || !S_ISREG(st.st_mode)) return 0;
			if (size && size+st.st_size>768*1024) break;
			size+=st.st_size;
			end=set_next(end);
		} while (*end);
		if (!check_batch(start,end) || unlink(job->check)) return 0;
		start=end;
	}
	return 1;
}

static int copy_set(const char *name, int dir)
{
	char src[512];
	snprintf(src,sizeof(src),"%s/%s",job->stage,name);
	int in=open(src,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
	if (in<0) return 0;
	int out=openat(dir,name,O_CREAT|O_EXCL|O_WRONLY|O_CLOEXEC|O_NOFOLLOW,0600);
	int ok=out>=0;
	char buf[8192];
	while (ok) {
		ssize_t n=read(in,buf,sizeof(buf));
		if (!n) break;
		ok=n>0 && write(out,buf,n)==n;
	}
	close(in);
	if (out>=0) {
		if (fsync(out)) ok=0;
		if (close(out)) ok=0;
	}
	return ok;
}

static int install_sets(struct geo_marker *next)
{
	const char *dest=job==&extra ? feeds_slot(next->slot) : geo_slot(next->slot);
	struct statvfs fs;
	if (!ensure_dir(SB_DIR) || !ensure_dir(dest) || !clear_sets(dest) ||
	    statvfs(dest,&fs) || (uint64_t)fs.f_bavail*fs.f_frsize < 8*1024*1024)
		return GEO_STORAGE;
	int dir=open(dest,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
	if (dir<0) return GEO_INSTALL;
	int ok=1;
	for (const char *p=job->names; ok && *p; p=set_next(p)) {
		char name[16];
		set_name(name,p);
		ok=copy_set(name,dir);
	}
	if (fsync(dir)) ok=0;
	close(dir);
	unsigned char digest[32];
	if (!ok || !geo_digest(dest,job==&extra ? NULL : next,digest) || memcmp(next->digest,digest,sizeof(digest)) ||
	    !geo_publish(job->marker,next,sizeof(*next))) {
		clear_sets(dest);
		return GEO_INSTALL;
	}
	/* After rename the commit is visible. Never remove the new slot even if
	 * the filesystem cannot provide directory fsync on this device. */
	dir=open(SB_DIR,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
	if (dir>=0) { fsync(dir); close(dir); }
	return GEO_OK;
}

static int update(int *state)
{
	struct geo_marker current=job==&extra ? feeds_active(1) : geo_active(1);
	int month=geo_month(time(NULL));
	if (month<GEO_BUILTIN || (job==&dbip && month<current.version)) return GEO_CLOCK;
	if (job==&dbip && month==current.version) {
		*state=GEO_CURRENT;
		return GEO_OK;
	}
	if (!ensure_dir(job->stage) || !clear_sets(job->stage)) return GEO_STORAGE;
	struct geo_marker next={.version=job==&extra ? 1 : month,.slot=0};
	/* Even a temporarily unreadable collection must not become our staging
	 * slot. Only a missing marker permits choosing the initial slot. */
	struct geo_marker raw={0};
	struct stat st;
	if (!lstat(job->marker,&st)) {
		if (!geo_private(SB_DIR) || !geo_read(job->marker,&raw,sizeof(raw)) ||
		    (raw.slot!=0 && raw.slot!=1 && !(job==&extra && raw.slot==-1))) return GEO_STORAGE;
		next.slot=raw.slot==0;
	} else if (errno!=ENOENT) return GEO_STORAGE;
	int ret;
	if (job==&extra) {
		int revision;
		ret=feeds_fetch(job->stage,feeds_slot(current.slot),current.version,&revision);
		if (ret>=0 && raw.version>revision) return GEO_VERIFY;
		if (ret==1) {
			/* A -> B -> A can skip B entirely. Remember the highest
			 * verified revision even when no rule bytes changed. */
			if (revision>current.version) {
				current.version=revision;
				if (!ensure_dir(SB_DIR) ||
				    !geo_publish(job->marker,&current,sizeof(current))) return GEO_INSTALL;
			}
			*state=GEO_CURRENT;
			return GEO_OK;
		}
		if (!ret) next.version=revision;
		if (ret) return ret==-2 ? GEO_VERIFY : GEO_DOWNLOAD;
		if (!geo_digest(job->stage,NULL,next.digest)) return GEO_CHECK;
		if (!memcmp(current.digest,next.digest,sizeof(next.digest))) {
			*state=GEO_CURRENT;
			return GEO_OK;
		}
	} else {
		unsigned char expected[20], actual[20];
		char version[8];
		geo_name(version,month);
		ret=geo_fetch(version,ARCHIVE,expected);
		if (ret) return ret==-2 ? GEO_VERIFY : GEO_DOWNLOAD;
		if (geo_convert(ARCHIVE,job->stage,actual)) return GEO_CONVERT;
		unlink(ARCHIVE);
		if (memcmp(expected,actual,sizeof(actual))) return GEO_VERIFY;
	}
	if (job==&dbip && !geo_digest(job->stage,&next,next.digest)) return GEO_CHECK;
	if (!check_sets()) return GEO_CHECK;
	if (geo_month(time(NULL))!=month) return GEO_CLOCK;
	ret=install_sets(&next);
	if (!ret) *state=GEO_UPDATED;
	return ret;
}

int main(int argc, char **argv)
{
	if (argc==1) job=&dbip;
	else if (argc==2 && !strcmp(argv[1],"--feeds")) job=&extra;
	else return 2;
	/* The caller owns the lock before forking and passes it as fd 0. */
	struct stat guard, path;
	if (!geo_private(SB_RUNTIME) || fstat(0,&guard) || lstat(job->lock,&path) ||
	    !S_ISREG(guard.st_mode) || guard.st_dev!=path.st_dev || guard.st_ino!=path.st_ino ||
	    flock(0,LOCK_EX|LOCK_NB)) return 2;
	umask(077);
	alarm(300);
	nice(10);
	if (job==&dbip) unlink(ARCHIVE);
	unlink(job->check);
	int state=GEO_FAILED;
	int error=update(&state);
	if (job==&dbip) unlink(ARCHIVE);
	unlink(job->check);
	if (clear_sets(job->stage)) rmdir(job->stage);
	struct geo_status result={.checked=time(NULL),.state=state,.error=error};
	const char *what=job==&extra ? "DustinWin/Loyalsoldier" : "DB-IP";
	if (error) syslog(LOG_WARNING,"BT10: %s update failed (%d), previous rules retained",what,error);
	else if (state==GEO_UPDATED) syslog(LOG_INFO,"BT10: installed %s rules",what);
	return geo_publish(job->status,&result,sizeof(result)) && !error ? 0 : 1;
}
