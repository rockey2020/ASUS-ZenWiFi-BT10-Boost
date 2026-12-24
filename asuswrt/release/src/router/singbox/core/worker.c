/* Short-lived BT10 worker. It can only install an official ARMv7 release.
 * No web input controls destinations, executables, download URLs or digests. */
#include "state.h"
#include "unpack.h"
#include <signal.h>
#include <sys/statvfs.h>
#include <sys/wait.h>
#include <syslog.h>

#define MIB (1024UL*1024)
#define ARCHIVE CORE_RUN "/download"
#define SPARE CORE_RUN "/saved-cache"
#define PENDING CORE_CACHE ".next"
#define CONFIG_LOCK SB_RUNTIME "/lock"
#define VERSION_OUTPUT CORE_RUN "/version-output"

static const struct core_asset r16={CORE_BASE_VERSION,CORE_R16_SHA,CORE_R16_SIZE,CORE_BASE_PROGRAM};
int core_unpack_r16(const char *,const char *,const struct core_asset *);

static void publish(int phase, int error, int progress)
{
	struct core_status s={phase,error,progress,time(NULL)};
	geo_publish(CORE_STATUS,&s,sizeof(s));
}

static void progress(int percent)
{
	publish(C_DOWNLOADING,C_OK,percent);
}

static int enough_memory(unsigned long mib)
{
	FILE *fp=fopen("/proc/meminfo","r");
	if (!fp) return 0;
	unsigned long kb=0;
	char line[128];
	while (fgets(line,sizeof(line),fp))
		if (sscanf(line,"MemAvailable: %lu kB",&kb)==1) break;
	fclose(fp);
	return kb>=mib*1024;
}

static int safe_archive(const char *path, struct stat *st)
{
	return !lstat(path,st) && S_ISREG(st->st_mode) && st->st_uid==geteuid() &&
	       !(st->st_mode&077) && st->st_nlink==1 && st->st_size>0 && st->st_size<=(off_t)(32*MIB);
}

static int copy_file(const char *from, const char *to)
{
	int in=open(from,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
	if (in<0) return 0;
	int out=open(to,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
	int ok=out>=0;
	char buf[32768];
	while (ok) {
		ssize_t n=read(in,buf,sizeof(buf));
		if (!n) break;
		ok=n>0 && write(out,buf,n)==n;
	}
	close(in);
	if (out>=0) {
		if (ok && fsync(out)) ok=0;
		if (close(out)) ok=0;
		if (!ok) unlink(to);
	}
	return ok;
}

static int cache_root(void)
{
	struct stat st, parent;
	if (lstat(SB_ROOT "/jffs",&st) || !S_ISDIR(st.st_mode) || st.st_uid!=geteuid()) return 0;
#ifndef CORE_TEST_FS
	if (stat("/",&parent) || st.st_dev==parent.st_dev ||
	    stat(CORE_RUN,&parent) || st.st_dev==parent.st_dev) return 0;
#else
	(void)parent;
#endif
	return (!mkdir(SB_DIR,0700) || errno==EEXIST) && geo_private(SB_DIR);
}

/* Check for 8 MiB of headroom for rule updates. If two archives won't
 * fit, reclaim the old one only after a successful live
 * trial, keeping a temporary RAM backup until the new copy is synced. */
static int persist(const struct core_asset *a)
{
	struct statvfs fs;
	struct stat st;
	if (!cache_root()) return 0;
	unlink(PENDING);
	if (statvfs(SB_DIR,&fs)) return 0;
	uint64_t avail=(uint64_t)fs.f_bavail*fs.f_frsize;
	int moved=0;
	const char *old=core_r16_cached(&r16) ? CORE_R16_CACHE : CORE_CACHE;
	if (avail<a->size+8*MIB) {
		if (!safe_archive(old,&st) || avail+st.st_size<a->size+8*MIB ||
		    !enough_memory(48) || !copy_file(old,SPARE) || unlink(old)) return 0;
		moved=1;
	}
	int ok=copy_file(ARCHIVE,PENDING) && !rename(PENDING,CORE_CACHE);
	if (!ok) {
		unlink(PENDING);
		if (moved) copy_file(SPARE,old);
	} else {
		ok=geo_publish(CORE_META,a,sizeof(*a));
		if (ok) unlink(CORE_R16_CACHE);
	}
	int fd=open(SB_DIR,O_DIRECTORY|O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
	if (fd<0) return 0;
	if (fsync(fd)) ok=0;
	close(fd);
	return ok;
}

static int validate_command(const char *config, const char *version)
{
	int fd=-1;
	if (!config) {
		unlink(VERSION_OUTPUT);
		fd=open(VERSION_OUTPUT,O_RDWR|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
		if (fd<0) return 0;
		unlink(VERSION_OUTPUT);
	}
	pid_t pid=fork();
	if (pid==0) {
		close(STDIN_FILENO);
		alarm(20);
		if (config) execl(CORE_NEXT,"sing-box","check","-c",config,(char *)NULL);
		else if (dup2(fd,STDOUT_FILENO)>=0) execl(CORE_NEXT,"sing-box","version",(char *)NULL);
		_exit(127);
	}
	int status=0;
	pid_t child;
	do child=pid>0 ? waitpid(pid,&status,0) : -1; while (pid>0 && child<0 && errno==EINTR);
	int ok=child>0 && WIFEXITED(status) && !WEXITSTATUS(status);
	if (fd>=0) {
		char expected[80],out[2048];
		snprintf(expected,sizeof(expected),"sing-box version %s\n",version);
		ssize_t n=pread(fd,out,sizeof(out)-1,0);
		close(fd);
		if (n<=0) return 0;
		out[n]=0;
		ok=ok && !strncmp(out,expected,strlen(expected)) && strstr(out," linux/arm\n") &&
		   strstr(out,"with_quic") && strstr(out,"with_utls");
	}
	return ok;
}

static int trial(const struct core_asset *a)
{
	/* The watchdog routes this request to PID 1. Stop and restore are
	 * serialized with all firmware service restarts, including LAN rebinds. */
	unlink(CORE_SUCCESS);
	unlink(CORE_REJECT);
	if (!geo_publish(CORE_REQUEST,a,sizeof(*a))) return C_MEMORY;
	for (int i=0;i<700 && !access(CORE_REQUEST,F_OK);i++) usleep(100000);
	int lock=open(CORE_GATE,O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
	if (lock<0 || flock(lock,LOCK_EX)) {
		if (lock>=0) close(lock);
		return C_INTERRUPTED;
	}
	unlink(CORE_REQUEST);
	struct core_asset reply;
	int ret=core_read(CORE_SUCCESS,&reply) && core_same(a,&reply) ? C_OK :
	        !access(CORE_REJECT,F_OK) ? C_ROLLBACK : C_INTERRUPTED;
	close(lock);
	return ret;
}

static int activate(const struct core_asset *a, int upgrade)
{
	publish(C_CHECKING,C_OK,100);
	if (!validate_command(NULL,a->version)) return C_CHECK;
	int guard=-1;
	for (int i=0; i<50 && (guard=core_enter(CONFIG_LOCK))<0; ++i) usleep(20000);
	if (guard<0) return C_BUSY;
	int error=C_OK;
	if (upgrade && ((!access(SB_CONFIG,F_OK) && !validate_command(SB_CONFIG,NULL)) ||
	                (!access(SB_SERVER_CONFIG,F_OK) && !validate_command(SB_SERVER_CONFIG,NULL))))
		error=C_CHECK;
	else {
		publish(C_APPLYING,C_OK,100);
		if (upgrade) error=trial(a);
		/* On first install the executable is the commit marker. A crash
		 * before the rename leaves the watchdog free to retry. For a
		 * live upgrade PID 1 commits the metadata as part of the trial. */
		else if (!geo_publish(CORE_CURRENT,a,sizeof(*a))) error=C_MEMORY;
		else if (rename(CORE_NEXT,SB_BINARY)) {
			unlink(CORE_CURRENT);
			error=C_MEMORY;
		}
	}
	close(guard);
	return error;
}

static int read_latest(struct core_asset *asset, int bootstrap)
{
	int rc=core_latest(asset,bootstrap);
	if (rc) return rc==-2 ? C_VERIFY : bootstrap ? C_DNS : C_NETWORK;
	return core_valid(asset) ? C_OK : C_VERIFY;
}

static int manage(const char *mode, const char *version)
{
	struct core_asset active={0}, a={0}, latest={0};
	int installed=!access(SB_BINARY,X_OK);
	int upgrade=!strcmp(mode,"--upgrade");
	int bootstrap=!strcmp(mode,"--bootstrap");
	int fresh=0;
	if (installed && !core_read(CORE_CURRENT,&active)) return C_VERIFY;
	if (upgrade || !strcmp(mode,"--check")) {
		if (!installed) return C_CHECK;
		if (upgrade && (!version || !core_read(CORE_LATEST,&a) ||
		    strcmp(version,a.version) || !core_newer(version,active.version))) return C_VERIFY;
		int rc=read_latest(&latest,0);
		if (rc) return rc;
		if (core_newer(active.version,latest.version) ||
		    (!strcmp(latest.version,active.version) && !core_same(&active,&latest))) return C_VERIFY;
		if (upgrade && !core_same(&a,&latest)) {
			unlink(CORE_LATEST);
			return C_VERIFY;
		}
		if (!geo_publish(CORE_LATEST,&latest,sizeof(latest))) return C_MEMORY;
		if (!upgrade) return C_OK;
	} else if (installed) {
		if (core_cached(&active)) return C_OK;
		a=active;
	} else {
		/* A reboot does not require a working clock, WAN or DNS. A corrupt
		 * cache is never executed. Re-fetch the last trusted release. */
		int legacy=0;
		if (!geo_private(SB_DIR) || !core_read(CORE_META,&a)) {
			/* A valid R16 record identifies the equivalent XZ release
			 * even if the original tarball needs to be replaced. */
			legacy=core_r16_metadata();
			if (legacy) a=(struct core_asset){CORE_BASE_VERSION,CORE_BASE_SHA,CORE_BASE_SIZE,CORE_BASE_PROGRAM};
			else fresh=1;
		}
		struct stat st;
		const char *cached=legacy ? CORE_R16_CACHE : CORE_CACHE;
		if (!fresh && core_cached(&a) && safe_archive(cached,&st)) {
			if (!enough_memory(112)) return C_MEMORY;
			int rc=legacy ? core_unpack_r16(cached,CORE_NEXT,&r16) : core_unpack(cached,CORE_NEXT,&a);
			if (!rc) return activate(&a,0);
			if (rc==-1) return C_MEMORY;
			/* A corrupt archive must not satisfy a later "cached" test
			 * simply because its size still matches the release. */
			unlink(cached);
		}
		if (!strcmp(mode,"--restore")) return C_CLOCK;
	}
	if (time(NULL)<1767225600) return C_CLOCK;
	if (!enough_memory(installed && !upgrade ? 48 : 144)) return C_MEMORY;
	if (fresh) {
		/* Only a new install follows the manifest. A cache repair must
		 * never silently upgrade an existing installation. */
		int rc=read_latest(&a,bootstrap);
		if (rc) return rc;
		if (!geo_publish(CORE_LATEST,&a,sizeof(a))) return C_MEMORY;
	}
	int fd=open(ARCHIVE,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
	if (fd<0) return C_MEMORY;
	progress(0);
	int ret=(bootstrap ? core_bootstrap : core_fetch)(&a,fd,progress);
	if (close(fd)) return C_MEMORY;
	if (ret) return ret==-2 ? C_VERIFY : bootstrap ? C_DNS : C_NETWORK;
	if (!installed || upgrade) {
		publish(C_CHECKING,C_OK,100);
		int rc=core_unpack(ARCHIVE,CORE_NEXT,&a);
		if (rc) return rc==-2 ? C_VERIFY : C_MEMORY;
		rc=activate(&a,upgrade);
		if (rc) return rc;
	}
	return persist(&a) ? C_OK : C_CACHE;
}

static void clean(void)
{
	unlink(ARCHIVE);
	unlink(SPARE);
	unlink(CORE_NEXT);
	unlink(CORE_REQUEST);
	unlink(CORE_SUCCESS);
	unlink(CORE_REJECT);
}

int main(int argc, char **argv)
{
	if (!((argc==3 && !strcmp(argv[1],"--upgrade")) ||
	    (argc==2 && (!strcmp(argv[1],"--install") || !strcmp(argv[1],"--bootstrap") ||
	                 !strcmp(argv[1],"--restore") || !strcmp(argv[1],"--check"))))) return 2;
	struct stat guard, path;
	if (!geo_private(SB_RUNTIME) || !geo_private(CORE_RUN) || fstat(0,&guard) ||
	    lstat(CORE_LOCK,&path) || !S_ISREG(guard.st_mode) || guard.st_dev!=path.st_dev ||
	    guard.st_ino!=path.st_ino || flock(0,LOCK_EX|LOCK_NB)) return 2;
	umask(077);
	alarm(480);
	nice(5);
	int gate=core_enter(CORE_GATE);
	if (gate<0) return 1;
	clean();
	close(gate);
	int ret=manage(argv[1],argc==3 ? argv[2] : NULL);
	clean();
	if (ret) syslog(LOG_WARNING,"BT10: sing-box core operation returned %d",ret);
	publish(ret==C_CLOCK ? C_WAITING : ret && ret!=C_CACHE ? C_FAILED : C_READY,
	        ret,ret && ret!=C_CACHE ? 0 : 100);
	return ret && ret!=C_CACHE ? 1 : 0;
}
