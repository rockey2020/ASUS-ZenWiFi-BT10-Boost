/* Read-only feedback from the Broadcom scheduler (impl103 bs_data v2).
 * Never clear statistics shared with TAF, Adaptive QoS and station tools.
 * Keep driver aggregation, TID priorities and rate selection under wl control.
 * This is corroborating TX pressure for the upstream shaper, not RTT. */
#ifndef BT10_AIRTIME_H
#define BT10_AIRTIME_H

struct bh_air_sample {
	unsigned index, mask;
	char group[32];
	mac_t addr[RADIOS];
	iov_bs_data_counters_t count[RADIOS];
	time_t when;
};
struct bh_air_table {
	int status;
	union { uint64_t align; unsigned char data[8192]; } reply;
};
/* The daemon has one sampling thread. Fetch each radio at most once per tick. */
static struct bh_air_table air_table[RADIOS];
static struct bh_air_sample air_history[BH_PORTS];

static int air_fetch(int unit_id, char *dev, const mac_t *peer, iov_bs_data_counters_t *out)
{
	struct bh_air_table *t = air_table + unit_id;
	iov_bs_data_struct_t *h = (void *)t->reply.data;
	size_t off = offsetof(iov_bs_data_struct_t, structure_record);
	size_t size = sizeof(iov_bs_data_record_t);
	int found = 0;
	if (!t->status) {
		uint32 flags = SCB_BS_DATA_FLAG_NO_RESET;
		t->status = -1;
		memset(t->reply.data, 0, sizeof(t->reply));
		if (!wl_iovar_getbuf(dev, "bs_data", &flags, sizeof(flags),
		    t->reply.data, sizeof(t->reply)) &&
		    h->structure_version == SCB_BS_DATA_STRUCT_VERSION &&
		    h->structure_count <= (sizeof(t->reply) - off) / size)
			t->status = 1;
	}
	if (t->status < 0) return 0;
	for (unsigned i = 0; i < h->structure_count; i++) {
		/* Packed records begin at offset 4: avoid unaligned uint64 loads. */
		unsigned char *r = t->reply.data + off + size * i;
		if (!same(r + offsetof(iov_bs_data_record_t, station_address), peer)) continue;
		if (found) return 0;
		memcpy(out, r + offsetof(iov_bs_data_record_t, station_counters), sizeof(*out));
		found = 1;
	}
	return found;
}

static int air_delta(const struct bh_air_sample *a, const struct bh_air_sample *b, int *air_us)
{
	uint64_t busy = 0, bytes = 0, total = 0;
	*air_us = -1;
	if (!a->mask || a->index != b->index || a->mask != b->mask ||
	    strcmp(a->group,b->group) || b->when <= a->when || b->when-a->when > 6) return -1;
	for (int i = 0; i < RADIOS; i++) {
		const iov_bs_data_counters_t *x = a->count + i, *y = b->count + i;
		uint64_t dt, air, ack, retry, drop, delivered, wall;
		if (!(b->mask & (1u << i))) continue;
		if (!same(&a->addr[i], &b->addr[i]) || y->throughput < x->throughput)
			return -1;
		dt = (uint32_t)(y->time_delta - x->time_delta);
		wall = (uint64_t)(b->when-a->when)*1000000;
		air = (uint32_t)(y->airtime - x->airtime);
		ack = (uint32_t)(y->acked - x->acked);
		retry = (uint32_t)(y->retry - x->retry);
		drop = (uint32_t)(y->retry_drop - x->retry_drop);
		delivered = y->throughput - x->throughput;
		/* Reject stale timebases, resets and impossible counter changes. */
		if (!dt || dt > 0x80000000u ||
		    ack > 0x80000000u || retry > 0x80000000u || drop > 0x80000000u ||
		    dt < 500000 || dt + 1000000 < wall || dt > wall + 1000000 ||
		    air > dt || delivered > 3000 * dt || (delivered && !ack)) return -1;
		total += air;
		bytes += delivered;
		/* Require high airtime together with retries or exhausted frames.
		 * Weight by delivered bytes; a slow idle sibling must not throttle
		 * the entire aggregate. Never infer a rate from an MCS snapshot. */
		if (ack >= 32 && 100 * air >= 65 * dt &&
		    (100 * retry >= 10 * (ack+retry+drop) || 100 * drop >= 2 * (ack+drop)))
			busy += delivered;
	}
	/* Report a validated window even below the pressure sample minimum.
	 * At most 3 radios x 7 seconds. This is neither per-frame delay nor RTT. */
	*air_us = (int)total;
	if (bytes < 65536) return -1;
	return 4 * busy >= 3 * bytes;
}

static int air_sample(struct survey *s, const struct candidate *c,
		      struct bh_air_sample *now, int aggregate, int *air_us)
{
	unsigned active = c->links.active ?: c->links.mask;
	unsigned mask = aggregate ? active : (1u << c->unit);
	if (!mask || (mask & ~c->links.mask) ||
	    (aggregate && __builtin_popcount(c->links.mask) != (int)c->port.links)) return -1;
	for (int u = 0; u < RADIOS; u++) {
		if (!(mask & (1u << u))) continue;
		now->addr[u] = c->links.addr[u];
		if (!unicast(&now->addr[u]) || unit(s->wl[u].dev) != u ||
		    !air_fetch(u, s->wl[u].dev, &now->addr[u], &now->count[u])) return -1;
	}
	now->index = c->port.index;
	now->mask = mask;
	now->when = s->now;
	strcpy(now->group, c->port.group);
	for (int k = 0; k < BH_PORTS; k++)
		if (air_history[k].index == now->index) return air_delta(&air_history[k], now, air_us);
	return -1;
}
#endif
