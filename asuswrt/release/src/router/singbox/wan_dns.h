#ifndef BT10_WAN_DNS_H
#define BT10_WAN_DNS_H

#include <arpa/inet.h>
#include <ctype.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define BT10_WAN_DNS_MAX 4
#define BT10_WAN_DNS_WAN_MAX 4
#define BT10_WAN_DNS_LAN_MAX 8
#define BT10_WAN_DNS_LOCAL6_MAX 16

struct bt10_wan_dns_ctx {
	int lan_net_count;
	uint32_t lan_net_ip[BT10_WAN_DNS_LAN_MAX];   /* host byte order */
	uint32_t lan_net_mask[BT10_WAN_DNS_LAN_MAX]; /* host byte order */
	int lan_v4_count;
	uint32_t lan_v4[BT10_WAN_DNS_LAN_MAX];       /* host byte order */
	int wan_gw_count;
	uint32_t wan_gw[BT10_WAN_DNS_WAN_MAX];       /* host byte order */
	int wan_ip_count;
	uint32_t wan_ip[BT10_WAN_DNS_WAN_MAX];       /* host byte order */
	int wan_net_count;
	uint32_t wan_net_ip[BT10_WAN_DNS_WAN_MAX];   /* host byte order */
	uint32_t wan_net_mask[BT10_WAN_DNS_WAN_MAX]; /* host byte order */
	int local_v6_count;
	struct in6_addr local_v6[BT10_WAN_DNS_LOCAL6_MAX];
};

struct bt10_wan_dns_list {
	int count;
	char addrs[BT10_WAN_DNS_MAX][INET6_ADDRSTRLEN];
	unsigned char is_v6[BT10_WAN_DNS_MAX];
};

static inline int bt10_wan_dns_parse_v4(const char *s, uint32_t *out)
{
	struct in_addr v4;
	if (!s || !*s || inet_pton(AF_INET, s, &v4) != 1)
		return 0;
	*out = ntohl(v4.s_addr);
	return 1;
}

static inline int bt10_wan_dns_mask_valid(uint32_t mask)
{
	return mask != 0U && !(~mask & (~mask + 1U));
}

static inline void bt10_wan_dns_add_lan_v4(struct bt10_wan_dns_ctx *ctx, const char *ip_str)
{
	uint32_t ip;
	int i;
	if (!ctx || !bt10_wan_dns_parse_v4(ip_str, &ip) || ip == 0U)
		return;
	for (i = 0; i < ctx->lan_v4_count; i++) {
		if (ctx->lan_v4[i] == ip)
			return;
	}
	if (ctx->lan_v4_count < BT10_WAN_DNS_LAN_MAX)
		ctx->lan_v4[ctx->lan_v4_count++] = ip;
}

static inline void bt10_wan_dns_add_lan_net_u32(struct bt10_wan_dns_ctx *ctx,
                                                uint32_t ip, uint32_t mask)
{
	int i;
	if (!ctx || ip == 0U || !bt10_wan_dns_mask_valid(mask))
		return;
	for (i = 0; i < ctx->lan_v4_count; i++) {
		if (ctx->lan_v4[i] == ip)
			break;
	}
	if (i == ctx->lan_v4_count && ctx->lan_v4_count < BT10_WAN_DNS_LAN_MAX)
		ctx->lan_v4[ctx->lan_v4_count++] = ip;
	for (i = 0; i < ctx->lan_net_count; i++) {
		if (ctx->lan_net_mask[i] == mask &&
		    (ctx->lan_net_ip[i] & mask) == (ip & mask))
			return;
	}
	if (ctx->lan_net_count < BT10_WAN_DNS_LAN_MAX) {
		ctx->lan_net_ip[ctx->lan_net_count] = ip;
		ctx->lan_net_mask[ctx->lan_net_count] = mask;
		ctx->lan_net_count++;
	}
}

static inline void bt10_wan_dns_add_lan_net(struct bt10_wan_dns_ctx *ctx,
                                            const char *ip_str, const char *mask_str)
{
	uint32_t ip, mask;
	if (!ctx)
		return;
	bt10_wan_dns_add_lan_v4(ctx, ip_str);
	if (bt10_wan_dns_parse_v4(ip_str, &ip) &&
	    bt10_wan_dns_parse_v4(mask_str, &mask) &&
	    bt10_wan_dns_mask_valid(mask)) {
		bt10_wan_dns_add_lan_net_u32(ctx, ip, mask);
	}
}

static inline void bt10_wan_dns_set_lan(struct bt10_wan_dns_ctx *ctx,
                                        const char *ip_str, const char *mask_str)
{
	bt10_wan_dns_add_lan_net(ctx, ip_str, mask_str);
}

static inline void bt10_wan_dns_add_wan_gw(struct bt10_wan_dns_ctx *ctx, const char *gw_str)
{
	uint32_t gw;
	int i;
	if (!ctx || !bt10_wan_dns_parse_v4(gw_str, &gw) || gw == 0U)
		return;
	for (i = 0; i < ctx->wan_gw_count; i++) {
		if (ctx->wan_gw[i] == gw)
			return;
	}
	if (ctx->wan_gw_count < BT10_WAN_DNS_WAN_MAX)
		ctx->wan_gw[ctx->wan_gw_count++] = gw;
}

static inline void bt10_wan_dns_add_wan_ip(struct bt10_wan_dns_ctx *ctx, const char *ip_str)
{
	uint32_t ip;
	int i;
	if (!ctx || !bt10_wan_dns_parse_v4(ip_str, &ip) || ip == 0U)
		return;
	for (i = 0; i < ctx->wan_ip_count; i++) {
		if (ctx->wan_ip[i] == ip)
			return;
	}
	if (ctx->wan_ip_count < BT10_WAN_DNS_WAN_MAX)
		ctx->wan_ip[ctx->wan_ip_count++] = ip;
}

static inline void bt10_wan_dns_add_wan_net(struct bt10_wan_dns_ctx *ctx,
                                            const char *ip_str, const char *mask_str)
{
	uint32_t ip, mask;
	int i;
	if (!ctx)
		return;
	bt10_wan_dns_add_wan_ip(ctx, ip_str);
	if (!bt10_wan_dns_parse_v4(ip_str, &ip) || ip == 0U ||
	    !bt10_wan_dns_parse_v4(mask_str, &mask) ||
	    !bt10_wan_dns_mask_valid(mask))
		return;
	for (i = 0; i < ctx->wan_net_count; i++) {
		if (ctx->wan_net_ip[i] == ip && ctx->wan_net_mask[i] == mask)
			return;
	}
	if (ctx->wan_net_count < BT10_WAN_DNS_WAN_MAX) {
		ctx->wan_net_ip[ctx->wan_net_count] = ip;
		ctx->wan_net_mask[ctx->wan_net_count] = mask;
		ctx->wan_net_count++;
	}
}

static inline void bt10_wan_dns_set_wan(struct bt10_wan_dns_ctx *ctx,
                                        const char *gw_str, const char *ip_str,
                                        const char *mask_str)
{
	if (!ctx)
		return;
	bt10_wan_dns_add_wan_gw(ctx, gw_str);
	bt10_wan_dns_add_wan_net(ctx, ip_str, mask_str);
}

static inline void bt10_wan_dns_add_local_v6_addr(struct bt10_wan_dns_ctx *ctx,
                                                  const struct in6_addr *v6)
{
	int i;

	if (!ctx || !v6)
		return;
	if (IN6_IS_ADDR_UNSPECIFIED(v6) || IN6_IS_ADDR_LOOPBACK(v6) ||
	    IN6_IS_ADDR_MULTICAST(v6) || IN6_IS_ADDR_LINKLOCAL(v6) ||
	    IN6_IS_ADDR_V4MAPPED(v6) || IN6_IS_ADDR_V4COMPAT(v6))
		return;
	/* Only global unicast (2000::/3) can ever pass bt10_wan_dns_is_valid();
	 * skipping link-local/ULA prevents fe80:: interfaces from filling slots. */
	if ((v6->s6_addr[0] & 0xE0U) != 0x20U)
		return;
	for (i = 0; i < ctx->local_v6_count; i++) {
		if (memcmp(&ctx->local_v6[i], v6, sizeof(*v6)) == 0)
			return;
	}
	if (ctx->local_v6_count < BT10_WAN_DNS_LOCAL6_MAX)
		ctx->local_v6[ctx->local_v6_count++] = *v6;
}

static inline void bt10_wan_dns_add_local_v6(struct bt10_wan_dns_ctx *ctx, const char *ip6_str)
{
	char buf[INET6_ADDRSTRLEN];
	struct in6_addr v6;
	const char *cut;
	size_t len;

	if (!ctx || !ip6_str || !*ip6_str)
		return;
	cut = strpbrk(ip6_str, "%/");
	len = cut ? (size_t)(cut - ip6_str) : strlen(ip6_str);
	if (len == 0 || len >= sizeof(buf))
		return;
	memcpy(buf, ip6_str, len);
	buf[len] = '\0';
	if (inet_pton(AF_INET6, buf, &v6) != 1)
		return;
	bt10_wan_dns_add_local_v6_addr(ctx, &v6);
}

/* Extract IPv4 and IPv6 local bind addresses from AGH hosts list like
 * [127.0.0.1, "192.168.50.1", "240e:1f:2::1", "fe80::1%br0"]. */
static inline void bt10_wan_dns_parse_hosts_lan(const char *hosts, struct bt10_wan_dns_ctx *ctx)
{
	const char *p = hosts;
	if (!p || !ctx)
		return;
	while ((p = strchr(p, '"')) != NULL) {
		const char *end = strchr(++p, '"');
		char tok[INET6_ADDRSTRLEN + 16];
		size_t len;
		if (!end)
			break;
		len = (size_t)(end - p);
		if (len > 0 && len < sizeof(tok)) {
			memcpy(tok, p, len);
			tok[len] = '\0';
			bt10_wan_dns_add_lan_v4(ctx, tok);
			bt10_wan_dns_add_local_v6(ctx, tok);
		}
		p = end + 1;
	}
}

static inline int bt10_wan_dns_is_rfc1918(uint32_t a)
{
	return (a >> 24) == 10U ||
	       (a >> 20) == 0xAC1U ||
	       (a >> 16) == 0xC0A8U;
}

/* Validate a dynamic WAN ISP DNS IP (IPv4 or IPv6), strictly rejecting loopback,
 * link-local, ULA, multicast, reserved/doc ranges, router LAN/SDN subnets,
 * router's own WAN IPs (public or double-NAT) & WAN network/broadcast addresses,
 * router's own WAN/LAN IPv6 addresses, and unverified RFC1918 addresses (allowing
 * double-NAT ONT RFC1918 only when proven on an active WAN gateway/subnet).
 * Zero hardcoded public DNS IPs. */
static inline int bt10_wan_dns_is_valid(const char *raw, const struct bt10_wan_dns_ctx *ctx,
                                        char *canon, size_t canon_size, int *out_v6)
{
	struct in_addr v4;
	struct in6_addr v6;
	const char *p;
	size_t len;

	if (!raw || !*raw || !canon || canon_size < INET6_ADDRSTRLEN)
		return 0;
	len = strlen(raw);
	if (len >= INET6_ADDRSTRLEN)
		return 0;
	for (p = raw; *p; p++) {
		unsigned char c = (unsigned char)*p;
		if (!isxdigit(c) && c != '.' && c != ':')
			return 0;
	}

	if (inet_pton(AF_INET, raw, &v4) == 1) {
		uint32_t a = ntohl(v4.s_addr);
		int i;
		if ((a >> 24) == 0U || (a >> 24) == 127U || (a >> 24) >= 224U)
			return 0;
		if ((a >> 16) == 0xA9FEU) /* 169.254.0.0/16 */
			return 0;
		if ((a >> 8) == 0xC00000U || (a >> 8) == 0xC00002U ||
		    (a >> 8) == 0xC63364U || (a >> 8) == 0xCB0071U ||
		    (a >> 17) == 0x6309U) /* 192.0.0/24, 192.0.2/24, 198.51.100/24, 203.0.113/24, 198.18/15 */
			return 0;
		if (ctx) {
			/* Reject all router LAN/Guest/SDN subnets and local LAN IPs. */
			for (i = 0; i < ctx->lan_net_count; i++) {
				if ((a & ctx->lan_net_mask[i]) ==
				    (ctx->lan_net_ip[i] & ctx->lan_net_mask[i]))
					return 0;
			}
			for (i = 0; i < ctx->lan_v4_count; i++) {
				if (a == ctx->lan_v4[i])
					return 0;
			}
			/* Unconditionally reject router's own WAN IPs (public or double-NAT)
			 * before RFC1918 handling, plus WAN subnet network/broadcast addresses. */
			for (i = 0; i < ctx->wan_ip_count; i++) {
				if (a == ctx->wan_ip[i])
					return 0;
			}
			for (i = 0; i < ctx->wan_net_count; i++) {
				uint32_t mask = ctx->wan_net_mask[i];
				if (a == ctx->wan_net_ip[i])
					return 0;
				if (mask < 0xFFFFFFFEU &&
				    (a & mask) == (ctx->wan_net_ip[i] & mask) &&
				    ((a & ~mask) == 0U || (a & ~mask) == ~mask))
					return 0;
			}
		}
		if (bt10_wan_dns_is_rfc1918(a)) {
			int on_wan = 0;
			if (ctx) {
				for (i = 0; i < ctx->wan_gw_count; i++) {
					if (a == ctx->wan_gw[i]) {
						on_wan = 1;
						break;
					}
				}
				for (i = 0; !on_wan && i < ctx->wan_net_count; i++) {
					if ((a & ctx->wan_net_mask[i]) ==
					    (ctx->wan_net_ip[i] & ctx->wan_net_mask[i])) {
						on_wan = 1;
						break;
					}
				}
			}
			if (!on_wan)
				return 0;
		}
		if (!inet_ntop(AF_INET, &v4, canon, (socklen_t)canon_size))
			return 0;
		if (out_v6)
			*out_v6 = 0;
		return 1;
	}

	if (inet_pton(AF_INET6, raw, &v6) == 1) {
		const unsigned char *b = v6.s6_addr;
		int i;
		if (IN6_IS_ADDR_UNSPECIFIED(&v6) || IN6_IS_ADDR_LOOPBACK(&v6) ||
		    IN6_IS_ADDR_MULTICAST(&v6) || IN6_IS_ADDR_LINKLOCAL(&v6) ||
		    IN6_IS_ADDR_V4MAPPED(&v6) || IN6_IS_ADDR_V4COMPAT(&v6))
			return 0;
		/* Reject ULA (fc00::/7) and non-global unicast (require 2000::/3). */
		if ((b[0] & 0xFEU) == 0xFCU || (b[0] & 0xE0U) != 0x20U)
			return 0;
		/* Reject documentation 2001:db8::/32. */
		if (b[0] == 0x20U && b[1] == 0x01U && b[2] == 0x0DU && b[3] == 0xB8U)
			return 0;
		if (ctx) {
			for (i = 0; i < ctx->local_v6_count; i++) {
				if (memcmp(&v6, &ctx->local_v6[i], sizeof(v6)) == 0)
					return 0;
			}
		}
		if (!inet_ntop(AF_INET6, &v6, canon, (socklen_t)canon_size))
			return 0;
		if (out_v6)
			*out_v6 = 1;
		return 1;
	}

	return 0;
}

static inline int bt10_wan_dns_add(struct bt10_wan_dns_list *list, const char *raw,
                                   const struct bt10_wan_dns_ctx *ctx)
{
	char canon[INET6_ADDRSTRLEN];
	int is_v6 = 0, i;

	if (!list || list->count >= BT10_WAN_DNS_MAX)
		return 0;
	if (!bt10_wan_dns_is_valid(raw, ctx, canon, sizeof(canon), &is_v6))
		return 0;
	for (i = 0; i < list->count; i++) {
		if (strcmp(list->addrs[i], canon) == 0)
			return 0;
	}
	snprintf(list->addrs[list->count], sizeof(list->addrs[0]), "%s", canon);
	list->is_v6[list->count] = (unsigned char)is_v6;
	list->count++;
	return 1;
}

static inline int bt10_wan_dns_parse_str(const char *s, const struct bt10_wan_dns_ctx *ctx,
                                         struct bt10_wan_dns_list *list)
{
	const char *p = s;
	if (!p || !list)
		return 0;
	while (*p && list->count < BT10_WAN_DNS_MAX) {
		char tok[INET6_ADDRSTRLEN];
		size_t n = 0;
		while (*p && isspace((unsigned char)*p))
			p++;
		while (*p && !isspace((unsigned char)*p) && *p != ',' && *p != ';') {
			if (n + 1 < sizeof(tok))
				tok[n++] = *p;
			else
				n = sizeof(tok);
			p++;
		}
		if (*p == ',' || *p == ';')
			p++;
		if (n > 0 && n < sizeof(tok)) {
			tok[n] = '\0';
			bt10_wan_dns_add(list, tok, ctx);
		}
	}
	return list->count;
}

static inline int bt10_wan_dns_parse_file(const char *path, const struct bt10_wan_dns_ctx *ctx,
                                          struct bt10_wan_dns_list *list)
{
	struct bt10_wan_dns_ctx *lctx;
	char line[160];
	FILE *fp;

	if (!list)
		return 0;
	memset(list, 0, sizeof(*list));
	if (!path || !*path)
		return 0;
	fp = fopen(path, "r");
	if (!fp)
		return 0;
	lctx = calloc(1, sizeof(*lctx));
	if (!lctx) {
		fclose(fp);
		return 0;
	}
	if (ctx)
		*lctx = *ctx;

	for (;;) {
		char *p = line;
		size_t len = 0;
		int ch, bad = 0;

		/* Read byte-by-byte via fgetc() so embedded NUL bytes cannot hide
		 * overlong lines from draining and smuggling trailing directives. */
		while ((ch = fgetc(fp)) != EOF && ch != '\n') {
			if (ch == '\0' || len >= sizeof(line) - 1) {
				bad = 1;
				while ((ch = fgetc(fp)) != EOF && ch != '\n')
					;
				break;
			}
			line[len++] = (char)ch;
		}
		if (len == 0 && !bad && ch == EOF)
			break;
		if (bad) {
			if (ch == EOF)
				break;
			continue;
		}
		line[len] = '\0';
		while (len > 0 && (p[len - 1] == '\r' || p[len - 1] == ' ' || p[len - 1] == '\t'))
			p[--len] = '\0';
		while (*p == ' ' || *p == '\t')
			p++;
		if (strncmp(p, "# wan_gw=", 9) == 0) {
			bt10_wan_dns_add_wan_gw(lctx, p + 9);
			continue;
		}
		if (strncmp(p, "# wan_ip=", 9) == 0) {
			bt10_wan_dns_add_wan_ip(lctx, p + 9);
			continue;
		}
		if (strncmp(p, "# wan_net=", 10) == 0) {
			char *slash = strchr(p + 10, '/');
			if (slash) {
				*slash = '\0';
				bt10_wan_dns_add_wan_net(lctx, p + 10, slash + 1);
			}
			continue;
		}
		if (strncmp(p, "# lan_net=", 10) == 0) {
			char *slash = strchr(p + 10, '/');
			if (slash) {
				*slash = '\0';
				bt10_wan_dns_add_lan_net(lctx, p + 10, slash + 1);
			}
			continue;
		}
		if (strncmp(p, "# local_v6=", 11) == 0) {
			bt10_wan_dns_add_local_v6(lctx, p + 11);
			continue;
		}
		if (strncmp(p, "# wan_v6=", 9) == 0 || strncmp(p, "# lan_v6=", 9) == 0) {
			bt10_wan_dns_add_local_v6(lctx, p + 9);
			continue;
		}
		if (strncmp(p, "server=", 7) == 0) {
			const char *val = p + 7;
			if (*val == '/' || strchr(val, '#'))
				continue;
			bt10_wan_dns_add(list, val, lctx);
		} else if (strncmp(p, "nameserver", 10) == 0 &&
		           (p[10] == ' ' || p[10] == '\t')) {
			char *val = p + 10;
			char *end;
			while (*val == ' ' || *val == '\t')
				val++;
			end = val;
			while (*end && !isspace((unsigned char)*end))
				end++;
			*end = '\0';
			bt10_wan_dns_add(list, val, lctx);
		}
	}
	free(lctx);
	fclose(fp);
	return list->count;
}

static inline void bt10_wan_dns_format(const struct bt10_wan_dns_list *list,
                                       char *out, size_t size)
{
	size_t used = 0;
	int i;
	if (!out || !size)
		return;
	out[0] = '\0';
	if (!list)
		return;
	for (i = 0; i < list->count; i++) {
		int n = snprintf(out + used, size - used, "%s%s", i ? "," : "", list->addrs[i]);
		if (n < 0 || (size_t)n >= size - used)
			break;
		used += (size_t)n;
	}
}

static inline const char *bt10_wan_dns_first(const struct bt10_wan_dns_list *list)
{
	int i;
	if (!list || list->count <= 0)
		return NULL;
	for (i = 0; i < list->count; i++) {
		if (!list->is_v6[i])
			return list->addrs[i];
	}
	return list->addrs[0];
}

#endif
