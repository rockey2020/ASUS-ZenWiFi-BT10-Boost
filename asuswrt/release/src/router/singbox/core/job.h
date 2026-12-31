/* Included by config.c in both httpd and rc. Network and decompression work
 * always takes place outside httpd, watchdog and PID 1. */
#include "state.h"

static Json *core_info(void)
{
	static const char *const phases[]={"missing","waiting","downloading","checking","applying","ready","failed"};
	static const char *const errors[]={"","network","verify","storage","memory","check","busy","dns",
		"interrupted","rollback","cache","clock"};
	struct core_asset current, latest;
	struct core_status state={0};
	int dir=geo_private(SB_RUNTIME) && geo_private(CORE_RUN);
	int installed=dir && !access(SB_BINARY,X_OK) && core_read(CORE_CURRENT,&current);
	int has_latest=dir && core_read(CORE_LATEST,&latest);
	if (!dir || !geo_read(CORE_STATUS,&state,sizeof(state)) ||
	    state.phase<0 || state.phase>C_FAILED || state.error<0 || state.error>C_CLOCK ||
	    state.progress<0 || state.progress>100)
		state=(struct core_status){.phase=installed ? C_READY : C_MISSING};
	if (state.phase>=C_DOWNLOADING && state.phase<=C_APPLYING && !core_busy()) {
		struct core_status saved;
		if (geo_read(CORE_STATUS,&saved,sizeof(saved)) && saved.phase>=C_READY &&
		    saved.phase<=C_FAILED && saved.error>=0 && saved.error<=C_CLOCK)
			state=saved;
		else state=(struct core_status){.phase=C_FAILED,.error=C_INTERRUPTED};
	}
	if (!installed && state.phase==C_READY) state=(struct core_status){.phase=C_MISSING};
	Json *o=json_object_new_object();
	json_object_object_add(o,"version",json_object_new_string(installed ? current.version : ""));
	json_object_object_add(o,"build",json_object_new_int(installed ? (int)current.build : 0));
	json_object_object_add(o,"latest",json_object_new_string(has_latest ? latest.version : ""));
	json_object_object_add(o,"latest_build",json_object_new_int(has_latest ? (int)latest.build : 0));
	json_object_object_add(o,"cached",json_object_new_boolean(installed && core_cached(&current)));
	json_object_object_add(o,"state",json_object_new_string(phases[state.phase]));
	json_object_object_add(o,"error",json_object_new_string(errors[state.error]));
	json_object_object_add(o,"progress",json_object_new_int(state.progress));
	return o;
}

/* Check only the volatile manifest. A successful check or upgrade replaces
 * it atomically. Failed requests leave the verified offer available for a
 * manual retry, which always revalidates it before downloading anything. */
static int core_check_due(void)
{
	time_t now=time(NULL);
	struct stat st;
	struct core_status last;
	struct core_asset latest;
	if (geo_read(CORE_STATUS,&last,sizeof(last)) && last.phase!=C_READY &&
	    last.updated>0 && last.updated<=now && now-last.updated<3600) return 0;
	return lstat(CORE_LATEST,&st) || st.st_mtime<=0 || st.st_mtime>now ||
	       now-st.st_mtime>=86400 || !core_read(CORE_LATEST,&latest);
}

static int core_spawn_locked(int fd, const char *mode, const char *arg1, const char *arg2)
{
	struct core_status state={.phase=C_CHECKING,.updated=time(NULL)};
	if (!geo_publish(CORE_STATUS,&state,sizeof(state))) return 0;
	pid_t pid=fork();
	if (!pid) {
		if (dup2(fd,0)<0 || fcntl(0,F_SETFD,0)<0) _exit(1);
		int null=open("/dev/null",O_WRONLY);
		if (null<0 || dup2(null,1)<0 || dup2(null,2)<0) _exit(1);
		for (int i=3;i<1024;i++) close(i);
		signal(SIGCHLD,SIG_DFL);
		signal(SIGTERM,SIG_DFL);
		signal(SIGALRM,SIG_DFL);
		signal(SIGPIPE,SIG_IGN);
		sigset_t mask;
		sigemptyset(&mask);
		sigprocmask(SIG_SETMASK,&mask,NULL);
		execl(CORE_WORKER,"bt10-core",mode,arg1,arg2,(char *)NULL);
		_exit(127);
	}
	return pid>0;
}

static const char *core_launch_build(const char *mode, const char *version, int want_build, int scheduled_check)
{
	const char *error="Core update unavailable";
	if (!private_dir(SB_RUNTIME) || !private_dir(CORE_RUN)) return error;
	/* Invalidate an interrupted worker's trial before a new lock owner can
	 * be mistaken for it by a delayed PID 1 notification. */
	int gate=core_enter(CORE_GATE);
	if (gate<0) return "Core update busy";
	int fd=core_enter(CORE_LOCK);
	if (fd>=0) unlink(CORE_REQUEST);
	close(gate);
	if (fd<0) return "Core update busy";
	struct core_asset current, latest;
	int installed=!access(SB_BINARY,X_OK) && core_read(CORE_CURRENT,&current);
	char build_buf[16];
	const char *build_arg=NULL;
	if (version) {
		if (!installed || !core_read(CORE_LATEST,&latest) ||
		    strcmp(latest.version,version) || !core_newer_asset(&latest,&current) ||
		    (want_build > 0 && latest.build != (unsigned int)want_build)) {
			error="Check for a new version first";
			goto done;
		}
		if (latest.build > 0) {
			snprintf(build_buf,sizeof(build_buf),"%u",latest.build);
			build_arg=build_buf;
		}
	}
	if (!strcmp(mode,"--check") && !installed) {
		error="Install sing-box first";
		goto done;
	}
	/* Recheck under the worker lock in case a manual update just finished. */
	if (scheduled_check && !core_check_due()) {
		error=NULL;
		goto done;
	}
	if (!installed && !strcmp(mode,"--install") && sb_dns_mode()!=0) mode="--bootstrap";
	if (installed && !strcmp(mode,"--install") && core_cached(&current)) {
		error=NULL;
		goto done;
	}
	if (core_spawn_locked(fd,mode,version,build_arg)) error=NULL;
done:
	close(fd);
	return error;
}

static const char *core_launch(const char *mode, const char *version, int scheduled_check)
{
	return core_launch_build(mode,version,0,scheduled_check);
}

static const char *core_action(Json *p, const char *action)
{
	if (!strcmp(action,"core_upgrade")) {
		Json *b = get(p,"build");
		int want_build = 0;
		if (b) {
			if (!fields(p,"action version build") || !text_ok(get(p,"version"),31) ||
			    !integer(b,1,(int)CORE_BUILD_MAX))
				return "Invalid core update";
			want_build = number(p,"build");
		} else if (!fields(p,"action version") || !text_ok(get(p,"version"),31)) {
			return "Invalid core update";
		}
		return core_launch_build("--upgrade",str(p,"version"),want_build,0);
	}
	if (!fields(p,"action")) return "Invalid core update";
	return core_launch(!strcmp(action,"core_check") ? "--check" : "--install",NULL,0);
}

void sb_core_schedule(int synced)
{
	static time_t polled;
	time_t now=time(NULL);
	if (!access(SB_BINARY,X_OK)) {
		if (!synced || !geo_month(now) ||
		    (polled<=now && now-polled<60)) return;
		polled=now;
		core_launch("--check",NULL,1);
		return;
	}
	if (core_busy()) return;
	struct core_status last;
	int seen=geo_read(CORE_STATUS,&last,sizeof(last));
	if (seen && last.updated<=now && now-last.updated<300 &&
	    (last.phase!=C_WAITING || !synced)) return;
	core_launch(synced ? "--install" : "--restore",NULL,0);
}
