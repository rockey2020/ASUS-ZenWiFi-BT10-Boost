/* AdGuard Home v1.0.3 DoH stamps. Each embeds a loopback IP as a static
 * bootstrap address, the original provider name (used for SNI and TLS
 * verification), the standard HTTPS port, and /dns-query.
 * See adguardhome/tests/dns_proxy.py for end-to-end verification. */
static inline int bt10_doh_proxy_config(char *buf, size_t size)
{
	static const char replacement[] =
		"  upstream_dns: ["
		"\"sdns://AgAAAAAAAAAACjEyNy4wLjAuMTEAEmRucy5jbG91ZGZsYXJlLmNvbQovZG5zLXF1ZXJ5\", "
		"\"sdns://AgAAAAAAAAAACjEyNy4wLjAuMTIACmRucy5nb29nbGUKL2Rucy1xdWVyeQ\", "
		"\"sdns://AgAAAAAAAAAACjEyNy4wLjAuMTMAD2RvaC5vcGVuZG5zLmNvbQovZG5zLXF1ZXJ5\"]\n"
		/* Empty bootstrap lists cause AGH to install public defaults. The
		 * stamps need no lookups. Never point bootstrap back to port 53. */
		"  bootstrap_dns: [\"127.0.0.1:17900\"]\n";
	char *start = strstr(buf, "\n  upstream_dns: ");
	char *next = start ? strchr(start + 1, '\n') : NULL;
	if (!next || strncmp(next, "\n  bootstrap_dns: ", strlen("\n  bootstrap_dns: ")) ||
	    !(next = strchr(next + 1, '\n')) || !strstr(next, "\n  fallback_dns: []\n"))
		return -1;
	++start;
	++next;
	if ((size_t)(start - buf) + sizeof(replacement) + strlen(next) > size)
		return -1;
	memmove(start + sizeof(replacement) - 1, next, strlen(next) + 1);
	memcpy(start, replacement, sizeof(replacement) - 1);
	/* Never forward client EDNS Client Subnet to proxied DoH resolvers. */
	{
		static const char ecs_on[] = "\n  edns_client_subnet:\n    enabled: true\n";
		static const char ecs_off[] = "\n  edns_client_subnet:\n    enabled: false\n    use_custom: false\n";
		char *ecs = strstr(buf, ecs_on);
		if (ecs) {
			size_t tail = strlen(ecs + sizeof(ecs_on) - 1) + 1;
			if ((size_t)(ecs - buf) + sizeof(ecs_off) - 1 + tail > size)
				return -1;
			memmove(ecs + sizeof(ecs_off) - 1, ecs + sizeof(ecs_on) - 1, tail);
			memcpy(ecs, ecs_off, sizeof(ecs_off) - 1);
		}
	}
	return 0;
}

/* Preserve the HTTPS Host/:authority. A missing NAT rule can only leave
 * traffic on loopback, never route it to a public DNS service. */
static inline void bt10_doh_nat(FILE *fp, int gid)
{
	/* Fourth listener carries only the optional parental/safe-browsing
	 * service. It is never added to the normal DNS upstream list. */
	for (int i=0; i<4; ++i)
		fprintf(fp,"-I OUTPUT -o lo -p tcp -d 127.0.0.%d --dport 443 -m owner --gid-owner %d "
		           "-j DNAT --to-destination 127.0.0.1:%d\n",11+i,gid,17891+i);
}
