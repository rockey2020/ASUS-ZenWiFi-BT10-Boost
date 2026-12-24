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
};

#define BH_HISTORY 8
struct bh_ctrl {
	unsigned tx[BH_HISTORY], rx[BH_HISTORY], delay[BH_HISTORY], idle[BH_HISTORY];
	unsigned pos, count, idle_pos, idle_count, idle_age;
	unsigned smooth_tx, smooth_us, elapsed, wait_ms, evidence, dominant;
	unsigned target, reference, loaded_us, floor_us, rx_ref, balanced_ms;
	unsigned confirmed, good, bad, slack, hold;
};

/* Return 0 to leave/restore the original qdisc, otherwise the desired
 * kbit/s. Pass the actual installed rate on the next call. No device I/O. */
unsigned bh_step(struct bh_ctrl *c, const struct bh_sample *s);

#endif
