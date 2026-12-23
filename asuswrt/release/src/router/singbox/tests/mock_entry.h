/* Test-only getaddrinfo adapter for the node addresses saved at activation.
 * UI/config fixtures must never resolve the sample hosts on a real network.
 * In isolated network tests, point libc at the local DNS fixture without
 * writing the host's /etc/resolv.conf or requiring a bind mount. */
#ifndef BT10_TEST_ENTRY_H
#define BT10_TEST_ENTRY_H

#include <netdb.h>
#include <unistd.h>
#include <string.h>
#ifdef SB_TEST_LOOPBACK_DNS
#include <arpa/inet.h>
#include <resolv.h>
#endif

static inline int sb_test_getaddrinfo(const char *host, const char *service,
                                    const struct addrinfo *hints, struct addrinfo **result)
{
#ifdef SB_TEST_LOOPBACK_DNS
	if (res_init()) return EAI_FAIL;
	_res.nscount = 1;
	_res.nsaddr_list[0] = (struct sockaddr_in){
		.sin_family = AF_INET, .sin_port = htons(53),
		.sin_addr.s_addr = htonl(INADDR_LOOPBACK)
	};
	return getaddrinfo(host, service, hints, result);
#else
	if (!host || !strcmp(host, "unresolvable.test")) return EAI_NONAME;
	if (!strcmp(host, "slow-standby.test")) {
		sleep(4);
		return EAI_AGAIN;
	}
	struct addrinfo numeric = hints ? *hints : (struct addrinfo){0};
	numeric.ai_flags |= AI_NUMERICHOST;
	return getaddrinfo(!strcmp(host, "relay.example.org") ? "192.0.2.2" : "192.0.2.1",
	                   service, &numeric, result);
#endif
}

#define getaddrinfo sb_test_getaddrinfo
#endif
