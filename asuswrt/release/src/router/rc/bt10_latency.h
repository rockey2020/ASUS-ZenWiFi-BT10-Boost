#ifndef BT10_LATENCY_H
#define BT10_LATENCY_H

/* Pure controller. Samples are about three seconds apart. A zero RTT
 * denotes a missing response, never a fast one. All rates are kbit/s. */
#define LL_TARGETS 4
#define LL_DIRECTIONS 2
struct ll_path {
	unsigned peak, last, stable, busy, cap, base, age, quiet, bypass, slow;
};
struct ll_policy {
	struct ll_path path[LL_DIRECTIONS];
	unsigned baseline[LL_TARGETS], samples[LL_TARGETS];
	unsigned lost, hot, cooldown, low, idle_checks;
	unsigned long long next_idle, next_check;
};
struct ll_sample {
	unsigned rate[LL_DIRECTIONS], shaped[LL_DIRECTIONS];
	unsigned rtt[LL_TARGETS], cpu;
};

static int ll_active(const struct ll_policy *p)
{
	return p->path[0].cap || p->path[1].cap;
}

static inline int ll_trained(const struct ll_policy *p)
{
	unsigned n = 0;
	for (unsigned i = 0; i < LL_TARGETS; ++i)
		if (p->samples[i] >= 3) ++n;
	return n >= 2;
}

/* Release both directions on unreliable accounting or CPU saturation.
 * Never use a shaped measurement as the next line speed estimate. */
static void ll_release(struct ll_policy *p, unsigned wait)
{
	*p = (struct ll_policy){0};
	p->cooldown = wait;
}

static void ll_observe(struct ll_policy *p, const struct ll_sample *s)
{
	unsigned i, valid = 0, high = 0, low = 0;
	int idle = s->rate[0] < 256 && s->rate[1] < 256;
	if (p->cooldown) {
		--p->cooldown;
		return;
	}
	if (idle && !ll_active(p) && p->idle_checks < 3) ++p->idle_checks;
	for (i = 0; i < LL_TARGETS; ++i) {
		unsigned r = s->rtt[i], b = p->baseline[i];
		if (!r) continue;
		if (idle && !ll_active(p)) {
			/* Follow permanent changes in the idle path, but don't
			 * turn a single slow idle sample into a new baseline. */
			p->baseline[i] = !b || r < b ? r : (7*b + r + 4)/8;
			if (p->samples[i] < 3) ++p->samples[i];
		}
		if (p->samples[i] < 3 || !b) continue;
		++valid;
		if (r >= b + 20) ++high;
		if (r <= b + 8) ++low;
	}
	p->lost = valid < 2 ? p->lost + 1 : 0;
	p->hot = s->cpu >= 92 ? p->hot + 1 : 0;
	if (ll_active(p) && (p->hot >= 2 || p->lost >= 3)) {
		ll_release(p, 60);
		return;
	}
	p->low = low >= 2 && !high ? p->low + 1 : 0;
	for (i = 0; i < LL_DIRECTIONS; ++i) {
		struct ll_path *d = &p->path[i];
		unsigned r = s->rate[i], prev = d->last;
		d->last = r;
		if (!d->cap) {
			/* Stable plateau, at least 1 Mbit/s. Ignore ACK traffic,
			 * one-off bursts, unrelated remote spikes and small loads. */
			unsigned common = r < prev ? r : prev;
			if (common > d->peak) d->peak = common;
			if (++d->age >= 20) {
				d->peak = d->peak * 95 / 100;
				d->age = 0;
			}
			if (r < 1000 || r < d->peak * 85 / 100 ||
			    r < prev * 85 / 100 || r > prev * 115 / 100 ||
			    r < s->rate[1-i] / 4 || high < 2 || s->cpu >= 80) {
				d->stable = 0;
				continue;
			}
			if (++d->stable >= 3) {
				d->base = r > d->peak ? r : d->peak;
				d->cap = d->base * 95 / 100;
				d->age = 0;
			}
			continue;
		}
		++d->age;
		d->quiet = r < d->cap / 2 ? d->quiet + 1 : 0;
		d->bypass = r >= d->cap / 2 && (s->shaped[i] < r / 2 ||
			r > d->cap * 120 / 100) ? d->bypass + 1 : 0;
		/* A collapse in usable throughput may be CPU or driver cost.
		 * Relinquish the queue even if accounting still looks correct. */
		d->slow = r >= 256 && r < d->base * 80 / 100 ? d->slow + 1 : 0;
		if (d->bypass >= 2 || d->slow >= 3) {
			ll_release(p, 100);
			return;
		}
		if (d->quiet >= 10 || d->age >= 200) {
			/* Bound a mistaken estimate even under a continuous transfer.
			 * Allow a new unshaped plateau measurement. */
			*d = (struct ll_path){0};
			continue;
		}
		d->busy = high >= 2 && r >= d->cap * 85 / 100 ? d->busy + 1 : 0;
		if (d->age % 4) continue;
		if (d->busy >= 3) {
			unsigned floor = d->base * 90 / 100;
			if (d->cap <= floor) {
				/* Increased queuing did not respond to rate control. */
				ll_release(p, 60);
				return;
			}
			d->cap -= d->base * 2 / 100;
			if (d->cap < floor) d->cap = floor;
			d->busy = 0;
		} else if (p->low >= 4 && r >= d->cap * 85 / 100) {
			unsigned top = d->base * 98 / 100;
			d->cap += d->base / 100;
			if (d->cap > top) d->cap = top;
		}
	}
}
#endif
