#ifndef BT10_MLO_LATENCY_H
#define BT10_MLO_LATENCY_H

/* SmartHaul's normal interval is 3 s. Require stable observations over
 * several intervals before changing the TID map. No driver ABI here. */
struct bt10_mlo_window {
	unsigned int candidate, count, cooldown, stale;
	int primed;
};

static int bt10_mlo_score(int txop, int obss, int rssi)
{
	/* TXOP is the OEM free-airtime indicator. Penalize competing BSSes
	 * and weak reception without treating our own traffic as interference. */
	return txop - obss / 2 - (rssi < -65 ? -65 - rssi : 0);
}

static int bt10_mlo_stable(struct bt10_mlo_window *w, unsigned int current,
			   unsigned int proposal, unsigned int min_samples)
{
	if (w->cooldown) {
		w->cooldown--;
		w->count = 0;
		return 0;
	}
	if (!proposal || proposal == current || !(proposal & current)) {
		w->count = 0;
		return 0;
	}
	if (w->candidate != proposal) {
		w->candidate = proposal;
		w->count = 0;
	}
	if (++w->count < (min_samples < 3 ? 3 : min_samples))
		return 0;
	w->count = 0;
	w->cooldown = 5;
	return 1;
}
#endif
