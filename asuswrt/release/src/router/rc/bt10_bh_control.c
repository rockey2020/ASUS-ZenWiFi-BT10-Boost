/* Bounded per-egress feedback. All times and rates use integer units.
 * A shared RTT can be elevated by other links or the reverse direction.
 * Demand, directional evidence and a measured improvement are all required
 * before keeping a queue. Never infer a line rate from a quiet window. */
#include "bt10_bh_control.h"
#include <stdint.h>
#include <string.h>

#define BH_MIN 1000U
#define BH_MAX 10000000U
#define BH_BASE_AGE 600000U

static unsigned smaller(unsigned a, unsigned b)
{
	return a < b ? a : b;
}

static unsigned larger(unsigned a, unsigned b)
{
	return a > b ? a : b;
}

static unsigned scale(unsigned x, unsigned num, unsigned den)
{
	return (unsigned)((uint64_t)x * num / den);
}

/* The small fixed-size history also bounds CPU use on the ARM target. */
static unsigned quantile(const unsigned *data, unsigned n, unsigned pct)
{
	unsigned sorted[BH_HISTORY], i, j;
	if (!n)
		return 0;
	if (n > BH_HISTORY)
		n = BH_HISTORY;
	for (i = 0; i < n; i++) {
		for (j = i; j && sorted[j - 1] > data[i]; j--)
			sorted[j] = sorted[j - 1];
		sorted[j] = data[i];
	}
	return sorted[((n - 1) * pct + 50) / 100];
}

static unsigned ewma(unsigned old, unsigned value, unsigned dt)
{
	if (!old)
		return value;
	if (value >= old)
		return old + scale(value - old, dt, 5000 + dt);
	return old - scale(old - value, dt, 5000 + dt);
}

/* Keep only recent quiet RTT samples when withdrawing a valid experiment. */
static unsigned withdraw(struct bh_ctrl *c, unsigned pause, const char *reason)
{
	c->reason = reason;
	c->count = c->pos = c->elapsed = c->evidence = c->weak = 0;
	c->smooth_tx = c->smooth_us = c->rx_ref = c->balanced_ms = 0;
	c->target = c->reference = c->loaded_us = c->floor_us = 0;
	c->confirmed = c->good = c->bad = c->slack = c->hold = 0;
	c->safe = c->ramp = c->probe_ms = c->slow_ms = c->delayed = 0;
	c->settle = c->backoff = 0;
	c->sibling_ref = c->retry_run = c->tail_run = 0;
	c->wait_ms = pause;
	return 0;
}

static void record(struct bh_ctrl *c, const struct bh_sample *s)
{
	c->tx[c->pos] = s->tx;
	c->rx[c->pos] = s->rx;
	c->delay[c->pos] = s->rtt_us;
	c->pos = (c->pos + 1) % BH_HISTORY;
	c->count = smaller(c->count + 1, BH_HISTORY);
	c->elapsed = smaller(c->elapsed + s->dt_ms, 60000);
	c->smooth_tx = ewma(c->smooth_tx, s->tx, s->dt_ms);
	c->smooth_us = ewma(c->smooth_us, s->rtt_us, s->dt_ms);
}

static int pressure(const struct bh_sample *s)
{
	/* At least one ms of local backlog, repeated drops or MAC retries. */
	return (uint64_t)s->backlog * 8 >= s->tx ||
		(uint64_t)s->drops * 1000 >= s->dt_ms || s->retry >= 15 || s->air_busy == 1;
}

static unsigned observe(struct bh_ctrl *c, const struct bh_sample *s)
{
	unsigned low, high, delay, base = 0, seed;
	int local = pressure(s), mixed = s->rx * 4 > s->tx, weak;
	c->evidence = smaller(c->evidence + local, 4);
	if (!local && c->evidence)
		c->evidence--;
	weak = c->evidence < 2;
	c->balanced_ms = s->rx * 4 <= s->tx * 5 ?
		smaller(60000, c->balanced_ms + s->dt_ms) : 0;
	c->reason = c->defer ? "sibling" : "learning";
	if (c->defer || c->count < 3 || c->elapsed < 5000)
		return 0;
	c->reason = "unstable";
	low = quantile(c->tx, c->count, 25);
	high = quantile(c->tx, c->count, 75);
	if (low < scale(high, 80, 100) || s->tx < scale(low, 90, 100) ||
	    s->tx > scale(high, 115, 100))
		return 0;
	/* Without local corroboration, small background flows do not justify
	 * a probe. Increase observation from 16 to 24 s as RX/TX goes from
	 * 25% to 100%. Require stable reverse demand through the experiment. */
	/* An RTT shared by two real TX queues cannot identify the slower
	 * queue by itself. Keep the weak fallback for a sole egress only. */
	if (c->multi && (!local || weak)) {
		c->reason = "evidence";
		return 0;
	}
	if (weak) {
		unsigned ratio = smaller(100, scale(s->rx, 100, s->tx));
		unsigned ms = 16000 + (ratio > 25 ? scale(ratio - 25, 8000, 75) : 0);
		c->reason = "evidence";
		if (low < 10000 || c->balanced_ms < ms || c->count < BH_HISTORY ||
		    low < scale(high, 90, 100) || (mixed &&
		    quantile(c->rx, c->count, 25) < scale(quantile(c->rx, c->count, 75), 90, 100)))
			return 0;
	}
	c->reason = "latency";
	delay = quantile(c->delay, c->count, 25);
	if (c->idle_count >= 2)
		base = quantile(c->idle, c->idle_count, 25);
	if (base) {
		if (delay < base + larger(6000, base / 2))
			return 0;
	} else {
		/* Cold, already busy link. No fabricated idle measurement. */
		if (c->count < 5 || c->elapsed < 9000) {
			c->reason = "learning";
			return 0;
		}
		/* Only fresh local pressure plus previous corroboration can
		 * lower the cold-start floor. Isolated RTT spikes never qualify. */
		if (delay < (!weak && local ? 9000U : 12000U))
			return 0;
	}
	if ((unsigned)s->rtt_us < scale(delay, 85, 100))
		return 0;
	seed = smaller(low, smaller(c->smooth_tx, s->tx));
	if (scale(seed, 92, 100) < BH_MIN || seed > BH_MAX)
		return 0;
	withdraw(c, 0, "trial");
	c->weak = weak;
	c->reference = seed;
	c->loaded_us = delay;
	c->rx_ref = mixed ? s->rx : 0;
	c->sibling_ref = c->multi ? c->sibling_tx : 0;
	return c->target = scale(seed, 92, 100);
}

static unsigned regulate(struct bh_ctrl *c, const struct bh_sample *s)
{
	unsigned us = s->rtt_us, low, high, threshold;
	unsigned limit = smaller(scale(c->loaded_us, 80, 100), c->loaded_us - 3000);
	int gain = us <= limit;
	int local = pressure(s);
	int slack = s->tx < scale(s->rate, 80, 100);
	int demand = s->tx >= scale(s->rate, 93, 100);
	c->reason = !c->confirmed ? "trial" : c->safe ? "increase" : "hold";

	/* A provisional cap has to retain actual demand. When initial
	 * telemetry was inconclusive require local evidence under the cap:
	 * unrelated recovery of a shared RTT alone cannot confirm it. */
	if (!c->confirmed) {
		/* A disappearing sibling can make the shared echo look better
		 * even if this limiter had no effect. Compare total demand too. */
		if (c->multi && c->sibling_ref &&
		    s->tx + c->sibling_tx < scale(c->reference + c->sibling_ref, 80, 100))
			return withdraw(c, 30000, "shift");
		if (s->tx < scale(s->rate, 85, 100) || us > c->loaded_us + 10000 ||
		    (c->rx_ref && (s->rx < scale(c->rx_ref, 80, 100) ||
		     s->rx > scale(c->rx_ref, 125, 100))))
			return withdraw(c, 60000, "no-gain");
		c->good = gain && (!c->weak || demand) ? c->good + 1 : 0;
		if (!c->good) c->evidence = 0;
		else if (local) c->evidence++;
		if (c->good >= 2 && c->elapsed >= 3000 && (!c->weak || c->evidence)) {
			c->confirmed = 1;
			c->reason = "hold";
			c->good = 0;
			c->hold = 4000;
		} else if ((c->count >= 4 && c->elapsed >= 4000) || c->elapsed >= 12000)
			return withdraw(c, 120000, "no-gain");
		else
			return c->target;
	}

	low = quantile(c->delay, c->count, 25);
	high = quantile(c->delay, c->count, 75);
	if (!c->floor_us || low < c->floor_us)
		c->floor_us = low;
	threshold = smaller(limit, c->floor_us + larger(4000, c->floor_us / 2));
	c->slack = slack ? c->slack + 1 : 0;
	c->bad = gain ? 0 : c->bad + 1;
	c->slow_ms = demand ? 0 : c->slow_ms + s->dt_ms;
	if (c->slack >= 2 || c->bad >= 3 || c->slow_ms >= 12000)
		return withdraw(c, 20000, c->bad >= 3 ? "no-gain" : "slack");

	/* A stale tail cannot trigger a cut. Require consecutive current
	 * elevations with pressure. A sustained retry rise vetoes capacity
	 * probes but never lowers a healthy link by itself. */
	c->retry_run = s->retry >= 25 ? smaller(c->retry_run + 1, 3) : 0;
	c->tail_run = c->tail_us > threshold && us > c->floor_us + 2000 && local ?
		smaller(c->tail_run + 1, 3) : 0;

	/* Each increase is a reversible experiment. Require two low-delay
	 * samples actually delivering more traffic. Bound inconclusive trials
	 * and revert to the last known good class without replacing the queue. */
	if (c->safe) {
		int improved = us <= threshold && demand && s->tx > c->safe &&
			c->retry_run < 2 && c->tail_run < 2;
		c->probe_ms += s->dt_ms;
		c->good = improved ? c->good + 1 : 0;
		if (c->good >= 2 && c->probe_ms >= 3000) {
			c->ramp = smaller(c->ramp + 1, 4);
			c->backoff = 0;
			c->reason = "hold";
			if (s->tx > scale(c->reference, 150, 100))
				c->reference = s->tx;
			c->hold = 4000;
		} else if (c->probe_ms >= 12000 || (!improved && c->delayed)) {
			c->target = c->safe;
			c->reason = "rollback";
			c->ramp = 0;
			/* A stable bottleneck should not see the same failed probe
			 * every few seconds. A real gain clears this backoff. */
			c->backoff = smaller(c->backoff + 20000, 60000);
			c->hold = c->backoff;
			c->slow_ms = c->slack = 0;
		} else {
			c->delayed = !improved;
			return c->target;
		}
		c->safe = c->probe_ms = c->good = c->delayed = 0;
		return c->target;
	}

	/* An isolated RTT spike or a change on a sibling must not cut every
	 * egress. Require consecutive observations with local TX pressure.
	 * The cooldown for raising the rate never delays a necessary cut. */
	c->hold = c->hold > s->dt_ms ? c->hold - s->dt_ms : 0;
	c->settle = c->settle > s->dt_ms ? c->settle - s->dt_ms : 0;
	c->delayed = (us > threshold || (c->tail_run >= 2 && c->retry_run >= 2)) &&
		local && demand && !c->defer ?
		smaller(c->delayed + 1, 2) : 0;
	if (c->delayed >= 2 && !c->settle) {
		unsigned next = scale(s->rate, 90, 100);
		if (next < BH_MIN || next < scale(c->reference, 70, 100))
			return withdraw(c, 20000, "no-gain");
		c->target = next;
		c->reason = "decrease";
		c->hold = c->settle = 8000;
		c->delayed = c->ramp = 0;
	} else if (!c->hold && !c->defer && (c->retry_run || c->tail_run >= 2)) {
		c->reason = "guard";
	} else if (!c->hold && !c->defer && us <= threshold && high <= threshold &&
		   c->smooth_us <= threshold && demand &&
		   c->smooth_tx >= scale(s->rate, 90, 100) && s->rate < BH_MAX) {
		/* Positive feedback accelerates subsequent steps from 2% to 10%.
		 * A failed probe resets the growth rate even on a multi-Gbit path. */
		unsigned step = scale(s->rate, 2 + 2 * c->ramp, 100);
		c->safe = s->rate;
		c->reason = "increase";
		c->target = smaller(BH_MAX, s->rate + step);
	}
	return c->target;
}

unsigned bh_step(struct bh_ctrl *c, const struct bh_sample *s)
{
	if (!c)
		return 0;
	if (!s || s->dt_ms < 500 || s->dt_ms > 10000 || s->rtt_us <= 0 ||
	    s->rtt_us > 2000000 || s->retry < -1 || s->retry > 100 ||
	    s->tx > 20000000 || s->rx > 20000000 || s->qtx > 20000000 ||
	    s->drops > 100000 * s->dt_ms || s->backlog > 128 * 1024 * 1024 ||
	    s->rate != c->target || (s->rate && s->rate < BH_MIN) ||
	    s->rate > BH_MAX) {
		memset(c, 0, sizeof(*c));
		return withdraw(c, 30000, s && s->rtt_us <= 0 ? "missing-rtt" : "invalid");
	}
	c->idle_age = smaller(BH_BASE_AGE, c->idle_age + s->dt_ms);
	if (c->idle_age >= BH_BASE_AGE)
		c->idle_count = c->idle_pos = 0;
	c->wait_ms = c->wait_ms > s->dt_ms ? c->wait_ms - s->dt_ms : 0;
	if (s->tx < BH_MIN) {
		/* RTT belongs to the whole group. A load on another local
		 * egress, including RX alone, must not raise the idle floor. */
		if (!s->rate && !c->incomplete &&
		    (uint64_t)s->tx + s->rx + c->sibling_tx + c->sibling_rx <= 512) {
			c->idle[c->idle_pos] = s->rtt_us;
			c->idle_pos = (c->idle_pos + 1) % BH_HISTORY;
			c->idle_count = smaller(BH_HISTORY, c->idle_count + 1);
			c->idle_age = 0;
		}
		return withdraw(c, c->wait_ms, "idle");
	}
	/* Mode B coexistence: during observing (s->rate == 0), keep hardware
	 * acceleration (Archer/FlowCache/PKTFWD) 100% active without false
	 * coverage vetoes. Enforce strict byte coverage once HTB is installed. */
	if (s->rate && (c->byte_gap ||
	    s->qtx < scale(s->tx, 80, 100) || s->qtx > scale(s->tx, 125, 100)))
		return withdraw(c, 30000, "coverage");
	/* ACK traffic under heavy download is not an uplink bottleneck. */
	if (s->rx > 2 * s->tx)
		return withdraw(c, c->wait_ms, "reverse");
	if (s->rate && (s->tx > scale(s->rate, 115, 100) ||
	    (s->drops >= 8 && (uint64_t)s->drops * 12000 * 100 >
	     (uint64_t)s->tx * s->dt_ms * 8)))
		return withdraw(c, 30000, "excess");
	if (c->wait_ms) {
		c->reason = "cooldown";
		return 0;
	}
	record(c, s);
	return s->rate ? regulate(c, s) : observe(c, s);
}
