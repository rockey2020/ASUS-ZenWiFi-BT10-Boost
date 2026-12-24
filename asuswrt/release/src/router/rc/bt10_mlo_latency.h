#ifndef BT10_MLO_LATENCY_H
#define BT10_MLO_LATENCY_H

#include <stddef.h>
#include <wlutils.h>

/* Included by smarthaul.c. This is a veto on an OEM reduction, never a
 * second TID-map writer. No counters, identifiers or state go to flash. */
#ifndef BT10_MLO_STATUS
#define BT10_MLO_STATUS "/var/run/bt10-mlo-latency.status"
#endif

struct bt10_mlo_sample {
	struct ether_addr sta;
	uint32 acked, retries, drops, airtime, associated;
	uint16 channel;
	int rssi;
};

struct bt10_mlo_history {
	struct bt10_mlo_sample last[2]; /* 6 GHz, 5 GHz */
	long sampled, hold_until;
	unsigned candidate, consecutive, held, protect;
};

static struct bt10_mlo_history bt10_history[MAP_MAX_AGENT_COUNT];
static struct {
	int mode, oem;
	unsigned valid, ready, assisted;
	long now;
} bt10_tick;

static void bt10_mlo_clear(void)
{
	memset(bt10_history, 0, sizeof(bt10_history));
	memset(&bt10_tick, 0, sizeof(bt10_tick));
	unlink(BT10_MLO_STATUS);
}

static void bt10_mlo_begin(int oem)
{
	int mode = nvram_match("bt10_mlo_latency", "2") ? 2 :
	           nvram_match("bt10_mlo_latency", "1") ? 1 : 0;

	/* cfg_obstatus 1 is OB_TYPE_OFF. Leave discovery and pairing alone. */
	if (!nvram_match("x_Setting", "1") || !nvram_match("sw_mode", "1") ||
	    nvram_get_int("re_mode") || !nvram_match("mld_enable", "1") ||
	    nvram_get_int("cfg_obstatus") > 1 || nvram_get_int("sh_algo_stop"))
		mode = 0;
	if (mode != bt10_tick.mode || oem != bt10_tick.oem)
		bt10_mlo_clear();
	bt10_tick.mode = mode;
	bt10_tick.oem = oem;
	bt10_tick.valid = bt10_tick.ready = bt10_tick.assisted = 0;
	bt10_tick.now = uptime();
}

static void bt10_mlo_publish(void)
{
	char tmp[] = BT10_MLO_STATUS ".XXXXXX", line[96];
	int n, fd, ok;

	if (!bt10_tick.mode)
		return;
	n = snprintf(line, sizeof(line), "%d %d %u %u %u %u %ld\n",
	             bt10_tick.mode, bt10_tick.oem, g_algo.mbh_cnt,
	             bt10_tick.valid, bt10_tick.ready, bt10_tick.assisted, bt10_tick.now);
	fd = mkstemp(tmp);
	if (fd < 0) {
		unlink(BT10_MLO_STATUS);
		return;
	}
	ok = write(fd, line, n) == n;
	if (close(fd) || !ok || rename(tmp, BT10_MLO_STATUS)) {
		unlink(tmp);
		unlink(BT10_MLO_STATUS);
	}
}

/* A peer MLD address need not be its per-link station address. Use the
 * actual BSSID and authorize each bs_data row via the v8 sta_info reply.
 * BT10 firmware and host IOCTL fields are both little endian. */
static int bt10_mlo_read(const sh_mlo_link_info_t *ap, const struct ether_addr *peer,
                         struct bt10_mlo_sample *out)
{
	char ifname[IFNAMSIZ];
	struct ether_addr bssid;
	union { iov_bs_data_struct_t data; char bytes[4096]; } bs = {0};
	uint32 flags = SCB_BS_DATA_FLAG_NO_RESET;
	int sub, found = 0;
	unsigned i;
	const unsigned limit = (sizeof(bs) - offsetof(iov_bs_data_struct_t, structure_record))
	                       / sizeof(iov_bs_data_record_t);

	/* BT10 has one physical and up to three secondary BSSes per radio. */
	for (sub = 0; sub <= 3; ++sub) {
		if (sub)
			snprintf(ifname, sizeof(ifname), "wl%u.%d", ap->wlc_unit, sub);
		else
			snprintf(ifname, sizeof(ifname), "wl%u", ap->wlc_unit);
		/* The physical Broadcom netdev may be ethN. Keep the BSSID
		 * check mandatory even when an interface mapping is present. */
		char key[32];
		snprintf(key, sizeof(key), "%s_ifname", ifname);
		const char *mapped = nvram_get(key);
		if (mapped && *mapped) {
			if (strlen(mapped) >= sizeof(ifname) || *mapped == '-' || *mapped == '.' ||
			    mapped[strspn(mapped, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")])
				continue;
			strcpy(ifname, mapped);
		}
		if (!wl_ioctl(ifname, WLC_GET_BSSID, &bssid, sizeof(bssid)) &&
		    !memcmp(&bssid, &ap->pap_bssid, sizeof(bssid)))
			break;
	}
	if (sub > 3 || wl_iovar_getbuf(ifname, "bs_data", &flags, sizeof(flags),
	                              bs.bytes, sizeof(bs.bytes)) ||
	    bs.data.structure_version != SCB_BS_DATA_STRUCT_VERSION ||
	    bs.data.structure_count > limit)
		return 0;

	for (i = 0; i < bs.data.structure_count; ++i) {
		iov_bs_data_record_t row;
		union { sta_info_t info; char buf[WLC_IOCTL_MEDLEN]; } sta = {0};
		const uint32 required = WL_STA_ASSOC | WL_STA_AUTHO | WL_STA_MLO_CAP;

		/* The v2 station counters are packed and may be unaligned. */
		memcpy(&row, bs.bytes + offsetof(iov_bs_data_struct_t, structure_record)
		             + i * sizeof(row), sizeof(row));
		if (wl_iovar_getbuf(ifname, "sta_info", &row.station_address,
		                    sizeof(row.station_address), sta.buf, sizeof(sta.buf)) ||
		    sta.info.ver != WL_STA_VER_8 || sta.info.len < offsetof(sta_info_t, eml_cap) ||
		    sta.info.len > sizeof(sta.buf) || (sta.info.flags & required) != required ||
		    memcmp(&sta.info.ea, &row.station_address, sizeof(sta.info.ea)) ||
		    memcmp(&sta.info.peer_mld, peer, sizeof(*peer)))
			continue;
		if (found || sta.info.in < 30 || sta.info.srssi < -75 || sta.info.srssi >= 0 ||
		    !(ap->bandidx == 6 ? CHSPEC_IS6G(sta.info.chanspec) : CHSPEC_IS5G(sta.info.chanspec)))
			return 0;
		found = 1;
		out->sta = row.station_address;
		out->acked = row.station_counters.acked;
		out->retries = row.station_counters.retry;
		out->drops = row.station_counters.retry_drop;
		out->airtime = row.station_counters.airtime;
		out->associated = sta.info.in;
		out->channel = sta.info.chanspec;
		out->rssi = sta.info.srssi;
	}
	return found;
}

/* Require an unambiguous AP <-> node mapping. Unsupported or reordered
 * inventories retain the vendor's policy, including its manual overrides. */
static int bt10_mlo_pair(const sh_mbh_t *bh, unsigned links[2])
{
	const unsigned char zero[6] = {0};
	const sh_mlo_info_t *remote = bh->bsta ? bh->bsta->mlo_info : NULL;
	unsigned i, seen = 0, units = 0;

	if (!remote || bh->link_cnt < 2 || bh->link_cnt > 3 ||
	    remote->mlo_num_links != bh->link_cnt ||
	    !memcmp(remote->self_mld_addr.octet, zero, sizeof(zero)) ||
	    (remote->self_mld_addr.octet[0] & 1))
		return 0;
	for (i = 0; i < bh->link_cnt; ++i) {
		const sh_mlo_link_info_t *ap = &bh->mlo_info->mlo_link_info[i];
		const sh_mlo_link_info_t *re = &remote->mlo_link_info[i];
		unsigned band = ap->bandidx == 6 ? 0 : ap->bandidx == 5 ? 1 : 2;

		if (ap->link_id != i || ap->wlc_unit != band || re->wlc_unit >= MAX_MLO_LINKS ||
		    (seen & (1u << band)) || (units & (1u << re->wlc_unit)) ||
		    !memcmp(ap->pap_bssid.octet, zero, sizeof(zero)) ||
		    memcmp(&ap->pap_bssid, &re->pap_bssid, sizeof(ap->pap_bssid)))
			return 0;
		seen |= 1u << band;
		units |= 1u << re->wlc_unit;
		if (band < 2)
			links[band] = i;
	}
	return (seen & 3) == 3;
}

static int bt10_mlo_cost(const struct bt10_mlo_sample *s, const struct bt10_mlo_sample *prev,
                         const sh_link_stats_t *radio, unsigned *retry)
{
	uint64 acked, lost;

	if (memcmp(&s->sta, &prev->sta, sizeof(s->sta)) || s->channel != prev->channel ||
	    s->associated < prev->associated || s->acked < prev->acked ||
	    s->retries < prev->retries || s->drops < prev->drops || s->airtime <= prev->airtime)
		return -1;
	acked = s->acked - prev->acked;
	lost = (uint64)(s->retries - prev->retries) + (s->drops - prev->drops);
	if (acked < 64)
		return -1;
	*retry = 100 * lost / (acked + lost);
	/* This relative score is not a latency estimate. Do not penalize
	 * traffic from our own BSS as competing airtime. */
	return 100 - radio->txop + radio->obss / 2 + 2 * *retry +
	       (s->rssi < -65 ? -65 - s->rssi : 0);
}

static void bt10_mlo_sample(sh_mbh_t *bh)
{
	struct bt10_mlo_history *h;
	struct bt10_mlo_sample s[2];
	unsigned i, links[2], retry[2], winner, bit;
	int cost[2];

	if (!bt10_tick.mode || bh->ix >= MAP_MAX_AGENT_COUNT)
		return;
	h = &bt10_history[bh->ix];
	h->protect = 0;
	/* With SmartHaul off, observation does not request OEM SCB data. */
	if ((bt10_tick.oem && bh->incomplete) || bh->restore_cap ||
	    !bt10_mlo_pair(bh, links))
		goto invalid;
	for (i = 0; i < 2; ++i) {
		const sh_link_stats_t *st = &bh->link[links[i]].stats;
		if (!(bh->cur_linkset & (1u << links[i])) || !(st->flags & SH_STATS_FLAG_CHANIM) ||
		    st->txop > 100 || st->obss > 100 ||
		    !bt10_mlo_read(&bh->mlo_info->mlo_link_info[links[i]],
		                   &bh->bsta->mlo_info->self_mld_addr, &s[i]))
			goto invalid;
		cost[i] = bt10_mlo_cost(&s[i], &h->last[i], st, &retry[i]);
	}
	memcpy(h->last, s, sizeof(s));
	if (!h->sampled || bt10_tick.now <= h->sampled || bt10_tick.now - h->sampled > 10 ||
	    cost[0] < 0 || cost[1] < 0) {
		h->sampled = bt10_tick.now;
		h->consecutive = 0;
		return;
	}
	h->sampled = bt10_tick.now;
	bt10_tick.valid++;
	winner = cost[0] < cost[1] ? 0 : 1;
	bit = 1u << links[winner];
	if (cost[winner] + 15 > cost[1-winner] || retry[winner] > 10 ||
	    (bt10_tick.now < h->hold_until && bit != h->held)) {
		h->consecutive = 0;
		return;
	}
	if (h->candidate != bit) {
		h->candidate = bit;
		h->consecutive = 0;
	}
	if (h->consecutive < 3)
		++h->consecutive;
	if (h->consecutive == 3) {
		h->protect = bit;
		bt10_tick.ready++;
	}
	return;

invalid:
	h->sampled = h->consecutive = 0;
}

static int bt10_mlo_defer(const sh_mbh_t *bh)
{
	struct bt10_mlo_history *h;
	if (bt10_tick.mode != 2 || !bt10_tick.oem || bh->ix >= MAP_MAX_AGENT_COUNT ||
	    g_algo.info.type != 2 || g_algo.info.anchor_band || nvram_get_int("sh_algo_disable_band"))
		return 0;
	h = &bt10_history[bh->ix];
	if (!(h->protect & bh->cur_linkset) || (h->protect & bh->can_linkset))
		return 0;
	if (h->held != h->protect) {
		h->held = h->protect;
		h->hold_until = bt10_tick.now + 30;
	}
	bt10_tick.assisted++;
	return 1;
}

#endif
