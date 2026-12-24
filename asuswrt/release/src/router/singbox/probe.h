/* Invoked only from the isolated test worker, with a private config object.
 * A direct inbound in sing-box is a fixed TCP tunnel, not a direct outbound.
 * This exercises the normal AGH DNS, routing and detour rules. "tools fetch"
 * bypasses those rules and reports success on HTTP errors. */
#include <dirent.h>
#include <openssl/err.h>
#include <openssl/ssl.h>
#include <poll.h>
#include <sys/prctl.h>
#include <time.h>

#define SB_PROBE_HOST "www.gstatic.com"
#ifndef SB_PROBE_CA
#define SB_PROBE_CA "/rom/etc/ssl/certs/ca-certificates.crt"
#endif

static int64_t sb_probe_now(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

/* The ephemeral port can be claimed between bind and exec. Only connect if
 * the exact listener is owned by our own child, as in rc/bt10_singbox.c. */
static int sb_probe_ready(pid_t pid, unsigned port)
{
	char buf[512], path[80];
	unsigned addr, p, state;
	unsigned long inode = 0, value;
	FILE *fp = fopen("/proc/net/tcp", "r");
	struct dirent *de;
	struct stat st;
	DIR *dir;
	int found = 0;
	if (!fp) return 0;
	while (fgets(buf, sizeof(buf), fp)) {
		if (sscanf(buf, "%*u: %x:%x %*s %x %*s %*s %*s %*s %*s %lu",
		           &addr, &p, &state, &value) == 4 &&
		    addr == htonl(INADDR_LOOPBACK) && port == p && state == 10) {
			inode = value;
			break;
		}
	}
	fclose(fp);
	if (!inode) return 0;
	snprintf(path,sizeof(path),"/proc/%d/fd",(int)pid);
	dir = opendir(path);
	if (!dir) return 0;
	while ((de = readdir(dir))) {
		if (!isdigit((unsigned char)de->d_name[0])) continue;
		snprintf(path,sizeof(path),"/proc/%d/fd/%.20s",(int)pid,de->d_name);
		if (!stat(path,&st) && S_ISSOCK(st.st_mode) && st.st_ino == inode) {
			found = 1;
			break;
		}
	}
	closedir(dir);
	return found;
}

/* Use one monotonic deadline for startup, TLS and HTTP, including short reads. */
static int sb_probe_poll(int fd, short events, int64_t deadline)
{
	struct pollfd pfd = {fd,events,0};
	for (;;) {
		int left = (int)(deadline - sb_probe_now());
		if (left <= 0) return -2;
		int n = poll(&pfd,1,left);
		if (n > 0) return 0;
		if (!n) return -2;
		if (errno != EINTR) return -1;
	}
}

static int sb_probe_https(int fd, int64_t deadline)
{
	static const char req[] = "GET /generate_204 HTTP/1.1\r\nHost: " SB_PROBE_HOST
		"\r\nConnection: close\r\n\r\n";
	char response[8192];
	SSL_CTX *ctx = SSL_CTX_new(TLS_client_method());
	SSL *tls = NULL;
	int ret = -1, stage = 0, used = 0;
	if (!ctx) return -1;
	SSL_CTX_set_verify(ctx,SSL_VERIFY_PEER,NULL);
	if (!SSL_CTX_set_min_proto_version(ctx,TLS1_2_VERSION) ||
	    !SSL_CTX_load_verify_locations(ctx,SB_PROBE_CA,NULL) ||
	    !(tls = SSL_new(ctx)) || !SSL_set_fd(tls,fd) ||
	    !SSL_set1_host(tls,SB_PROBE_HOST) ||
	    !SSL_set_tlsext_host_name(tls,SB_PROBE_HOST)) goto done;
	for (;;) {
		int n, err;
		if (sb_probe_now() >= deadline) {
			ret = -2;
			break;
		}
		ERR_clear_error();
		if (stage == 0) n = SSL_connect(tls);
		else if (stage == 1) n = SSL_write(tls,req,sizeof(req)-1);
		else n = SSL_read(tls,response+used,sizeof(response)-1-used);
		if (n <= 0) {
			err = SSL_get_error(tls,n);
			if (err != SSL_ERROR_WANT_READ && err != SSL_ERROR_WANT_WRITE) break;
			int r = sb_probe_poll(fd,err == SSL_ERROR_WANT_READ ? POLLIN : POLLOUT,deadline);
			if (r) {
				ret = r;
				break;
			}
			continue;
		}
		if (!stage) {
			if (SSL_get_verify_result(tls) != X509_V_OK) break;
			stage = 1;
		} else if (stage == 1) {
			if (n != (int)sizeof(req)-1) break;
			stage = 2;
		} else {
			used += n;
			response[used] = 0;
			if (strstr(response,"\r\n\r\n")) {
				if (!strncmp(response,"HTTP/1.1 204 ",13) ||
				    !strncmp(response,"HTTP/1.0 204 ",13)) ret = 0;
				break;
			}
			if (used == (int)sizeof(response)-1) break;
		}
	}
done:
	SSL_free(tls);
	SSL_CTX_free(ctx);
	return ret;
}

static int sb_probe(Json *config, int *latency_ms)
{
	char tmp[] = SB_RUNTIME "/probe.XXXXXX";
	struct sockaddr_in local = {
		.sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK)
	};
	socklen_t size = sizeof(local);
	int fd = -1, ret = -1, written = 0;
	int64_t start, deadline = sb_probe_now()+8000;
	pid_t owner = getpid(), pid = -1;
	Json *in;
	*latency_ms = 0;
	signal(SIGPIPE,SIG_IGN);
	fd = socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC,0);
	if (fd < 0 || bind(fd,(struct sockaddr *)&local,size) ||
	    getsockname(fd,(struct sockaddr *)&local,&size)) goto done;
	/* Replace all normal listeners. No free-form proxy is available. */
	in = parse("{\"type\":\"direct\",\"network\":\"tcp\",\"listen\":\"127.0.0.1\","
	           "\"override_address\":\"" SB_PROBE_HOST "\",\"override_port\":443}");
	if (!in) goto done;
	json_object_object_add(in,"listen_port",json_object_new_int(ntohs(local.sin_port)));
	json_object_object_add(config,"inbounds",json_object_new_array());
	json_object_array_add(get(config,"inbounds"),in);
	if (write_temp(tmp,config)) goto done;
	written = 1;
	pid = fork();
	if (pid == 0) {
		/* Kill our probe on worker death. The worker already closed unrelated fds. */
		if (prctl(PR_SET_PDEATHSIG,SIGKILL) || getppid() != owner) _exit(126);
		int nullfd = open("/dev/null",O_RDWR);
		if (nullfd < 0) _exit(126);
		for (int i=0; i<3; ++i) if (dup2(nullfd,i)<0) _exit(126);
		if (nullfd > 2) close(nullfd);
		execl(SB_BINARY,"sing-box","run","-c",tmp,(char *)NULL);
		_exit(127);
	}
	close(fd);
	fd = -1;
	if (pid < 0) goto done;
	while (!sb_probe_ready(pid,ntohs(local.sin_port))) {
		pid_t r = waitpid(pid,NULL,WNOHANG);
		if (r == pid || (r < 0 && errno == ECHILD)) {
			pid = -1;
			goto done;
		}
		if (sb_probe_now() >= deadline) {
			ret = -2;
			goto done;
		}
		usleep(25000);
	}
	unlink(tmp);
	written = 0;
	start = sb_probe_now();
	fd = socket(AF_INET,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
	if (fd < 0) goto done;
	if (connect(fd,(struct sockaddr *)&local,sizeof(local))) {
		if (errno != EINPROGRESS) goto done;
		ret = sb_probe_poll(fd,POLLOUT,deadline);
		if (ret) goto done;
	}
	ret = sb_probe_https(fd,deadline);
	if (!ret) {
		*latency_ms = (int)(sb_probe_now()-start);
		if (!*latency_ms) *latency_ms = 1;
	}
done:
	if (fd >= 0) close(fd);
	if (pid > 0) {
		kill(pid,SIGKILL);
		while (waitpid(pid,NULL,0)<0 && errno==EINTR) {}
	}
	if (written) unlink(tmp);
	return ret;
}
