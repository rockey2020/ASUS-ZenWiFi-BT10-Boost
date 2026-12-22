/* Included by config.c. The same non-blocking lock serializes watchdog and
 * authenticated UI requests without locking normal profile edits or probes. */
static struct geo_status geo_last(int feeds)
{
	const char *file=feeds ? FEEDS_STATUS : GEO_STATUS;
	struct geo_status status;
	if (!geo_read(file,&status,sizeof(status)) ||
	    status.state<GEO_IDLE || status.state>GEO_WAITING ||
	    status.error<GEO_OK || status.error>GEO_INTERRUPTED)
		return (struct geo_status){0};
	if (status.state==GEO_UPDATING) {
		int fd=open(feeds ? FEEDS_LOCK : GEO_LOCK,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
		if (fd<0 || !flock(fd,LOCK_EX|LOCK_NB)) {
			/* Re-read under lock: completion may have raced the first read. */
			struct geo_status done;
			if (fd>=0 && geo_read(file,&done,sizeof(done)) &&
			    done.state>=GEO_CURRENT && done.state<=GEO_FAILED &&
			    done.error>=GEO_OK && done.error<=GEO_INTERRUPTED)
				status=done;
			else {
				status.state=GEO_FAILED;
				status.error=GEO_INTERRUPTED;
			}
		}
		if (fd>=0) close(fd);
	}
	return status;
}

static Json *geo_info(int feeds)
{
	static const char *const states[]={"idle","updating","current","updated","failed","waiting"};
	static const char *const errors[]={"","clock","download","verify","convert","storage",
		"install","check","interrupted"};
	char version[13];
	/* Workers publish the active slot before reporting success. Read the
	 * status first so a completion cannot be paired with the old slot. */
	struct geo_status last=geo_last(feeds);
	struct geo_marker active=feeds ? feeds_active(0) : geo_active(0);
	if (feeds) feeds_version(version,active);
	else geo_name(version,active.version);
	Json *o=json_object_new_object();
	json_object_object_add(o,"version",json_object_new_string(version));
	json_object_object_add(o,"source",json_object_new_string(active.slot<0 ? "builtin" : "jffs"));
	json_object_object_add(o,"state",json_object_new_string(states[last.state]));
	json_object_object_add(o,"checked",json_object_new_int64(last.checked));
	json_object_object_add(o,"error",json_object_new_string(errors[last.error]));
	return o;
}

static void geo_exec(int guard, int feeds)
{
	/* Pass the flock across exec. Close the web request, listening sockets
	 * and any other inherited descriptors before accessing the network. */
	if (dup2(guard,0)<0 || fcntl(0,F_SETFD,0)<0) _exit(1);
	int fd=open("/dev/null",O_WRONLY);
	if (fd<0 || dup2(fd,1)<0 || dup2(fd,2)<0) _exit(1);
	for (int i=3;i<1024;i++) close(i);
	signal(SIGCHLD,SIG_DFL);
	signal(SIGALRM,SIG_DFL);
	signal(SIGTERM,SIG_DFL);
	signal(SIGPIPE,SIG_IGN);
	sigset_t mask;
	sigemptyset(&mask);
	sigprocmask(SIG_SETMASK,&mask,NULL);
	execl(GEO_WORKER,"bt10-geo-update",feeds ? "--feeds" : (char *)NULL,(char *)NULL);
	_exit(1);
}

static const char *geo_launch(int automatic, int feeds)
{
	const char *file=feeds ? FEEDS_STATUS : GEO_STATUS;
	const char *err="Could not start IP database update";
	if (!private_dir(SB_RUNTIME)) return err;
	int guard=open(feeds ? FEEDS_LOCK : GEO_LOCK,O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
	if (guard<0) return err;
	if (flock(guard,LOCK_EX|LOCK_NB)) {
		close(guard);
		return "Update in progress";
	}
	time_t now=time(NULL);
	struct geo_status last;
	if (automatic && geo_read(file,&last,sizeof(last)) &&
	    last.checked>0 && last.checked<=now && now-last.checked<86400 &&
	    last.error!=GEO_CLOCK) {
		close(guard);
		return NULL;
	}
	struct geo_status pending={.checked=now,.state=GEO_UPDATING};
	if (geo_publish(file,&pending,sizeof(pending))) {
		pid_t pid=fork();
		if (!pid) geo_exec(guard,feeds);
		if (pid>0) err=NULL;
	}
	close(guard);
	return err;
}

void sb_geo_schedule(int feeds)
{
	/* Called only after the ASUS clock is synchronized, on an active
	 * regional profile. Avoid any network access from the watchdog. */
	static time_t next;
	time_t now=time(NULL);
	if (now<next && next-now<=60) return;
	next=now+60;
	if (geo_month(now)>=GEO_BUILTIN) {
		geo_launch(1,0);
		if (feeds) geo_launch(1,1);
	}
}
