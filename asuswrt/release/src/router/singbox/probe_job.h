/* The ASUS web server handles one request at a time. A separate worker owns
 * the network timeout. Only a short-lived status, never credentials or a
 * client-supplied path, crosses the polling interface. Included by config.c. */
#define SB_TEST_STATUS SB_RUNTIME "/test.json"
#define SB_TEST_LOCK SB_RUNTIME "/test.lock"

static int test_uptime(void)
{
	struct timespec now;
	return clock_gettime(CLOCK_MONOTONIC,&now) == 0 ? (int)now.tv_sec : -1;
}

/* The worker publishes its result before exit releases the exclusive lock.
 * A batch can start the next probe as soon as we report completion. */
static int probe_busy(void)
{
	int fd = open(SB_TEST_LOCK,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
	if (fd < 0) return 1;
	int busy = flock(fd,LOCK_SH|LOCK_NB);
	close(fd);
	return busy;
}

static Json *probe_result(Json *request, const char **err)
{
	Json *id = get(request,"id");
	Json *r = read_private_json(SB_TEST_STATUS);
	int now = test_uptime(), start = json_object_get_int(get(r,"started"));
	if (!fields(request,"action id") || !integer(id,1,2147483647) ||
	    !r || json_object_get_int(id) != json_object_get_int(get(r,"id")) ||
	    start < 0 || now < start || now - start > 45) {
		*err = "Test result expired";
	} else if (json_object_get_boolean(get(r,"pending")) || probe_busy()) {
		if (now - start > 15) *err = "Connection test timed out";
		json_object_object_del(r,"latency_ms");
		json_object_object_del(r,"error");
		json_object_object_add(r,"pending",json_object_new_boolean(1));
	} else if (get(r,"error")) {
		*err = json_object_get_int(get(r,"error")) == -2 ?
			"Connection test timed out" : "Connection test failed";
	}
	if (*err) {
		if (r) json_object_put(r);
		return NULL;
	}
	json_object_object_del(r,"started");
	return r;
}

static void probe_worker(Json *job, Json *config, int guard)
{
	sigset_t none;
	int i, fd, elapsed = 0, code;
	/* Do not keep the listening sockets, HTTP stream or profile lock open.
	 * Keep only the flock for this probe until the result is published. */
	if (dup2(guard,3) < 0 || fcntl(3,F_SETFD,FD_CLOEXEC) < 0) _exit(1);
	for (i=4; i<1024; ++i) close(i);
	fd = open("/dev/null",O_RDWR);
	if (fd < 0) _exit(1);
	for (i=0; i<3; ++i) if (dup2(fd,i) < 0) _exit(1);
	if (fd>3) close(fd);
	signal(SIGCHLD,SIG_DFL);
	signal(SIGTERM,SIG_DFL);
	signal(SIGPIPE,SIG_IGN);
	signal(SIGALRM,SIG_DFL);
	sigemptyset(&none);
	sigprocmask(SIG_SETMASK,&none,NULL);
	code = sb_probe(config,&elapsed);
	json_object_object_add(job,"pending",json_object_new_boolean(0));
	json_object_object_add(job,code ? "error" : "latency_ms",json_object_new_int(code ? code : elapsed));
	_exit(replace(SB_TEST_STATUS,job) ? 1 : 0);
}

static Json *start_probe(Json *profile, const char *ip, const char **err)
{
	Json *job = NULL, *config = NULL;
	struct timespec now;
	int id;
	int guard = open(SB_TEST_LOCK,O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
	if (guard < 0 || flock(guard,LOCK_EX|LOCK_NB)) {
		*err = "Test already running";
		goto finish;
	}
	config = runtime(profile,ip);
	if (!config || clock_gettime(CLOCK_MONOTONIC,&now)) {
		*err = "Connection test failed";
		goto finish;
	}
	json_object_object_add(config,"inbounds",json_object_new_array());
	id = 1 + (int)(((unsigned long long)now.tv_sec * 1000000000ULL + now.tv_nsec) % 2147483646U);
	job = json_object_new_object();
	json_object_object_add(job,"id",json_object_new_int(id));
	json_object_object_add(job,"started",json_object_new_int((int)now.tv_sec));
	json_object_object_add(job,"pending",json_object_new_boolean(1));
	if (replace(SB_TEST_STATUS,job)) {
		*err = "Connection test failed";
		goto finish;
	}
	pid_t pid = fork();
	if (pid == 0) probe_worker(job,config,guard);
	if (pid < 0) {
		unlink(SB_TEST_STATUS);
		*err = "Connection test failed";
	}
	json_object_object_del(job,"started");
finish:
	if (guard >= 0) close(guard);
	if (config) json_object_put(config);
	if (*err && job) {
		json_object_put(job);
		return NULL;
	}
	return job;
}
