/* Bounded per-egress feedback. All times and rates use integer units.
 * A shared RTT can be elevated by other links or the reverse direction.
 * Demand, directional evidence and a measured improvement are all required
 * before keeping a queue. Never infer a line rate from a quiet window. */
#include "bt10_bh_control.h"
#include <stdint.h>
#include <string.h>

#define BH_MIN 1000U
#define BH_MAX 2500000U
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
static unsigned withdraw(struct bh_ctrl *c, unsigned pause)
{
	c->count = c->pos = c->elapsed = c->evidence = c->dominant = 0;
	c->smooth_tx = c->smooth_us = c->rx_ref = c->balanced_ms = 0;
	c->target = c->reference = c->loaded_us = c->floor_us = 0;
	c->confirmed = c->good = c->bad = c->slack = c->hold = 0;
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
		(uint64_t)s->drops * 1000 >= s->dt_ms || s->retry >= 15;
}

static unsigned observe(struct bh_ctrl *c, const struct bh_sample *s)
{
	unsigned low, high, delay, base = 0, seed;
	int local = pressure(s), mixed = s->rx * 2 > s->tx;
	/* Bidirectional traffic is OK. If RX is substantial, require recent
	 * corroboration on this egress instead of attributing a shared RTT
	 * increase to all links in a group. */
	c->evidence = smaller(c->evidence + local, 4);
	if (!local && c->evidence)
		c->evidence--;
	c->dominant = s->rx * 4 <= s->tx ? smaller(c->dominant + 1, 8) : 0;
	c->balanced_ms = mixed && s->rx * 4 <= s->tx * 5 ?
		smaller(60000, c->balanced_ms + s->dt_ms) : 0;
	if (c->count < 3 || c->elapsed < 5000)
		return 0;
	low = quantile(c->tx, c->count, 25);
	high = quantile(c->tx, c->count, 75);
	if (low < scale(high, 80, 100) || s->tx < scale(low, 90, 100) ||
	    s->tx > scale(high, 115, 100))
		return 0;
	/* A noqueue radio may expose neither local counters nor retry data.
	 * Only explore a balanced flow after a longer stable two-way run.
	 * The reverse load must persist through the benefit check below. */
	if (mixed && c->evidence < 2 &&
	    (c->balanced_ms < 24000 || c->count < BH_HISTORY ||
	     low < scale(high, 90, 100) ||
	     quantile(c->rx, c->count, 25) < scale(quantile(c->rx, c->count, 75), 90, 100)))
		return 0;
	delay = quantile(c->delay, c->count, 25);
	if (c->idle_count >= 2)
		base = quantile(c->idle, c->idle_count, 25);
	if (base) {
		if (delay < base + larger(6000, base / 2))
			return 0;
	} else {
		/* Cold, already busy link. No fabricated idle measurement. With
		 * no hardware evidence allow only a longer, TX-dominant probe. */
		if (delay < 12000 || c->count < 5 || c->elapsed < 9000)
			return 0;
		if (!mixed && c->evidence < 2 && (c->dominant < 8 || c->elapsed < 15000 ||
		    low < scale(high, 90, 100)))
			return 0;
	}
	if ((unsigned)s->rtt_us < scale(delay, 85, 100))
		return 0;
	seed = smaller(low, smaller(c->smooth_tx, s->tx));
	if (scale(seed, 92, 100) < BH_MIN || seed > BH_MAX)
		return 0;
	withdraw(c, 0);
	c->reference = seed;
	c->loaded_us = delay;
	c->rx_ref = mixed ? s->rx : 0;
	return c->target = scale(seed, 92, 100);
}

static unsigned regulate(struct bh_ctrl *c, const struct bh_sample *s)
{
	unsigned us = s->rtt_us, low, high, threshold, step;
	unsigned limit = smaller(scale(c->loaded_us, 80, 100), c->loaded_us - 3000);
	int gain = us <= limit;
	int slack = s->tx < scale(s->rate, 80, 100);

	/* A trial is provisional. Require two good windows with demand still
	 * present, not just a single fast reply after an upload ended. */
	if (!c->confirmed) {
		if (s->tx < scale(s->rate, 85, 100) || us > c->loaded_us + 10000 ||
		    (c->rx_ref && (s->rx < scale(c->rx_ref, 80, 100) ||
		     s->rx > scale(c->rx_ref, 125, 100))))
			return withdraw(c, 60000);
		c->good = gain ? c->good + 1 : 0;
		if (c->good >= 2 && c->elapsed >= 3000) {
			c->confirmed = 1;
			c->good = 0;
		} else if ((c->count >= 4 && c->elapsed >= 4000) || c->elapsed >= 12000)
			return withdraw(c, 120000);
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
	if (c->slack >= 2 || c->bad >= 3 || us > c->loaded_us + 15000)
		return withdraw(c, 20000);

	/* Reduce once per pressure episode, then allow the next windows to
	 * settle. A large capacity drop causes release and remeasurement,
	 * never an endless ladder of cuts or a standing low cap. */
	c->hold = c->hold > s->dt_ms ? c->hold - s->dt_ms : 0;
	if (us > threshold && (c->smooth_us > threshold || c->bad || pressure(s))) {
		if (!c->hold && !slack) {
			unsigned next = scale(s->rate, 90, 100);
			if (next < BH_MIN || next < scale(c->reference, 70, 100))
				return withdraw(c, 20000);
			c->target = next;
			c->hold = 6000;
		}
	} else if (!c->hold && high <= threshold && c->smooth_us <= threshold &&
		   !slack && s->tx >= scale(s->rate, 93, 100) &&
		   c->smooth_tx >= scale(s->rate, 90, 100)) {
		/* Add 2% of a fixed capacity reference per two seconds. Rebase
		 * only after sustained growth, allowing large speed changes. */
		if (c->smooth_tx > scale(c->reference, 150, 100))
			c->reference = c->smooth_tx;
		step = larger(1, scale(c->reference, s->dt_ms, 100000));
		c->target = smaller(BH_MAX, s->rate + smaller(step, s->rate / 20));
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
		return withdraw(c, 30000);
	}
	c->idle_age = smaller(BH_BASE_AGE, c->idle_age + s->dt_ms);
	if (c->idle_age >= BH_BASE_AGE)
		c->idle_count = c->idle_pos = 0;
	c->wait_ms = c->wait_ms > s->dt_ms ? c->wait_ms - s->dt_ms : 0;
	if (s->tx < BH_MIN) {
		if (!s->rate && s->tx + s->rx <= 512) {
			c->idle[c->idle_pos] = s->rtt_us;
			c->idle_pos = (c->idle_pos + 1) % BH_HISTORY;
			c->idle_count = smaller(BH_HISTORY, c->idle_count + 1);
			c->idle_age = 0;
		}
		return withdraw(c, c->wait_ms);
	}
	if ((s->rate || s->qtx) && (s->qtx < scale(s->tx, 80, 100) ||
	    s->qtx > scale(s->tx, 125, 100)))
		return withdraw(c, 30000);
	/* ACK traffic under heavy download is not an uplink bottleneck. */
	if (s->rx > 2 * s->tx)
		return withdraw(c, c->wait_ms);
	if (s->rate && (s->tx > scale(s->rate, 115, 100) ||
	    (s->drops >= 8 && (uint64_t)s->drops * 12000 * 100 >
	     (uint64_t)s->tx * s->dt_ms * 8)))
		return withdraw(c, 30000);
	if (c->wait_ms)
		return 0;
	record(c, s);
	return s->rate ? regulate(c, s) : observe(c, s);
}
