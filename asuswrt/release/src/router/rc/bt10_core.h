/* PID 1 alone swaps a running core. The worker validates the candidate and
 * holds the configuration lock for the entire trial. Stop before renaming
 * so sb_process() still identifies each old PID by executable inode. */
#include "../singbox/core/state.h"

static void core_resume(int client, int server)
{
	if (client) start_bt10_singbox();
	if (server) start_bt10_server();
}

static int core_healthy(int client, int server)
{
	struct srv_instance live;
	return (!client || bt10_singbox_dns_ready()) &&
	       (!bt10_adguard_enabled() || bt10_adguard_dns_listening()) &&
	       (!server || (srv_read(&live) && srv_ready(&live)));
}

void apply_bt10_core(void)
{
	struct sb_instance old;
	struct srv_instance srv;
	struct core_asset request;
	if (!geo_private(SB_RUNTIME) || !geo_private(CORE_RUN)) return;
	int gate=core_enter(CORE_GATE);
	if (gate<0) return;
	if (!core_busy() || !core_read(CORE_REQUEST,&request)) goto done;
	int client=sb_read(&old) && sb_process(old.pid,SB_CONFIG);
	int server=srv_read(&srv) && sb_process(srv.live.pid,SB_SERVER_CONFIG);
	if (!bt10_adguard_enabled() || access(CORE_NEXT,X_OK) || f_exists("/tmp/reboot"))
		goto reject;
	unlink(CORE_PREVIOUS);
	if (link(SB_BINARY,CORE_PREVIOUS)) goto reject;
	if (client) stop_bt10_singbox();
	if (server) stop_bt10_server();
	if ((client && sb_process(old.pid,SB_CONFIG)) ||
	    (server && sb_process(srv.live.pid,SB_SERVER_CONFIG)) ||
	    rename(CORE_NEXT,SB_BINARY)) {
		unlink(CORE_PREVIOUS);
		core_resume(client,server);
		goto reject;
	}
	core_resume(client,server);
	/* Commit even if the worker is killed mid-trial. Publish the new
	 * version and consume the request in one rename under CORE_GATE. */
	if (core_healthy(client,server) && !link(CORE_REQUEST,CORE_SUCCESS)) {
		if (!rename(CORE_REQUEST,CORE_CURRENT)) {
			unlink(CORE_PREVIOUS);
			goto done;
		}
		unlink(CORE_SUCCESS);
	}
	if (client) stop_bt10_singbox();
	if (server) stop_bt10_server();
	if (!rename(CORE_PREVIOUS,SB_BINARY)) core_resume(client,server);
reject:
	rename(CORE_REQUEST,CORE_REJECT);
done:
	close(gate);
}
