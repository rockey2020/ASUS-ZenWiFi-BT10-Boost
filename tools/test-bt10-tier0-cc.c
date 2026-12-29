/*
 * Standalone ASan + UBSan unit tests for BT10 Tier 0 CC modules:
 *   - patches/kernel-4.19/src/tcp_bbr3.c
 *   - patches/kernel-4.19/src/tcp_roccet.c
 *
 * Build & run:
 *   cc -O1 -g -fsanitize=address,undefined -fno-omit-frame-pointer \
 *      -Wall -Wextra -Werror -Itools/tier0_cc_stubs \
 *      tools/test-bt10-tier0-cc.c -o /tmp/test-bt10-tier0-cc && \
 *      /tmp/test-bt10-tier0-cc
 */

#include <assert.h>
#include <net/tcp.h>

static int bt10_test_pr_err_count;
#undef pr_err_once
#define pr_err_once(fmt, ...) do { \
	if (0) printf(fmt, ##__VA_ARGS__); \
	bt10_test_pr_err_count++; \
} while (0)

/* Directly include real repository Tier 0 CC sources */
#include "../patches/kernel-4.19/src/tcp_bbr3.c"
#include "../patches/kernel-4.19/src/tcp_roccet.c"

/* Compile-time ABI & struct size invariants */
_Static_assert(sizeof(struct bbr3) <= ICSK_CA_PRIV_SIZE,
	       "struct bbr3 exceeds ICSK_CA_PRIV_SIZE (104B)");
_Static_assert(sizeof(struct bbr3) == 104,
	       "struct bbr3 must be compact 104B");
_Static_assert(sizeof(struct roccettcp) <= ICSK_CA_PRIV_SIZE,
	       "struct roccettcp exceeds ICSK_CA_PRIV_SIZE (104B)");
_Static_assert(sizeof(struct roccettcp) == 104,
	       "struct roccettcp must be compact 104B");
_Static_assert(sizeof(struct tcp_skb_bbr_cb) == 8,
	       "struct tcp_skb_bbr_cb must be 8B");
_Static_assert(sizeof(struct tcp_skb_cb) == 72,
	       "struct tcp_skb_cb must be 72B");
_Static_assert(sizeof(struct tcp_skb_cb) + sizeof(struct tcp_skb_bbr_cb) <= 80,
	       "tcp_skb_cb + tcp_skb_bbr_cb must fit in sk_buff.cb[80]");
_Static_assert(offsetof(struct tcp_congestion_ops_ext, ops) == 0,
	       "ops must be first member of tcp_congestion_ops_ext");
_Static_assert(sizeof(struct tcp_bbr_info) == 20,
	       "struct tcp_bbr_info must stay 20B (4.19 UAPI)");

static struct net g_net;

static void init_test_sock(struct tcp_sock *tp, const struct tcp_congestion_ops *ops)
{
	memset(tp, 0, sizeof(*tp));
	memset(&g_net, 0, sizeof(g_net));
	g_net.ipv4.sysctl_tcp_min_tso_segs = 2;
	g_net.ipv4.sysctl_tcp_slow_start_after_idle = 1;
	g_net.ipv4.sysctl_tcp_pacing_ss_ratio = 200;

	tp->inet_conn.icsk_sk.sk_net_ptr = &g_net;
	tp->inet_conn.icsk_sk.sk_max_pacing_rate = ~0UL;
	tp->inet_conn.icsk_sk.sk_pacing_shift = 10;
	tp->inet_conn.icsk_rto = 200; /* 200ms in jiffies (HZ=1000) */
	tp->inet_conn.icsk_ca_ops = ops;
	tp->inet_conn.icsk_ca_state = TCP_CA_Open;

	tp->mss_cache = 1448;
	tp->snd_cwnd = 10;
	tp->prior_cwnd = 10;
	tp->snd_cwnd_clamp = 65535;
	tp->snd_ssthresh = TCP_INFINITE_SSTHRESH;
	tp->srtt_us = 20000 << 3; /* 20ms */
	tp->min_rtt_val = 20000;
	tp->tcp_mstamp = 1000000ULL;
	tp->delivered_mstamp = 1000000ULL;
	tp->packets_out = 10;
	tp->is_cwnd_limited = 1;
}

static void test_bbr3_20bit_sentinels_and_clamping(void)
{
	struct tcp_sock tp;
	struct sock *sk = (struct sock *)&tp;
	struct bbr3 *bbr;
	struct rate_sample rs;

	bt10_stub_jiffies32 = 10000;
	init_test_sock(&tp, &tcp_bbr3_cong_ops_ext.ops);
	bbr3_init(sk);
	bbr = inet_csk_ca(sk);

	/* Sentinel values */
	assert(BBR_INFLIGHT_UNBOUNDED == 0xFFFFFU);
	assert(BBR_INFLIGHT_MAX == 0xFFFFEU);
	assert(bbr->inflight_lo == BBR_INFLIGHT_UNBOUNDED);
	assert(bbr->inflight_hi == BBR_INFLIGHT_UNBOUNDED);
	assert(bbr->bw_probe_up_cnt == BBR_INFLIGHT_UNBOUNDED);
	assert(bbr_inflight_or_inf(bbr->inflight_hi) == ~0U);
	assert(bbr3_inflight_with_headroom(sk) == ~0U);

	/* Non-sentinel saturation clamping: never wrap to 0, never collide with sentinel */
	assert(bbr_clamp_inflight(0xFFFFEU) == 0xFFFFEU);
	assert(bbr_clamp_inflight(0xFFFFFU) == 0xFFFFEU);
	assert(bbr_clamp_inflight(0x100000U) == 0xFFFFEU);
	assert(bbr_clamp_inflight(0xFFFFFFFFU) == 0xFFFFEU);
	assert(bbr_clamp_inflight_u64(0x100000000ULL) == 0xFFFFEU);

	/* Storing sentinel into every 20-bit bitfield reads back identically */
	bbr->inflight_latest = BBR_INFLIGHT_UNBOUNDED;
	bbr->undo_inflight_lo = BBR_INFLIGHT_UNBOUNDED;
	bbr->undo_inflight_hi = BBR_INFLIGHT_UNBOUNDED;
	assert(bbr->inflight_latest == BBR_INFLIGHT_UNBOUNDED);
	assert(bbr->undo_inflight_lo == BBR_INFLIGHT_UNBOUNDED);
	assert(bbr->undo_inflight_hi == BBR_INFLIGHT_UNBOUNDED);

	/* Test bbr3_init_lower_bounds saturation with huge cwnd (> 20-bit) */
	bbr3_reset_lower_bounds(sk);
	assert(bbr->inflight_lo == BBR_INFLIGHT_UNBOUNDED);
	tp.snd_cwnd = 0x100000U;
	bbr3_init_lower_bounds(sk, true);
	assert(bbr->inflight_lo == BBR_INFLIGHT_MAX);
	assert(bbr->inflight_lo != BBR_INFLIGHT_UNBOUNDED);

	bbr3_reset_lower_bounds(sk);
	tp.snd_cwnd = 0xFFFFFFFFU;
	bbr3_init_lower_bounds(sk, false);
	assert(bbr->inflight_lo == BBR_INFLIGHT_MAX);

	/* Test bbr3_probe_inflight_hi_upward saturation without wrap or sentinel collision */
	bbr->inflight_hi = 0xFFFFDU;
	bbr->bw_probe_up_cnt = 1;
	bbr->bw_probe_up_acks = 0;
	bbr->round_start = 0;
	tp.is_cwnd_limited = 1;
	tp.snd_cwnd = 0xFFFFFU;
	memset(&rs, 0, sizeof(rs));
	rs.acked_sacked = 100;
	bbr3_probe_inflight_hi_upward(sk, &rs);
	assert(bbr->inflight_hi == BBR_INFLIGHT_MAX);
	assert(bbr->inflight_hi != BBR_INFLIGHT_UNBOUNDED);

	/* Test with huge delta that would overflow 32-bit if not u64-clamped */
	bbr->inflight_hi = 0xFFFFDU;
	bbr->bw_probe_up_cnt = 1;
	bbr->bw_probe_up_acks = 0;
	rs.acked_sacked = 0xFFFFFFFFU;
	bbr3_probe_inflight_hi_upward(sk, &rs);
	assert(bbr->inflight_hi == BBR_INFLIGHT_MAX);

	/* Test bbr3_adapt_upper_bounds with rs.tx_in_flight == 0xFFFFFU never flips finite inflight_hi to UNBOUNDED */
	bbr->mode = BBR_PROBE_BW;
	bbr->cycle_idx = BBR_BW_PROBE_CRUISE;
	bbr->inflight_hi = 500;
	bbr->bw_probe_samples = 0;
	memset(&rs, 0, sizeof(rs));
	rs.tx_in_flight = TCPCB_IN_FLIGHT_MAX; /* 0xFFFFFU */
	rs.lost = 0;
	{
		struct bbr_context ctx = { .sample_bw = 1000 };
		bbr3_adapt_upper_bounds(sk, &rs, &ctx);
	}
	assert(bbr->inflight_hi == BBR_INFLIGHT_MAX);
	assert(bbr->inflight_hi != BBR_INFLIGHT_UNBOUNDED);

	/* Test bbr3_bound_cwnd_for_inflight_model when both bounds are UNBOUNDED */
	bbr->inflight_hi = BBR_INFLIGHT_UNBOUNDED;
	bbr->inflight_lo = BBR_INFLIGHT_UNBOUNDED;
	tp.snd_cwnd = 0x200000U;
	bbr3_bound_cwnd_for_inflight_model(sk);
	assert(tp.snd_cwnd == 0x200000U);

	/* RT1-1A (DEF-202622-001 / 3A P2-2): rs.tx_in_flight == 0xFFFFFU with high loss
	 * must clamp inflight_hi to BBR_INFLIGHT_MAX (0xFFFFEU), NEVER BBR_INFLIGHT_UNBOUNDED!
	 */
	bbr->mode = BBR_PROBE_BW;
	bbr->cycle_idx = BBR_BW_PROBE_UP;
	bbr->bw_probe_samples = 1;
	bbr->inflight_hi = 50000;
	tp.snd_cwnd = 50000;
	memset(&rs, 0, sizeof(rs));
	rs.tx_in_flight = TCPCB_IN_FLIGHT_MAX; /* 0xFFFFFU */
	rs.lost = 50000; /* > 2% loss */
	rs.is_app_limited = 0;
	{
		struct bbr_context ctx = { .sample_bw = 1000 };
		bbr3_adapt_upper_bounds(sk, &rs, &ctx);
	}
	assert(bbr->inflight_hi == BBR_INFLIGHT_MAX);
	assert(bbr->inflight_hi != BBR_INFLIGHT_UNBOUNDED);

	/* Verify bbr3_inflight_hi_from_lost_skb error path returns ~0U (decoupled from 0xFFFFFU)
	 * and bbr3_handle_inflight_too_high maps ~0U -> BBR_INFLIGHT_UNBOUNDED.
	 */
	{
		struct sk_buff err_skb;
		memset(&err_skb, 0, sizeof(err_skb));
		TCP_SKB_CB(&err_skb)->tcp_gso_segs = 4;
		TCP_SKB_CB(&err_skb)->sacked = TCPCB_LOST; /* avoid WARN_ONCE in suspicious check */
		memset(&rs, 0, sizeof(rs));
		rs.tx_in_flight = 2; /* < pcount(4) => inflight_prev < 0 error sentinel */
		rs.lost = 4;
		assert(bbr3_inflight_hi_from_lost_skb(sk, &rs, &err_skb) == ~0U);
		rs.tx_in_flight = ~0U;
		bbr->inflight_hi = 50000;
		bbr->mode = BBR_PROBE_BW;
		bbr->cycle_idx = BBR_BW_PROBE_UP;
		bbr->bw_probe_samples = 1;
		bbr3_handle_inflight_too_high(sk, &rs, true);
		assert(bbr->inflight_hi == BBR_INFLIGHT_UNBOUNDED);
	}

	/* RT1-1B (DEF-202622-002 / 3A P2-2): huge snd_cwnd = 0x100000U must clamp
	 * bw_probe_up_cnt to BBR_INFLIGHT_MAX (0xFFFFEU), NEVER BBR_INFLIGHT_UNBOUNDED!
	 */
	bbr->bw_probe_up_rounds = 0;
	tp.snd_cwnd = 0x100000U;
	bbr3_raise_inflight_hi_slope(sk);
	assert(bbr->bw_probe_up_cnt == BBR_INFLIGHT_MAX);
	assert(bbr->bw_probe_up_cnt != BBR_INFLIGHT_UNBOUNDED);

	/* DEF-202622-004: mss_cache == 0 in bbr3_main() / bbr3_tso_segs_generic()
	 * must never divide by zero.
	 */
	init_test_sock(&tp, &tcp_bbr3_cong_ops_ext.ops);
	tp.mss_cache = 0;
	bbr3_init(sk);
	memset(&rs, 0, sizeof(rs));
	rs.delivered = 10;
	rs.acked_sacked = 10;
	rs.interval_us = 20000;
	rs.rtt_us = 20000;
	rs.prior_in_flight = 10;
	rs.tx_in_flight = 10;
	bbr3_main(sk, &rs);
	assert(bbr3_tso_segs_goal(sk) >= (u32)g_net.ipv4.sysctl_tcp_min_tso_segs);

	printf("[PASS] test_bbr3_20bit_sentinels_and_clamping\n");
}

static void test_bbr3_u32_wrap_and_probe_wait_ms(void)
{
	struct tcp_sock tp;
	struct sock *sk = (struct sock *)&tp;
	struct bbr3 *bbr;
	struct rate_sample rs;

	/* Signed 32-bit microsecond delta across 0xFFFFFFFFU -> 0x00000000U (~71.5 min wrap) */
	assert(tcp_stamp32_us_delta(0x00000064U, 0xFFFFFF9CU) == 200U);
	assert(tcp_stamp32_us_delta(0xFFFFFF9CU, 0x00000064U) == 0U);
	assert(tcp_stamp32_us_delta(0x00000000U, 0xFFFFFFFFU) == 1U);
	assert(tcp_stamp32_us_delta(0xFFFFFFFFU, 0xFFFFFFFFU) == 0U);

	init_test_sock(&tp, &tcp_bbr3_cong_ops_ext.ops);
	tp.tcp_mstamp = 0xFFFFF000ULL; /* 4096 us before u32 wrap */
	tp.delivered_mstamp = 0xFFFFF000ULL;
	bbr3_init(sk);
	bbr = inet_csk_ca(sk);

	/* Test bbr3_has_elapsed_in_phase across u32 wrap with 2,500,000 us (2.5s) */
	bbr->cycle_mstamp = 0xFFFFF000U;
	tp.tcp_mstamp = 0xFFFFFFFFULL;
	assert(!bbr3_has_elapsed_in_phase(sk, 2500000U));
	tp.tcp_mstamp = 0x100000100ULL; /* wrapped past 2^32 */
	assert(!bbr3_has_elapsed_in_phase(sk, 2500000U));
	tp.tcp_mstamp = 0xFFFFF000ULL + 2500000ULL; /* exact boundary */
	assert(!bbr3_has_elapsed_in_phase(sk, 2500000U));
	tp.tcp_mstamp = 0xFFFFF000ULL + 2500001ULL; /* 1 us past */
	assert(bbr3_has_elapsed_in_phase(sk, 2500000U));

	/* Test ack_epoch_mstamp across u32 wrap inside bbr3_update_ack_aggregation */
	bbr->bw_hi[0] = BW_UNIT / 1000; /* 1 pkt / ms */
	bbr->ack_epoch_mstamp = 0xFFFFFF00U;
	bbr->ack_epoch_acked = 10;
	tp.delivered_mstamp = 0x100000100ULL; /* +512 us across u32 wrap */
	memset(&rs, 0, sizeof(rs));
	rs.acked_sacked = 5;
	rs.delivered = 5;
	rs.interval_us = 20000;
	bbr3_update_ack_aggregation(sk, &rs);
	assert(bbr->ack_epoch_acked == 15);
	assert(bbr->extra_acked[bbr->extra_acked_win_idx] > 0);

	/* Test bbr3_pick_probe_wait u16 ms conversion & bounds */
	bt10_stub_rand_val = 0;
	bbr3_pick_probe_wait(sk);
	assert(bbr->probe_wait_ms == 2000U);

	bt10_stub_rand_val = 999999U;
	bbr3_pick_probe_wait(sk);
	assert(bbr->probe_wait_ms == 3000U);

	/* Verify u16 max probe_wait_ms * USEC_PER_MSEC fits cleanly without u32/s32 overflow */
	bbr->probe_wait_ms = U16_MAX;
	assert((u32)bbr->probe_wait_ms * USEC_PER_MSEC == 65535000U);
	bbr->cycle_mstamp = 0xFFFFFF00U;
	tp.tcp_mstamp = 0xFFFFFF00ULL + 65535000ULL;
	assert(!bbr3_has_elapsed_in_phase(sk, (u32)bbr->probe_wait_ms * USEC_PER_MSEC));
	tp.tcp_mstamp = 0xFFFFFF00ULL + 65535001ULL;
	assert(bbr3_has_elapsed_in_phase(sk, (u32)bbr->probe_wait_ms * USEC_PER_MSEC));

	printf("[PASS] test_bbr3_u32_wrap_and_probe_wait_ms\n");
}

static void test_bbr3_state_machine_and_callbacks(void)
{
	struct tcp_sock tp;
	struct sock *sk = (struct sock *)&tp;
	struct bbr3 *bbr;
	struct rate_sample rs;
	struct sk_buff skb;
	union tcp_cc_info info;
	int attr = 0;
	const struct tcp_congestion_ops_ext *ext;

	/* Registration & ext ops flags */
	bt10_stub_registered_cc_cnt = 0;
	assert(bbr3_register() == 0);
	assert(bt10_stub_registered_cc_cnt == 1);
	assert(strcmp(bt10_stub_registered_cc[0]->name, "bbr3") == 0);
	assert((bt10_stub_registered_cc[0]->flags &
		(TCP_CONG_NON_RESTRICTED | TCP_CONG_FAST_ACK_MODE | TCP_CONG_HAS_EXT_OPS)) ==
	       (TCP_CONG_NON_RESTRICTED | TCP_CONG_FAST_ACK_MODE | TCP_CONG_HAS_EXT_OPS));
	ext = tcp_ca_ext_ops(bt10_stub_registered_cc[0]);
	assert(ext == &tcp_bbr3_cong_ops_ext);
	assert(ext->skb_marked_lost == bbr3_skb_marked_lost);
	assert(ext->tlp_probe_sent == bbr3_tlp_probe_sent);

	bt10_stub_jiffies32 = 10000;
	bt10_stub_rand_val = 0;
	init_test_sock(&tp, &tcp_bbr3_cong_ops_ext.ops);
	bbr3_init(sk);
	bbr = inet_csk_ca(sk);
	assert(bbr->mode == BBR_STARTUP);
	assert(sk->sk_pacing_status == SK_PACING_NEEDED);

	/* 1) STARTUP -> DRAIN via 3 rounds of flat bandwidth */
	for (int round = 0; round < 5; round++) {
		u32 prev_deliv = tp.delivered;
		tp.delivered += 50;
		tp.tcp_mstamp += 20000;
		tp.delivered_mstamp = tp.tcp_mstamp;
		bt10_stub_jiffies32 += 20;
		tp.packets_out = 100;

		memset(&rs, 0, sizeof(rs));
		rs.prior_delivered = prev_deliv;
		rs.delivered = 50;
		rs.acked_sacked = 50;
		rs.interval_us = 20000;
		rs.rtt_us = 20000;
		rs.prior_in_flight = 100;
		rs.tx_in_flight = 100;
		bbr3_main(sk, &rs);
		if (bbr->mode == BBR_DRAIN)
			break;
	}
	assert(bbr->full_bw_reached == 1);
	assert(bbr->mode == BBR_DRAIN);

	/* 2) DRAIN -> PROBE_BW (DOWN) once inflight drops below BDP */
	{
		u32 prev_deliv = tp.delivered;
		tp.delivered += 20;
		tp.tcp_mstamp += 20000;
		tp.delivered_mstamp = tp.tcp_mstamp;
		bt10_stub_jiffies32 += 20;
		tp.packets_out = 10; /* well below BDP (~50) */

		memset(&rs, 0, sizeof(rs));
		rs.prior_delivered = prev_deliv;
		rs.delivered = 20;
		rs.acked_sacked = 20;
		rs.interval_us = 20000;
		rs.rtt_us = 20000;
		rs.prior_in_flight = 80; /* keep in PROBE_DOWN before step 3 drains to CRUISE */
		rs.tx_in_flight = 80;
		bbr3_main(sk, &rs);
	}
	assert(bbr->mode == BBR_PROBE_BW);
	assert(bbr->cycle_idx == BBR_BW_PROBE_DOWN);

	/* 3) PROBE_BW: DOWN -> CRUISE */
	{
		u32 prev_deliv = tp.delivered;
		tp.delivered += 20;
		tp.tcp_mstamp += 20000;
		tp.delivered_mstamp = tp.tcp_mstamp;
		bt10_stub_jiffies32 += 20;
		tp.packets_out = 10;

		memset(&rs, 0, sizeof(rs));
		rs.prior_delivered = prev_deliv;
		rs.delivered = 20;
		rs.acked_sacked = 20;
		rs.interval_us = 20000;
		rs.rtt_us = 20000;
		rs.prior_in_flight = 10;
		rs.tx_in_flight = 10;
		bbr3_main(sk, &rs);
	}
	assert(bbr->mode == BBR_PROBE_BW);
	assert(bbr->cycle_idx == BBR_BW_PROBE_CRUISE);

	/* 4) PROBE_BW: CRUISE -> REFILL after probe_wait_ms elapses */
	{
		u32 prev_deliv = tp.delivered;
		tp.delivered += 20;
		tp.tcp_mstamp += ((u64)bbr->probe_wait_ms + 10ULL) * 1000ULL;
		tp.delivered_mstamp = tp.tcp_mstamp;
		bt10_stub_jiffies32 += bbr->probe_wait_ms + 10;

		memset(&rs, 0, sizeof(rs));
		rs.prior_delivered = prev_deliv;
		rs.delivered = 20;
		rs.acked_sacked = 20;
		rs.interval_us = 20000;
		rs.rtt_us = 20000;
		rs.prior_in_flight = 40;
		rs.tx_in_flight = 40;
		bbr3_main(sk, &rs);
	}
	assert(bbr->mode == BBR_PROBE_BW);
	assert(bbr->cycle_idx == BBR_BW_PROBE_REFILL);

	/* 5) PROBE_BW: REFILL -> UP on next round start */
	{
		u32 prev_deliv = tp.delivered;
		tp.delivered += 30;
		tp.tcp_mstamp += 20000;
		tp.delivered_mstamp = tp.tcp_mstamp;
		bt10_stub_jiffies32 += 20;

		memset(&rs, 0, sizeof(rs));
		rs.prior_delivered = prev_deliv;
		rs.delivered = 30;
		rs.acked_sacked = 30;
		rs.interval_us = 20000;
		rs.rtt_us = 20000;
		rs.prior_in_flight = 50;
		rs.tx_in_flight = 50;
		bbr3_main(sk, &rs);
	}
	assert(bbr->mode == BBR_PROBE_BW);
	assert(bbr->cycle_idx == BBR_BW_PROBE_UP);
	assert(bbr->bw_probe_samples == 1);

	/* 6) skb_marked_lost during PROBE_UP -> cuts inflight_hi, saves undo, enters DOWN */
	memset(&skb, 0, sizeof(skb));
	TCP_SKB_CB(&skb)->tcp_gso_segs = 5;
	TCP_SKB_CB(&skb)->tx.delivered_mstamp = tp.delivered_mstamp;
	TCP_SKB_CB(&skb)->tx.is_app_limited = 0;
	TCP_SKB_BBR_CB(&skb)->tx_in_flight = 100;
	TCP_SKB_BBR_CB(&skb)->tx_lost = tp.lost;
	tp.lost += 5; /* 5/100 = 5% > 2% loss_thresh */

	ext->skb_marked_lost(sk, &skb);
	assert(bbr->loss_yet_in_recovery == 1);
	assert(bbr->undo_inflight_hi == BBR_INFLIGHT_UNBOUNDED);
	assert(bbr->inflight_hi < 100 && bbr->inflight_hi >= 50);
	assert(bbr->undo_state == BBR_UNDO_PROBE_BW_UP);
	assert(bbr->cycle_idx == BBR_BW_PROBE_DOWN);

	/* 7) Spurious loss undo -> restores inflight_hi and returns to REFILL */
	bbr3_undo_cwnd(sk);
	assert(bbr->inflight_hi == BBR_INFLIGHT_UNBOUNDED);
	assert(bbr->mode == BBR_PROBE_BW);
	assert(bbr->cycle_idx == BBR_BW_PROBE_REFILL);

	/* 8) Re-enter UP and test tlp_probe_sent + CA_EVENT_TLP_RECOVERY */
	{
		u32 prev_deliv = tp.delivered;
		tp.delivered += 20;
		tp.tcp_mstamp += 20000;
		tp.delivered_mstamp = tp.tcp_mstamp;
		bt10_stub_jiffies32 += 20;
		memset(&rs, 0, sizeof(rs));
		rs.prior_delivered = prev_deliv;
		rs.delivered = 20;
		rs.acked_sacked = 20;
		rs.interval_us = 20000;
		rs.rtt_us = 20000;
		rs.prior_in_flight = 20;
		rs.tx_in_flight = 20;
		bbr3_main(sk, &rs);
	}
	assert(bbr->cycle_idx == BBR_BW_PROBE_UP);
	assert(bbr->bw_probe_samples == 1);

	/* App-limited TLP probe must NOT cap inflight_hi */
	ext->tlp_probe_sent(sk, true);
	assert(bbr->tlp_orig_data_app_limited == 1);
	bbr->inflight_latest = 20; /* 1 / 21 = 4.7% > 2% */
	bbr3_cwnd_event(sk, CA_EVENT_TLP_RECOVERY);
	assert(bbr->inflight_hi == BBR_INFLIGHT_UNBOUNDED); /* preserved due to app-limited */
	assert(bbr->cycle_idx == BBR_BW_PROBE_DOWN);

	/* Non-app-limited TLP probe in PROBE_UP DOES cap inflight_hi */
	bbr->mode = BBR_PROBE_BW;
	bbr->cycle_idx = BBR_BW_PROBE_UP;
	bbr->bw_probe_samples = 1;
	bbr->inflight_hi = BBR_INFLIGHT_UNBOUNDED;
	bbr->inflight_latest = 20;
	ext->tlp_probe_sent(sk, false);
	assert(bbr->tlp_orig_data_app_limited == 0);
	bbr3_cwnd_event(sk, CA_EVENT_TLP_RECOVERY);
	assert(bbr->inflight_hi != BBR_INFLIGHT_UNBOUNDED);
	assert(bbr->cycle_idx == BBR_BW_PROBE_DOWN);

	/* 9) RTO (TCP_CA_Loss) entry and exit */
	bbr->mode = BBR_PROBE_BW;
	bbr->cycle_idx = BBR_BW_PROBE_CRUISE;
	bbr->inflight_lo = BBR_INFLIGHT_UNBOUNDED;
	tp.snd_cwnd = 40;
	bbr->prior_cwnd = 45;
	bbr3_set_state(sk, TCP_CA_Loss);
	assert(bbr->prev_ca_state == TCP_CA_Loss);
	assert(bbr->inflight_lo == 45);
	tp.snd_cwnd = 4;
	bbr3_set_state(sk, TCP_CA_Open);
	assert(tp.snd_cwnd == 45);

	/* 10) PROBE_RTT entry (after 5000ms without lower RTT) and exit (after 200ms + 1 round) */
	bbr->mode = BBR_PROBE_BW;
	bbr->cycle_idx = BBR_BW_PROBE_CRUISE;
	bbr->idle_restart = 0;
	bbr->probe_rtt_min_stamp = bt10_stub_jiffies32;
	bt10_stub_jiffies32 += 5100; /* > bbr_probe_rtt_win_ms (5000ms) */
	tp.tcp_mstamp += 5100000ULL;
	tp.delivered_mstamp = tp.tcp_mstamp;
	tp.packets_out = 4;
	{
		u32 prev_deliv = tp.delivered;
		tp.delivered += 10;
		memset(&rs, 0, sizeof(rs));
		rs.prior_delivered = prev_deliv;
		rs.delivered = 10;
		rs.acked_sacked = 10;
		rs.interval_us = 20000;
		rs.rtt_us = 25000; /* higher than 20000 min_rtt */
		rs.prior_in_flight = 4;
		rs.tx_in_flight = 4;
		bbr3_main(sk, &rs);
	}
	assert(bbr->mode == BBR_PROBE_RTT);
	assert(bbr->probe_rtt_done_stamp != 0);

	/* Complete 1 round + >200ms in PROBE_RTT -> exits back to PROBE_BW CRUISE */
	bt10_stub_jiffies32 += 250;
	tp.tcp_mstamp += 250000ULL;
	tp.delivered_mstamp = tp.tcp_mstamp;
	{
		u32 prev_deliv = tp.delivered;
		tp.delivered += 10;
		memset(&rs, 0, sizeof(rs));
		rs.prior_delivered = prev_deliv;
		rs.delivered = 10;
		rs.acked_sacked = 10;
		rs.interval_us = 20000;
		rs.rtt_us = 20000;
		rs.prior_in_flight = 4;
		rs.tx_in_flight = 4;
		bbr3_main(sk, &rs);
	}
	assert(bbr->mode == BBR_PROBE_BW);
	assert(bbr->cycle_idx == BBR_BW_PROBE_CRUISE);

	/* 11) bbr3_get_info returns native 20B struct tcp_bbr_info */
	assert(bbr3_get_info(sk, 1U << (INET_DIAG_BBRINFO - 1), &attr, &info) == 20);
	assert(attr == INET_DIAG_BBRINFO);
	assert(info.bbr.bbr_min_rtt == bbr->min_rtt_us);
	assert(info.bbr.bbr_pacing_gain == bbr->pacing_gain);
	assert(info.bbr.bbr_cwnd_gain == bbr->cwnd_gain);

	/* 12) CA_EVENT_TX_START sets idle_restart when app_limited */
	tp.app_limited = 1;
	bbr3_cwnd_event(sk, CA_EVENT_TX_START);
	assert(bbr->idle_restart == 1);
	assert(bbr->ack_epoch_acked == 0);

	bbr3_unregister();
	printf("[PASS] test_bbr3_state_machine_and_callbacks\n");
}

static void test_roccet_params_and_state_machine(void)
{
	struct tcp_sock tp;
	struct sock *sk = (struct sock *)&tp;
	struct roccettcp *ca;
	struct ack_sample as;
	struct rate_sample rs;
	struct kernel_param kp = { .arg = &beta };

	/* 1) bic_scale overflow rejection (22a5b61129a3) & beta bounds */
	bic_scale = INT_MAX / 10 + 1;
	assert(roccet_register() == -EINVAL);
	bic_scale = 0;
	assert(roccet_register() == -EINVAL);
	bic_scale = 41;

	assert(beta_param_set("0", &kp) == -EINVAL);
	assert(beta_param_set("1024", &kp) == -EINVAL);
	assert(beta_param_set("717", &kp) == 0);
	assert(beta == 717);

	bt10_stub_registered_cc_cnt = 0;
	assert(roccet_register() == 0);
	assert(bt10_stub_registered_cc_cnt == 1);
	assert(strcmp(bt10_stub_registered_cc[0]->name, "roccet") == 0);

	/* 2) Init & LAUNCH slow start */
	bt10_stub_jiffies32 = 50000;
	init_test_sock(&tp, &roccet_tcp);
	tp.snd_ssthresh = 30;
	tp.snd_cwnd = 10;
	roccet_init(sk);
	ca = inet_csk_ca(sk);
	assert(ca->state == LAUNCH);
	assert(sk->sk_pacing_status == SK_PACING_NEEDED);

	/* Feed ACKs during LAUNCH -> cwnd grows via slow start and transitions to ORBITER */
	for (int i = 0; i < 6; i++) {
		bt10_stub_jiffies32 += 20;
		as.pkts_acked = 5;
		as.rtt_us = 20000;
		as.in_flight = tp.snd_cwnd;
		roccet_acked(sk, &as);
		memset(&rs, 0, sizeof(rs));
		rs.acked_sacked = 5;
		tp.snd_nxt += 5 * tp.mss_cache;
		tp.snd_una += 5 * tp.mss_cache;
		roccet_control(sk, &rs);
	}
	assert(ca->state == ORBITER);
	assert(tp.snd_cwnd >= 30);
	assert(sk->sk_pacing_rate > 0);

	/* 3) ORBITER congestion avoidance growth */
	{
		u32 cwnd_before = tp.snd_cwnd;
		for (int i = 0; i < 20; i++) {
			bt10_stub_jiffies32 += 25;
			as.pkts_acked = 10;
			as.rtt_us = 20000;
			as.in_flight = tp.snd_cwnd;
			roccet_acked(sk, &as);
			memset(&rs, 0, sizeof(rs));
			rs.acked_sacked = 10;
			tp.snd_nxt += 10 * tp.mss_cache;
			tp.snd_una += 10 * tp.mss_cache;
			roccet_control(sk, &rs);
		}
		assert(tp.snd_cwnd > cwnd_before);
	}

	/* 4) RTO MUST NOT trigger idle restart when packets_out > 0 (19764eae5794) */
	tp.snd_cwnd = 50;
	tp.snd_ssthresh = 35;
	tp.packets_out = 10; /* outstanding packets during RTO retransmit */
	tp.lsndtime = bt10_stub_jiffies32;
	bt10_stub_jiffies32 += tp.inet_conn.icsk_rto + 50; /* delta >= icsk_rto */
	ca->state = ORBITER;
	roccet_cwnd_event(sk, CA_EVENT_TX_START);
	assert(tp.snd_ssthresh == 35);
	assert(tp.snd_cwnd == 50);
	assert(ca->state == ORBITER);

	/* Conversely, true idle (packets_out == 0 && delta >= icsk_rto) DOES restart to LAUNCH */
	tp.packets_out = 0;
	roccet_cwnd_event(sk, CA_EVENT_TX_START);
	assert(tp.snd_ssthresh == 50);
	assert(tp.snd_cwnd == TCP_INIT_CWND);
	assert(ca->state == LAUNCH);

	/* 5) Loss, recovery, and undo */
	ca->state = ORBITER;
	tp.snd_cwnd = 100;
	tp.prior_cwnd = 100;
	u32 new_ssthresh = roccet_recalc_ssthresh(sk);
	assert(new_ssthresh == (100U * 717U) / 1024U);
	roccet_state(sk, TCP_CA_Recovery);
	assert(tp.snd_cwnd == new_ssthresh);
	/* Undo restores prior_cwnd */
	assert(roccet_tcp.undo_cwnd(sk) == 100U);

	/* RTO Loss state resets ca to LAUNCH while keeping ssthresh >= init cwnd
	 * and MUST preserve ca->initialized == 1!
	 */
	tp.snd_ssthresh = new_ssthresh;
	roccet_state(sk, TCP_CA_Loss);
	assert(ca->state == LAUNCH);
	assert(ca->initialized == 1);
	assert(tp.snd_cwnd == TCP_INIT_CWND);
	assert(tp.snd_ssthresh == new_ssthresh);

	/* 6) [3A P0-1] Uninitialized pre-init callbacks (active connect SYN-ACK / NET_XMIT_CN
	 *    in Linux 4.19.294), including jiffies wraparound window [0xFF676980..0xFFFFFFFF]:
	 *    zero pr_err, zero div-by-zero, zero snd_cwnd / pacing pollution; works after init.
	 */
	{
		const u32 jiff_cases[] = { 0xFF676980U, 0xFFFFF000U, 0xFFFFFFFFU };
		bt10_test_pr_err_count = 0;
		for (size_t i = 0; i < sizeof(jiff_cases) / sizeof(jiff_cases[0]); i++) {
			bt10_stub_jiffies32 = jiff_cases[i];
			init_test_sock(&tp, &roccet_tcp);
			ca = inet_csk_ca(sk);
			assert(ca->initialized == 0);
			assert(ca->curr_min_rtt == 0);
			tp.snd_cwnd = 10;
			tp.snd_ssthresh = TCP_INFINITE_SSTHRESH;
			sk->sk_pacing_rate = 0;

			roccet_state(sk, TCP_CA_CWR);
			assert(tp.snd_cwnd == 10);
			assert(roccet_recalc_ssthresh(sk) == 10U);
			roccet_cwnd_event(sk, CA_EVENT_TX_START);
			assert(tp.snd_cwnd == 10);

			as.pkts_acked = 1;
			as.rtt_us = 15000;
			as.in_flight = 1;
			roccet_acked(sk, &as);
			assert(ca->curr_rtt == 0);

			memset(&rs, 0, sizeof(rs));
			rs.acked_sacked = 1;
			roccet_control(sk, &rs);
			assert(tp.snd_cwnd == 10);
			assert(sk->sk_pacing_rate == 0);
			assert(ca->initialized == 0);
		}
		assert(bt10_test_pr_err_count == 0);

		/* Now call roccet_init() and verify normal operation + roccet_reset() keeps initialized=1 */
		roccet_init(sk);
		assert(ca->initialized == 1);
		roccet_reset(sk, ca);
		assert(ca->initialized == 1);

		/* Double div-by-zero defense in roccet_orbiter_update when curr_min_rtt == 0 */
		ca->state = ORBITER;
		ca->curr_min_rtt = 0;
		ca->curr_rtt = 20000;
		ca->last_rtt = 15000;
		roccet_set_next_min_rtt_probe_ts(ca);
		roccet_orbiter_update(sk, 5);
		assert(bt10_test_pr_err_count == 0);
	}

	/* 7) [3A P2-1] Idle restart (CA_EVENT_TX_START) during RTT_PROBE / RTT_PROBE_REFILL
	 *    must reset next_min_rtt_probe (usec) and cwnd_before_min_rtt_probe = 0 so entering
	 *    ORBITER later does NOT immediately false-trigger RTT_PROBE_ENTER.
	 */
	for (int phase = 0; phase < 2; phase++) {
		bt10_stub_jiffies32 = 100000;
		init_test_sock(&tp, &roccet_tcp);
		roccet_init(sk);
		ca = inet_csk_ca(sk);
		ca->curr_rtt = 20000;
		ca->curr_min_rtt = 20000;
		ca->last_rtt = 20000;
		ca->state = RTT_PROBE_ENTER;
		tp.snd_cwnd = 80;
		roccet_enter_min_rtt_probe(sk, jiffies_to_usecs(bt10_stub_jiffies32));
		assert(ca->state == RTT_PROBE);
		assert(ca->cwnd_before_min_rtt_probe == 80);
		assert(ca->next_min_rtt_probe == bt10_stub_jiffies32); /* raw jiffies unit */
		if (phase == 1)
			ca->state = RTT_PROBE_REFILL;

		/* Trigger true idle restart to LAUNCH */
		tp.packets_out = 0;
		tp.lsndtime = bt10_stub_jiffies32;
		bt10_stub_jiffies32 += tp.inet_conn.icsk_rto + 50;
		roccet_cwnd_event(sk, CA_EVENT_TX_START);
		assert(ca->state == LAUNCH);
		assert(ca->cwnd_before_min_rtt_probe == 0);
		assert(!ca->rtt_probe_timers_set);
		assert(ca->next_min_rtt_probe ==
		       jiffies_to_usecs(bt10_stub_jiffies32) +
		       ROCCET_NEXT_MIN_RTT_PROBE_MS * USEC_PER_MSEC);

		/* Re-enter ORBITER shortly after (< 5000ms) -> must stay ORBITER, NOT RTT_PROBE_ENTER */
		bt10_stub_jiffies32 += 100;
		tp.snd_cwnd = 40;
		tp.snd_ssthresh = 40;
		ca->state = ORBITER;
		ca->last_event_time_set = false;
		roccet_set_next_srrtt_check_ts(ca, jiffies_to_usecs(bt10_stub_jiffies32));
		memset(&rs, 0, sizeof(rs));
		rs.acked_sacked = 4;
		roccet_control(sk, &rs);
		assert(ca->state == ORBITER);
		assert(tp.snd_cwnd >= 40);
	}

	/* 8) [3A P2-3] First-sample last_rtt == U32_MAX unsigned jitter & 64-bit cwnd*beta */
	{
		u32 expected_beta_cwnd = (u32)(((u64)6000000U * 717U) / 1024U);
		u32 expected_fc_wmax = (u32)(((u64)6000000U * (1024U + 717U)) / 2048U);

		/* Unsigned jitter: last_rtt == U32_MAX, curr_rtt == 20000 => jitter == U32_MAX - 20000,
		 * so roccet_xj is huge and curr_srrtt=500 must NOT cause a false congestion event.
		 */
		bt10_stub_jiffies32 = 200000;
		init_test_sock(&tp, &roccet_tcp);
		roccet_init(sk);
		ca = inet_csk_ca(sk);
		ca->state = ORBITER;
		ca->curr_rtt = 20000;
		ca->curr_min_rtt = 20000;
		ca->last_rtt = U32_MAX;
		ca->curr_srrtt = 500; /* > sr_rtt_upper_bound (100) */
		ca->last_event_time_set = false;
		roccet_set_next_min_rtt_probe_ts(ca);
		/* Expire next_srrtt_check_ts and make sent_more_than_acked true */
		ca->next_srrtt_check_ts = jiffies_to_usecs(bt10_stub_jiffies32) - 5000000U;
		tp.snd_cwnd = 100;
		tp.snd_nxt = ca->interval_snd_seq_start + 500000U;
		tp.snd_una = ca->interval_una_seq_start;
		roccet_orbiter_update(sk, 2);
		assert(ca->state == ORBITER);
		assert(tp.snd_cwnd >= 100);

		/* Huge cwnd = 6,000,000 (> U32_MAX / 717): zero 32-bit multiplication wraparound */
		tp.snd_cwnd_clamp = 10000000U;
		tp.snd_cwnd = 6000000U;
		ca->state = ORBITER;
		ca->last_max_cwnd = 7000000U;
		assert(roccet_recalc_ssthresh(sk) == expected_beta_cwnd);
		assert(ca->last_max_cwnd == expected_fc_wmax);
		assert(roccet_handle_recovery(sk) == expected_beta_cwnd);

		tp.snd_cwnd = 6000000U;
		ca->state = ORBITER;
		roccet_congestion_event(sk, jiffies_to_usecs(bt10_stub_jiffies32));
		assert(tp.snd_cwnd == expected_beta_cwnd);

		ca->state = RTT_PROBE;
		ca->cwnd_before_min_rtt_probe = 6000000U;
		roccet_min_rtt_probe_ce(ca, 3000000U);
		assert(ca->cwnd_before_min_rtt_probe == expected_beta_cwnd);
	}

	roccet_unregister();
	printf("[PASS] test_roccet_params_and_state_machine\n");
}

int main(void)
{
	bt10_stub_warn_count = 0;
	test_bbr3_20bit_sentinels_and_clamping();
	test_bbr3_u32_wrap_and_probe_wait_ms();
	test_bbr3_state_machine_and_callbacks();
	test_roccet_params_and_state_machine();
	assert(bt10_stub_warn_count == 0);
	printf("ALL TIER0 CC UNIT TESTS PASSED (ASan+UBSan clean, warnings=%d)\n",
	       bt10_stub_warn_count);
	return 0;
}
