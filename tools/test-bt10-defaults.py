#!/usr/bin/env python3
"""Check the BT10 factory profile in a built ARM libshared.so, without loading it."""
import argparse
from pathlib import Path
import struct
import sys


EXPECTED = {
    'nat_redirect_enable': '0',
    'btn_ez_mode': '1',
    'btn_ez_radiotoggle': '0',
    'wps_enable': '1',
    'wps_enable_x': '1',
    'reboot_schedule_enable': '0',
    'reboot_schedule_type': '0',
    'reboot_schedule': '10000000300',
    'fw_enable_x': '1',
    'fw_dos_x': '1',
    'fw_log_x': 'both',
    'console_loglevel': '5',
    'misc_ping_x': '1',
    'fw_wl_enable_x': '1',
    'qos_enable': '1',
    'qos_type': '1',
    'TM_EULA': '0',
    'dhcp_static_x': '1',
    'sr_enable_x': '1',
    'ipv6_service': 'ipv6pt',
    'wan_upnp_enable': '1',
    'dns_probe': '1',
    'dns_probe_host': 'dns.msftncsi.com',
    'dns_probe_timeout': '1',
    'wandog_enable': '1',
    'wandog_target': '8.8.8.8',
    'wandog_interval': '3',
    'wandog_maxfail': '2',
    'fw_pt_pptp': '1',
    'fw_pt_l2tp': '1',
    'fw_pt_ipsec': '1',
    'fw_pt_rtsp': '1',
    'fw_pt_h323': '1',
    'fw_pt_sip': '1',
    'fw_pt_pppoerelay': '1',
    'vts_ftpport': '2021',
    'smart_haul_enable': '0',
    'smarthaul_enable': '1',
    'bt10_bh_qos': '1',
    'acs_version': '2',
    'bt10_radio_rev': '1',
    'wl0_acs_chan_dwell_time': '300',
    'wl0_acs_chan_flop_period': '900',
    'wl0_acs_ci_scan_timer': '20',
    'wl0_acs_cs_scan_timer': '0',
    'wl0_acs_ci_scan_timeout': '0',
    'wl0_acs_ignore_txfail': '1',
    'wl0_acs_ignore_txfail_on_far_sta': '1',
    'wl0_acs_bgdfs_enab': '0',
    'wl0_acs_bgdfs_ahead': '0',
    'wl0_acs_boot_only': '1',
    'wl1_acs_chan_dwell_time': '300',
    'wl1_acs_chan_flop_period': '900',
    'wl1_acs_ci_scan_timer': '20',
    'wl1_acs_cs_scan_timer': '0',
    'wl1_acs_ci_scan_timeout': '0',
    'wl1_acs_ignore_txfail': '1',
    'wl1_acs_ignore_txfail_on_far_sta': '1',
    'wl1_acs_bgdfs_enab': '0',
    'wl1_acs_bgdfs_ahead': '0',
    'wl1_acs_boot_only': '1',
    'wl2_acs_cs_scan_timer': '0',
    'wl2_acs_ci_scan_timeout': '0',
    'wl2_acs_ignore_txfail': '1',
    'wl2_acs_bgdfs_enab': '0',
    'wl2_acs_bgdfs_ahead': '0',
    'wl2_acs_boot_only': '1',
    'wl_txbf': '1',
    'wl_ofdma': '0',
    'wl_mumimo': '0',
    'wl_qosmapie': '3007+0,7;8,15;255,255;16,31;32,39;255,255;40,47;48,63',

    # BT10 uses wl0 for 6 GHz, wl1 for 5 GHz and wl2 for 2.4 GHz.
    'wl0_nband': '4',
    'wl0_bw': '0',
    'wl0_bw_320': '1',
    'wl0_chanspec': '0',
    'wl0_dtim': '1',
    'wl0_frameburst': 'off',
    'wl0_wme_apsd': 'on',
    'wl0_mbo_enable': '1',
    'psc6g': '1',
    'wl1_nband': '1',
    'wl1_bw': '0',
    'wl1_bw_160': '1',
    'wl1_chanspec': '0',
    'wl1_dtim': '1',
    'wl1_frameburst': 'off',
    'wl1_wme_apsd': 'on',
    'wl1_mbo_enable': '1',
    'wl2_nband': '2',
    'wl2_bw': '1',
    'wl2_chanspec': '11',
    'wl2_dtim': '1',
    'wl2_frameburst': 'off',
    'wl2_wme_apsd': 'off',
    'wl2_bcn': '100',
    # The Professional page submits both values for each of these controls.
    'wl2_plcphdr': '0',
    'wl2_rateset': 'ofdm',
    'wl2_ofdma': '0',
    'wl2_mumimo': '0',
}


def factory_defaults(elf):
    """Read router_defaults via .dynsym, including from a stripped firmware build."""
    if elf[:6] != b'\x7fELF\x01\x01' or struct.unpack_from('<HH', elf, 16) != (3, 40):
        raise ValueError('expected an ELF32 little-endian ARM shared library')
    shoff, = struct.unpack_from('<I', elf, 32)
    stride, count = struct.unpack_from('<HH', elf, 46)
    sections = [struct.unpack_from('<10I', elf, shoff + i * stride) for i in range(count)]

    def offset(address, length=1):
        # Map virtual addresses into allocated, file-backed sections.
        for _, kind, flags, base, start, size, *_ in sections:
            if flags & 2 and kind != 8 and base <= address <= base + size - length:
                return start + address - base
        raise ValueError(f'unmapped ELF address {address:#x}')

    def string(address):
        start = offset(address)
        return elf[start:elf.index(b'\0', start)].decode('latin1')

    # ARM REL stores the unrelocated string addresses in the first two
    # fields of each 20-byte struct nvram_tuple.
    entry = struct.Struct('<II12x')
    for _, kind, _, _, start, size, link, _, _, step in sections:
        if kind != 11:  # SHT_DYNSYM
            continue
        strings = sections[link][4]
        for pos in range(start, start + size, step):
            name, address, length = struct.unpack_from('<III', elf, pos)
            if not elf.startswith(b'router_defaults\0', strings + name):
                continue
            begin = offset(address, length)
            result = {}
            for key, value in entry.iter_unpack(elf[begin:begin + length]):
                if not key:
                    return result
                key = string(key)
                if key in EXPECTED:
                    if key in result:
                        raise ValueError(f'duplicate router_defaults key {key}')
                    result[key] = string(value)
            raise ValueError('unterminated router_defaults')
    raise ValueError('router_defaults symbol missing')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lib', type=Path, required=True, help='path to the built libshared.so')
    args = parser.parse_args()
    try:
        actual = factory_defaults(args.lib.read_bytes())
    except (OSError, ValueError, IndexError, struct.error) as error:
        parser.error(f'{args.lib}: {error}')
    failed = [key for key, value in EXPECTED.items() if actual.get(key) != value]
    if failed:
        for key in failed:
            print(f'{key}: expected {EXPECTED[key]!r}, got {actual.get(key)!r}', file=sys.stderr)
        print(f'FAIL: {len(failed)}/{len(EXPECTED)} BT10 factory defaults differ', file=sys.stderr)
        return 1
    print(f'PASS: {len(EXPECTED)} BT10 factory defaults in {args.lib}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
