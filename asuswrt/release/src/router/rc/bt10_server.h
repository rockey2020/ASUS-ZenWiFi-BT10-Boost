/* Included by bt10_singbox.c. This service owns a separate process, lock,
 * volatile state and IPv4 INPUT chain. It never changes routing or NAT. */
#define SRV_LOCK "bt10_sbserver"
#define SRV_INPUT "BT10_SB_SRV"
#define SRV_RULES SB_SERVER_DIR "/rules"

struct srv_instance {
	struct sb_server_live live; /* httpd reads only this prefix. */
	struct sb_server_plan plan;
	struct in_addr ip, mask, wan;
	unsigned lan_index, wan_index; /* SO_BINDTODEVICE uses ifindex, e.g. recreated PPP links. */
	char wan_if[IFNAMSIZ];
};

static int srv_read(struct srv_instance *s)
{
	return f_read(SB_SERVER_STATE, s, sizeof(*s)) == sizeof(*s) && s->live.pid > 1 &&
	       s->plan.count > 0 && s->plan.count <= SB_SERVER_MAX;
}

/* WAN may be disconnected or reconnecting through another device. Do not
 * guess an address from a secondary interface or fall back to INADDR_ANY. */
static int srv_wan(struct srv_instance *s, const struct ifaddrs *list)
{
	int unit = wan_primary_ifunit(), len;
	const char *device;
	char name[IFNAMSIZ];
	struct in_addr addr;
	unsigned first, index;

	if (unit < WAN_UNIT_FIRST || unit >= WAN_UNIT_MAX || !is_wan_connect(unit) ||
	    !(device = get_wan_ifname(unit)))
		return 0;
	len = snprintf(name, sizeof(name), "%s", device);
	if (len < 1 || len >= sizeof(name) || !strcmp(name, "lo") || !strcmp(name, "br0") ||
	    strspn(name, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-") != strlen(name) ||
	    !(index = if_nametoindex(name)) ||
	    inet_pton(AF_INET, get_wanip(), &addr) != 1 || addr.s_addr == s->ip.s_addr)
		return 0;
	first = ntohl(addr.s_addr) >> 24;
	if (!first || first == 127 || first >= 224)
		return 0;
	for (; list; list = list->ifa_next) {
		if (list->ifa_addr && list->ifa_addr->sa_family == AF_INET && (list->ifa_flags & IFF_UP) &&
		    !strcmp(name, list->ifa_name) &&
		    ((struct sockaddr_in *)list->ifa_addr)->sin_addr.s_addr == addr.s_addr) {
			strcpy(s->wan_if, name);
			s->wan_index = index;
			s->wan = addr;
			return 1;
		}
	}
	return 0;
}

static int srv_wanted(struct srv_instance *s)
{
	struct ifaddrs *list, *it;
	int i, lan = 0, wan = 0;

	if (!f_exists(SB_SERVER_PROFILE) || !sb_lan(&s->ip, &s->mask) || !(s->lan_index = if_nametoindex("br0")) ||
	    sb_server_settings(&s->plan) || s->plan.count < 1 || s->plan.count > SB_SERVER_MAX ||
	    getifaddrs(&list))
		return 0;
	for (it = list; it && !sb_on_bridge(it, s->ip, s->mask); it = it->ifa_next)
		;
	if (it) {
		for (i = 0; i < s->plan.count; ++i) {
			if (s->plan.entries[i].wan) wan = 1;
			else lan = 1;
		}
		s->live.revision = s->plan.revision;
		s->live.wan_ready = wan && srv_wan(s, list);
	}
	freeifaddrs(list);
	return lan || s->live.wan_ready;
}

/* ASUS may DNAT the WAN management port before INPUT, so a successful
 * bind alone cannot detect that conflict. Check for changes during reloads. */
static int srv_conflict(const struct srv_instance *s)
{
	int i;
	for (i = 0; i < s->plan.count; ++i) {
		const struct sb_server_port *e = &s->plan.entries[i];
		int p = e->port;
		if (e->wan && !s->live.wan_ready)
			continue;
		if (p < 1024 || p > 65535 || p == SB_TRANSPARENT_PORT || (!e->tcp && !e->udp))
			return 1;
		if (e->tcp && (p == nvram_get_int("http_lanport") || p == nvram_get_int("https_lanport") ||
		    (nvram_get_int("sshd_enable") && p == nvram_get_int("sshd_port")) ||
		    (e->wan && nvram_get_int("misc_http_x") &&
		     (p == (nvram_get_int("misc_httpport_x") ?: 8080) ||
		      p == (nvram_get_int("misc_httpsport_x") ?: 8443)))))
			return 1;
	}
	return 0;
}

static int srv_same(const struct srv_instance *a, const struct srv_instance *b)
{
	return !memcmp(&a->plan, &b->plan, sizeof(a->plan)) && a->ip.s_addr == b->ip.s_addr &&
	       a->lan_index == b->lan_index && a->wan_index == b->wan_index &&
	       a->mask.s_addr == b->mask.s_addr && a->live.wan_ready == b->live.wan_ready &&
	       a->wan.s_addr == b->wan.s_addr && !memcmp(a->wan_if, b->wan_if, sizeof(a->wan_if));
}

static int srv_ready(const struct srv_instance *s)
{
	char addr[9];
	int i;
	pid_t pid = s->live.pid;

	if (!sb_process(pid, SB_SERVER_CONFIG))
		return 0;
	for (i = 0; i < s->plan.count; ++i) {
		const struct sb_server_port *e = &s->plan.entries[i];
		if (e->wan && !s->live.wan_ready)
			continue;
		snprintf(addr, sizeof(addr), "%08X", e->wan ? s->wan.s_addr : s->ip.s_addr);
		if ((e->tcp && !sb_socket(pid, "/proc/net/tcp", addr, e->port, 10)) ||
		    (e->udp && !sb_socket(pid, "/proc/net/udp", addr, e->port, 7)))
			return 0;
	}
	return 1;
}

static void srv_clear(void)
{
	eval("iptables", "-F", SRV_INPUT);
	eval("iptables", "-D", "INPUT", "-j", SRV_INPUT);
	eval("iptables", "-X", SRV_INPUT);
}

static int srv_apply(const struct srv_instance *s)
{
	char ip[INET_ADDRSTRLEN], mask[INET_ADDRSTRLEN], wan[INET_ADDRSTRLEN];
	FILE *fp;
	int i, udp, ret;

	if (srv_conflict(s) || !srv_ready(s) ||
	    !inet_ntop(AF_INET, &s->ip, ip, sizeof(ip)) ||
	    !inet_ntop(AF_INET, &s->mask, mask, sizeof(mask)) ||
	    !inet_ntop(AF_INET, &s->wan, wan, sizeof(wan)) || !(fp = fopen(SRV_RULES, "w")))
		return -1;
	fprintf(fp, "*filter\n:" SRV_INPUT " - [0:0]\n");
	for (i = 0; i < s->plan.count; ++i) {
		const struct sb_server_port *e = &s->plan.entries[i];
		if (e->wan && !s->live.wan_ready)
			continue;
		for (udp = 0; udp <= 1; ++udp) {
			const char *dest = e->wan ? wan : ip;
			const char *proto = udp ? "udp" : "tcp";
			if (!(udp ? e->udp : e->tcp))
				continue;
			fprintf(fp, "-A " SRV_INPUT " -i %s ", e->wan ? s->wan_if : "br0");
			if (!e->wan)
				fprintf(fp, "-s %s/%s ", ip, mask);
			fprintf(fp, "-d %s -p %s --dport %d -j ACCEPT\n", dest, proto, e->port);
			fprintf(fp, "-A " SRV_INPUT " -d %s -p %s --dport %d -j DROP\n", dest, proto, e->port);
		}
	}
	if (eval("iptables", "-C", "INPUT", "-j", SRV_INPUT))
		fprintf(fp, "-I INPUT -j " SRV_INPUT "\n");
	fprintf(fp, "COMMIT\n");
	ret = ferror(fp);
	if (fclose(fp) || ret)
		ret = -1;
	else
		ret = eval("iptables-restore", "--noflush", SRV_RULES);
	unlink(SRV_RULES);
	return ret;
}

static void srv_stop(void)
{
	struct sb_server_live live;
	int running = f_read(SB_SERVER_STATE, &live, sizeof(live)) == sizeof(live);

	if (running || f_exists(SB_SERVER_STATE) || f_exists(SB_SERVER_CONFIG))
		srv_clear();
	if (running)
		sb_terminate(live.pid, SB_SERVER_CONFIG);
	unlink(SB_SERVER_STATE);
	unlink(SB_SERVER_STATE ".next");
	unlink(SB_SERVER_CONFIG);
	unlink(SB_SERVER_FAILED);
}

void stop_bt10_server(void)
{
	int lock = file_lock(SRV_LOCK);
	if (lock >= 0) {
		srv_stop();
		file_unlock(lock);
	}
}

static int srv_launch(char *const argv[], pid_t *out_pid)
{
	pid_t pid = fork();

	if (pid < 0)
		return -1;
	if (pid > 0) {
		if (out_pid)
			*out_pid = pid;
		return 0;
	}
	setsid();
	{
		sigset_t empty;
		int sig, fd;
		for (sig = 1; sig < _NSIG; sig++)
			signal(sig, SIG_DFL);
		sigemptyset(&empty);
		sigprocmask(SIG_SETMASK, &empty, NULL);
		if ((fd = open("/dev/null", O_RDWR)) >= 0) {
			dup2(fd, STDIN_FILENO);
			dup2(fd, STDOUT_FILENO);
			dup2(fd, STDERR_FILENO);
			if (fd > STDERR_FILENO)
				close(fd);
		}
		for (fd = 3; fd < 1024; fd++)
			close(fd);
	}
	(void)setpriority(PRIO_PROCESS, 0, 2);
#ifdef __linux__
	{
		/* Pin to CPU3 only (0x8), isolating from CPU0 (system/control),
		 * CPU1 (2.4GHz + client sing-box) and CPU2 (5GHz heavy core). */
		cpu_set_t mask;
		CPU_ZERO(&mask);
		CPU_SET(3, &mask);
		(void)sched_setaffinity(0, sizeof(mask), &mask);
	}
#endif
	{
		struct rlimit rl = { 4096, 4096 };
		(void)setrlimit(RLIMIT_NOFILE, &rl);
	}
	setenv("GOMAXPROCS", "1", 1);
	setenv("GOGC", "100", 1);
	setenv("GOMEMLIMIT", "128MiB", 1);
	execv(argv[0], argv);
	_exit(127);
}

void start_bt10_server(void)
{
#ifdef SB_MANAGED_CORE
	if (bt10_adguard_enabled() && access(SB_BINARY,X_OK)) return;
#endif
	char *argv[] = { SB_BINARY, "run", "-c", SB_SERVER_CONFIG, NULL };
	char ip[INET_ADDRSTRLEN], wan[INET_ADDRSTRLEN] = "";
	struct srv_instance s = {0}, old, current = {0};
	int i, lock = file_lock(SRV_LOCK);

	if (lock < 0)
		return;
	if (!srv_wanted(&s)) {
		srv_stop();
		goto done;
	}
	if (srv_read(&old) && srv_same(&s, &old) && !f_exists(SB_SERVER_FAILED) && !srv_apply(&old))
		goto done;
	srv_stop();
	if (!inet_ntop(AF_INET, &s.ip, ip, sizeof(ip)) ||
	    (s.live.wan_ready && !inet_ntop(AF_INET, &s.wan, wan, sizeof(wan))) ||
	    sb_server_render(&s.plan, ip, wan, s.wan_if) || srv_conflict(&s) ||
	    srv_launch(argv, &s.live.pid))
		goto error;
	for (i = 0; i < 100 && !srv_ready(&s); ++i) {
		if (waitpid(s.live.pid, NULL, WNOHANG) == s.live.pid || kill(s.live.pid, 0))
			break;
		usleep(50000);
	}
	/* The primary WAN, address or profile may have changed while starting. */
	if (!srv_wanted(&current) || !srv_same(&current, &s) || srv_apply(&s) || !srv_ready(&s) ||
	    f_write(SB_SERVER_STATE ".next", &s, sizeof(s), FW_SILENT, 0600) != sizeof(s) ||
	    rename(SB_SERVER_STATE ".next", SB_SERVER_STATE))
		goto error;
	goto done;
error:
	srv_clear();
	sb_terminate(s.live.pid, SB_SERVER_CONFIG);
	unlink(SB_SERVER_STATE ".next");
	unlink(SB_SERVER_CONFIG);
	f_write_string(SB_SERVER_FAILED, "1", 0, 0600);
	syslog(LOG_ERR, "BT10: sing-box server start failed, server rules removed");
done:
	file_unlock(lock);
}

/* Revoke access immediately on a stale address, stopped listener or failed
 * reload. PID 1 reconciles the process on the next watchdog notification. */
static void srv_reapply(void)
{
	struct srv_instance live, want = {0};
	int lock;
	if (!f_exists(SB_SERVER_STATE) || (lock = file_lock(SRV_LOCK)) < 0)
		return;
	if (f_exists(SB_SERVER_STATE) && (!srv_read(&live) || !srv_wanted(&want) ||
	    !srv_same(&live, &want) || srv_apply(&live))) {
		srv_clear();
		f_write_string(SB_SERVER_FAILED, "1", 0, 0600);
	}
	file_unlock(lock);
}

static void srv_check(void)
{
	static long retry_after, next_probe;
	struct srv_instance live, want = {0};
	int lock, running, wanted;
	long now = uptime();
	const char *action = NULL;

	if (!f_exists(SB_SERVER_PROFILE) && !f_exists(SB_SERVER_STATE) && !f_exists(SB_SERVER_FAILED))
		return;
	if ((lock = file_lock(SRV_LOCK)) < 0)
		return;
	running = srv_read(&live);
	wanted = srv_wanted(&want);
	if (wanted && running && srv_same(&live, &want) && !srv_conflict(&want) &&
	    srv_ready(&live) && !f_exists(SB_SERVER_FAILED)) {
		retry_after = 0;
		if (now < next_probe)
			goto done;
		next_probe = now + 30;
		if (!eval("iptables", "-C", "INPUT", "-j", SRV_INPUT))
			goto done;
	}
	if (running || f_exists(SB_SERVER_STATE)) {
		srv_clear();
		f_write_string(SB_SERVER_FAILED, "1", 0, 0600);
	}
	if (!wanted) {
		if (running || f_exists(SB_SERVER_STATE) || f_exists(SB_SERVER_FAILED))
			action = "stop_sbserver";
		retry_after = 0;
	} else if (now >= retry_after) {
		action = "restart_sbserver";
		retry_after = now + 30;
	}
done:
	file_unlock(lock);
	if (action)
		notify_rc(action);
}
