/* Host-only entry points into the same handlers linked into rc and httpd. */
#include "../config.h"
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
static void reap(int sig)
{
	(void)sig;
	while (waitpid(-1,NULL,WNOHANG) > 0) {}
}
int main(int argc, char **argv)
{
	int enabled, mode, port, notify;
	const char *ip = "192.168.50.1";
	char *result;
	if (argc != 2) return 1;
	signal(SIGCHLD,reap);
	if (getenv("LAN")) ip=getenv("LAN");
	if (!strcmp(argv[1],"server_render")) {
		struct sb_server_plan plan;
		if (sb_server_settings(&plan)) return 1;
		return sb_server_render(&plan,ip,getenv("WAN"),getenv("WAN_IF"));
	}
	if (!strcmp(argv[1],"render")) return sb_render(ip);
	if (!strcmp(argv[1],"render_legacy")) return sb_render_latency(ip,0);
	if (!strcmp(argv[1],"health")) { sb_health_schedule();return 0; }
	if (!strcmp(argv[1],"dns_mode")) { printf("%d\n",sb_dns_mode()); return 0; }
	if (!strcmp(argv[1],"schedule")) { sb_geo_schedule(0); return 0; }
	if (!strcmp(argv[1],"schedule_feeds")) { sb_geo_schedule(1); return 0; }
	if (!strcmp(argv[1],"feeds_version")) {
		char feeds[13];
		if (sb_settings(&enabled,&mode,&port,NULL,NULL,feeds,NULL)) return 1;
		puts(feeds);
		return 0;
	}
	if (!strcmp(argv[1],"geo_version")) {
		int version;
		if (sb_settings(&enabled,&mode,&port,NULL,&version,NULL,NULL)) return 1;
		printf("%d\n",version);
		return 0;
	}
	if (!strcmp(argv[1],"settings")) {
		if (sb_settings(&enabled,&mode,&port,NULL,NULL,NULL,NULL)) return 1;
		printf("%d %d %d\n",enabled,mode,port);
		return 0;
	}
	if (!strcmp(argv[1],"bypass")) {
		struct sb_bypass devices;
		if (sb_settings(&enabled,&mode,&port,NULL,NULL,NULL,&devices)) return 1;
		for (int i=0; i<devices.count; ++i) {
			const unsigned char *m=devices.mac[i];
			printf("%02X:%02X:%02X:%02X:%02X:%02X\n",m[0],m[1],m[2],m[3],m[4],m[5]);
		}
		return 0;
	}
	result = sb_request(!strcmp(argv[1],"get") ? NULL : argv[1],ip,0,8080,8443,&notify);
	printf("%d\n%s\n",notify,result);
	free(result);
	return 0;
}
