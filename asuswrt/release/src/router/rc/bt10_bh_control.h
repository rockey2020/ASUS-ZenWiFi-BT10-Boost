#ifndef BT10_BH_CONTROL_H
#define BT10_BH_CONTROL_H

/* One zero-initialized controller per wireless egress. Keep a stable RTT
 * target across samples. Withdraw and reset when the link or target changes.
 * Rates are kbit/s over dt_ms, backlog is bytes, drops is a packet delta.
 * qtx may be 0 on an unshaped noqueue device. retry is 0..100 or -1.
 * rtt_us is the current peer/gateway probe, not a cumulative average. */
struct bh_sample {
	unsigned dt_ms, tx, rx, qtx, backlog, drops, rate;
	int rtt_us, retry;
	int air_busy; /* 1 only if corroborated per-peer driver pressure */
};

#define BH_HISTORY 8
struct bh_ctrl {
	const char *reason; /* one of the short status codes, never a user string */
	int byte_gap; /* current raw byte coverage veto from the egress reader */
	unsigned tx[BH_HISTORY], rx[BH_HISTORY], delay[BH_HISTORY], idle[BH_HISTORY];
	unsigned pos, count, idle_pos, idle_count, idle_age;
	unsigned smooth_tx, smooth_us, elapsed, wait_ms, evidence, weak;
	unsigned target, reference, loaded_us, floor_us, rx_ref, balanced_ms;
	unsigned confirmed, good, bad, slack, hold, slow_ms, delayed;
	/* The daemon fills these per observation, after sampling the entire group.
	 * tail_us=0 means unavailable. Standalone replay leaves them zero. */
	unsigned multi, sibling_tx, sibling_rx, incomplete, tail_us;
	unsigned sibling_ref, retry_run, tail_run;
	unsigned safe, ramp, probe_ms, backoff, settle, defer; /* defer new moves during a sibling trial */
};

/* Return 0 to leave/restore the original qdisc, otherwise the desired
 * kbit/s. Pass the actual installed rate on the next call. No device I/O. */
unsigned bh_step(struct bh_ctrl *c, const struct bh_sample *s);

#endif
