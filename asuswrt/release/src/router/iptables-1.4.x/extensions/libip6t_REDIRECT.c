// SPDX-License-Identifier: GPL-2.0-only
/* IPv6 REDIRECT, revision 0. Linux xt_REDIRECT expects a single nf_nat_range
 * here, unlike the legacy multiple-range structure used by IPv4. */
#include <stdio.h>
#include <xtables.h>
#include <linux/netfilter_ipv6/ip6_tables.h>
#include <net/netfilter/nf_conntrack_tuple.h>
#include <linux/netfilter/nf_nat.h>

enum {
	O_TO_PORTS,
	O_RANDOM,
};

static const struct xt_option_entry redirect_opts[] = {
	{.name = "to-ports", .id = O_TO_PORTS, .type = XTTYPE_STRING},
	{.name = "random", .id = O_RANDOM, .type = XTTYPE_NONE},
	XTOPT_TABLEEND,
};

static void redirect_help(void)
{
	printf("REDIRECT target options:\n"
	       " --to-ports <port>[-<port>]  Port or range to map to\n"
	       " [--random]                 Randomize port mapping\n");
}

static void redirect_parse(struct xt_option_call *cb)
{
	const struct ip6t_entry *entry = cb->xt_entry;
	struct nf_nat_range *range = cb->data;
	unsigned int low, high;
	char *end;

	xtables_option_parse(cb);
	if (cb->entry->id == O_RANDOM) {
		range->flags |= NF_NAT_RANGE_PROTO_RANDOM;
		return;
	}

	if (entry->ipv6.proto != IPPROTO_TCP && entry->ipv6.proto != IPPROTO_UDP &&
	    entry->ipv6.proto != IPPROTO_SCTP && entry->ipv6.proto != IPPROTO_DCCP)
		xtables_error(PARAMETER_PROBLEM,
			      "REDIRECT: --to-ports requires TCP, UDP, SCTP or DCCP");

	if (!xtables_strtoui(cb->arg, &end, &low, 0, UINT16_MAX) ||
	    (*end && *end != '-'))
		xtables_param_act(XTF_BAD_VALUE, "REDIRECT", "--to-ports", cb->arg);
	high = low;
	if (*end && !xtables_strtoui(end + 1, NULL, &high, low, UINT16_MAX))
		xtables_param_act(XTF_BAD_VALUE, "REDIRECT", "--to-ports", cb->arg);

	range->flags |= NF_NAT_RANGE_PROTO_SPECIFIED;
	range->min_proto.all = htons(low);
	range->max_proto.all = htons(high);
}

static void redirect_print_range(const struct xt_entry_target *target, int save)
{
	const struct nf_nat_range *range = (const void *)target->data;

	if (range->flags & NF_NAT_RANGE_PROTO_SPECIFIED) {
		printf(" %s %hu", save ? "--to-ports" : "redir ports",
		       ntohs(range->min_proto.all));
		if (range->min_proto.all != range->max_proto.all)
			printf("-%hu", ntohs(range->max_proto.all));
	}
	if (range->flags & NF_NAT_RANGE_PROTO_RANDOM)
		printf(" %s", save ? "--random" : "random");
}

static void redirect_print(const void *ip, const struct xt_entry_target *target,
			   int numeric)
{
	redirect_print_range(target, 0);
}

static void redirect_save(const void *ip, const struct xt_entry_target *target)
{
	redirect_print_range(target, 1);
}

static struct xtables_target redirect_tg = {
	.name          = "REDIRECT",
	.version       = XTABLES_VERSION,
	.family        = NFPROTO_IPV6,
	.revision      = 0,
	.size          = XT_ALIGN(sizeof(struct nf_nat_range)),
	.userspacesize = XT_ALIGN(sizeof(struct nf_nat_range)),
	.help          = redirect_help,
	.x6_parse      = redirect_parse,
	.x6_options    = redirect_opts,
	.print         = redirect_print,
	.save          = redirect_save,
};

void _init(void)
{
	xtables_register_target(&redirect_tg);
}
