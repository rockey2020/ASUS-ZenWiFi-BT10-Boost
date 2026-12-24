/* Native stand-ins for ASUS helpers. Loaded only by rc_network.py. */
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <syslog.h>
#include <unistd.h>
#define FW_SILENT 4
#define RTCONFIG_PARENTALCTRL
#define RTCONFIG_INTERNETCTRL
#define modprobe(x) ((void)0)
#define NAT_RULES "/tmp/nat_rules"
#define REDIRECT_RULES "/tmp/redirect_rules"
#define bt10_adguard_enabled() (!getenv("REPEATER"))
#define start_bt10_adguard() ((void)0)
#define stop_bt10_adguard() ((void)0)
#define file_lock(x) 1
#define file_unlock(x) ((void)0)
#define f_exists(x) (!access(x, F_OK))
#define ipv6_enabled() (!getenv("NO_IPV6"))
#define uptime() 100L
#define notify_rc(x) puts(x)
#define WAN_UNIT_FIRST 0
#define WAN_UNIT_MAX 2
static int wan_primary_ifunit(void) { return 0; }
static int is_wan_connect(int unit) { return !unit && !getenv("WAN_OFFLINE"); }
static const char *get_wan_ifname(int unit) { return getenv("WAN_IF") ?: "wan0"; }
static const char *get_wanip(void) { return getenv("WAN_IP") ?: "192.168.52.1"; }
static int nvram_get_int(const char *key)
{
	const char *pc = getenv("PC_MODE");
	if (!strcmp(key, "MULTIFILTER_BLOCK_ALL")) return pc && !strcmp(pc, "all");
	if (!strcmp(key, "MULTIFILTER_ALL")) return pc && strcmp(pc, "off");
	if (!strcmp(key, "misc_http_x")) return !!getenv("WAN_ADMIN_PORT");
	if (!strcmp(key, "misc_httpsport_x")) return atoi(getenv("WAN_ADMIN_PORT") ?: "0");
	if (!strcmp(key, "sshd_enable")) return !!getenv("SSH_PORT");
	if (!strcmp(key, "sshd_port")) return atoi(getenv("SSH_PORT") ?: "0");
	return 0;
}
static int nvram_match(const char *key, const char *val)
{
	return !strcmp(key,"lan_ifname") && !strcmp(getenv("IFACE") ?: "br0",val);
}
static const char *nvram_safe_get(const char *key)
{
	if (!strcmp(key,"ICFILTER_MAC")) return getenv("IC_MAC") ?: "";
	if (!strcmp(key,"MULTIFILTER_TMP")) return "";
	return !strcmp(key,"lan_ipaddr") ? (getenv("LAN") ?: "192.168.123.1") : "255.255.255.0";
}
static int f_read(const char *path, void *b, int n)
{
	int fd = open(path, O_RDONLY);
	if (fd < 0) return -1;
	int r = read(fd, b, n);
	close(fd);
	return r;
}
static int f_write(const char *path, const void *b, int n, int flags, int mode)
{
	int fd = open(path, O_WRONLY|O_CREAT|O_TRUNC,mode);
	if (fd < 0) return -1;
	int r = write(fd, b, n);
	close(fd);
	return r;
}
#define f_write_string(p,b,f,m) f_write(p,b,strlen(b),f,m)
static int _eval(char **argv, const char *path, int wait, pid_t *save)
{
	int status;
	pid_t pid = fork();
	if (pid < 0) return -1;
	if (!pid) {
		if (strstr(argv[0],"restore") && getenv("FAIL_RESTORE")) _exit(2);
		dup2(open("/dev/null", O_RDWR), STDOUT_FILENO);
		execvp(argv[0],argv);
		_exit(127);
	}
	if (save) { *save = pid; return 0; }
	return waitpid(pid,&status,0) == pid && WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}
#define eval(...) _eval((char *[]){__VA_ARGS__,NULL},NULL,0,NULL)
