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
	/* Never forward client EDNS Client Subnet to proxied DoH resolvers.
	 * Rewrite existing use_custom: in place instead of appending a duplicate. */
	{
		static const char ecs_hdr[] = "\n  edns_client_subnet:\n";
		char *ecs = strstr(buf, ecs_hdr);
		if (ecs) {
			char *blk = ecs + sizeof(ecs_hdr) - 1;
			char *cur = blk, *en_line = NULL;
			int has_uc = 0;
			while (strncmp(cur, "    ", 4) == 0) {
				char *nl = strchr(cur, '\n');
				if (!nl)
					break;
				if (!en_line && strncmp(cur, "    enabled:", 12) == 0)
					en_line = cur;
				else if (strncmp(cur, "    use_custom:", 15) == 0)
					has_uc = 1;
				cur = nl + 1;
			}
			if (en_line) {
				const char *rep = has_uc
					? "    enabled: false\n"
					: "    enabled: false\n    use_custom: false\n";
				size_t rlen = strlen(rep);
				char *en_end = strchr(en_line, '\n') + 1;
				size_t tail = strlen(en_end) + 1;
				if ((size_t)(en_line - buf) + rlen + tail > size)
					return -1;
				memmove(en_line + rlen, en_end, tail);
				memcpy(en_line, rep, rlen);
			}
			if (has_uc) {
				static const char uc_off[] = "    use_custom: false\n";
				cur = blk;
				while (strncmp(cur, "    ", 4) == 0) {
					char *nl = strchr(cur, '\n');
					if (!nl)
						break;
					if (strncmp(cur, "    use_custom:", 15) == 0) {
						char *uc_end = nl + 1;
						size_t tail = strlen(uc_end) + 1;
						if ((size_t)(cur - buf) + sizeof(uc_off) - 1 + tail > size)
							return -1;
						memmove(cur + sizeof(uc_off) - 1, uc_end, tail);
						memcpy(cur, uc_off, sizeof(uc_off) - 1);
						cur += sizeof(uc_off) - 1;
						continue;
					}
					cur = nl + 1;
				}
			}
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
