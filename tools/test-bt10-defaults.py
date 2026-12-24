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
    'reboot_schedule_enable': '1',
    'reboot_schedule_type': '0',
    'reboot_schedule': '11111110500',
    'fw_enable_x': '1',
    'fw_dos_x': '1',
    'fw_log_x': 'both',
    'misc_ping_x': '1',
    'fw_wl_enable_x': '1',
    'bt10_sqm': '0',
    'bt10_sqm_up': '0',
    'bt10_sqm_down': '0',
    'bt10_mlo_latency': '0',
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
    # BT10 uses wl0 for 6 GHz, wl1 for 5 GHz and wl2 for 2.4 GHz.
    'wl0_nband': '4',
    'wl0_bw': '0',
    'wl0_bw_320': '1',
    'wl0_chanspec': '6g37/320-1',
    'wl0_dtim': '3',
    'wl0_frameburst': 'off',
    'wl0_wme_apsd': 'off',
    'wl0_mbo_enable': '1',
    'psc6g': '1',
    'wl1_nband': '1',
    'wl1_bw': '0',
    'wl1_bw_160': '1',
    'wl1_chanspec': '48/160',
    'wl1_dtim': '3',
    'wl1_frameburst': 'off',
    'wl1_wme_apsd': 'off',
    'wl1_mbo_enable': '1',
    'wl2_nband': '2',
    'wl2_bw': '1',
    'wl2_chanspec': '11',
    'wl2_dtim': '3',
    'wl2_frameburst': 'off',
    'wl2_wme_apsd': 'off',
    'wl2_bcn': '200',
    # The Professional page submits both values for each of these controls.
    'wl2_plcphdr': '0',
    'wl2_rateset': 'ofdm',
    'wl2_ofdma': '3',
    'wl2_mumimo': '1',
}


def factory_rows(elf):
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
    entry = struct.Struct('<II12s')
    for _, kind, _, _, start, size, link, _, _, step in sections:
        if kind != 11:  # SHT_DYNSYM
            continue
        strings = sections[link][4]
        for pos in range(start, start + size, step):
            name, address, length = struct.unpack_from('<III', elf, pos)
            if not elf.startswith(b'router_defaults\0', strings + name):
                continue
            begin = offset(address, length)
            result = []
            for key, value, metadata in entry.iter_unpack(elf[begin:begin + length]):
                if not key:
                    return result
                result.append((string(key), string(value) if value else None, metadata))
            raise ValueError('unterminated router_defaults')
    raise ValueError('router_defaults symbol missing')


def check_r34(rows, previous):
    # Preserve duplicate names, order and the per-setting access/type fields.
    additions = {'bt10_sqm', 'bt10_sqm_up', 'bt10_sqm_down', 'bt10_mlo_latency'}
    if len(previous) != 1591 or any(row[0] in additions for row in previous):
        raise ValueError('expected the R34 factory profile')
    retained = [row for row in rows if row[0] not in additions]
    if len(retained) != len(previous):
        raise ValueError(f'expected {len(previous)} original rows, got {len(retained)}')
    for i, (old, new) in enumerate(zip(previous, retained)):
        if old != new:
            raise ValueError(f'R34 row {i} ({old[0]}) changed name, order, value or metadata')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lib', type=Path, required=True, help='path to the built libshared.so')
    parser.add_argument('--r34', type=Path, help='also compare all settings with an extracted R34 libshared.so')
    args = parser.parse_args()
    try:
        rows = factory_rows(args.lib.read_bytes())
        actual = {}
        for key, value, _ in rows:
            if key in EXPECTED:
                if key in actual:
                    raise ValueError(f'duplicate router_defaults key {key}')
                actual[key] = value
        if args.r34:
            check_r34(rows, factory_rows(args.r34.read_bytes()))
    except (OSError, ValueError, IndexError, struct.error) as error:
        parser.error(f'{args.lib}: {error}')
    failed = [key for key, value in EXPECTED.items() if actual.get(key) != value]
    if failed:
        for key in failed:
            print(f'{key}: expected {EXPECTED[key]!r}, got {actual.get(key)!r}', file=sys.stderr)
        print(f'FAIL: {len(failed)}/{len(EXPECTED)} BT10 factory defaults differ', file=sys.stderr)
        return 1
    if args.r34:
        print('PASS: all 1591 R34 settings retained, including order and metadata')
    print(f'PASS: {len(EXPECTED)} BT10 factory defaults in {args.lib}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
