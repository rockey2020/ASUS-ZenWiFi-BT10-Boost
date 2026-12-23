/* AdGuard Home v1.0.3 DoH stamps. Each embeds a loopback IP as a static
 * bootstrap address, the original provider name (used for SNI and TLS
 * verification), the standard HTTPS port, and /dns-query.
 * See adguardhome/tests/dns_proxy.py for end-to-end verification. */
static inline int bt10_doh_upstream_config(char *buf, size_t size, int smart)
{
	static const char stamps[] =
		"  upstream_dns: ["
		"\"sdns://AgAAAAAAAAAACjEyNy4wLjAuMTEAEmRucy5jbG91ZGZsYXJlLmNvbQovZG5zLXF1ZXJ5\", "
		"\"sdns://AgAAAAAAAAAACjEyNy4wLjAuMTIACmRucy5nb29nbGUKL2Rucy1xdWVyeQ\", "
		"\"sdns://AgAAAAAAAAAACjEyNy4wLjAuMTMAD2RvaC5vcGVuZG5zLmNvbQovZG5zLXF1ZXJ5\"]\n"
		/* Empty bootstrap lists cause AGH to install public defaults. The
		 * stamps need no lookups. Never point bootstrap back to port 53. */
		"  bootstrap_dns: [\"127.0.0.1:17900\"]\n";
	/* Only sent to the loopback-only listener. TLS for each actual
	 * provider is then negotiated by the matching sing-box DNS route. */
#if defined(SB_SMART_DNS_PORT) && SB_SMART_DNS_PORT != 17895
#error "Update AdGuard Home's loopback TCP upstream"
#endif
	static const char local[] =
		"  upstream_dns: [\"tcp://127.0.0.1:17895\"]\n"
		"  bootstrap_dns: [\"127.0.0.1:17900\"]\n";
	const char *replacement = smart ? local : stamps;
	size_t len = smart ? sizeof(local)-1 : sizeof(stamps)-1;
	char *start = strstr(buf, "\n  upstream_dns: ");
	char *next = start ? strchr(start + 1, '\n') : NULL;
	if (!next || strncmp(next, "\n  bootstrap_dns: ", strlen("\n  bootstrap_dns: ")) ||
	    !(next = strchr(next + 1, '\n')) || !strstr(next, "\n  fallback_dns: []\n"))
		return -1;
	++start;
	++next;
	if ((size_t)(start - buf) + len + 1 + strlen(next) > size)
		return -1;
	memmove(start + len, next, strlen(next) + 1);
	memcpy(start, replacement, len);
	return 0;
}

static inline int bt10_doh_proxy_config(char *buf, size_t size)
{
	return bt10_doh_upstream_config(buf, size, 0);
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
