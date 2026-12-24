/* Copyright (C) 2015-2020 Jason A. Donenfeld <Jason@zx2c4.com>. All Rights Reserved. */

use base64::{engine::general_purpose::STANDARD, Engine};
use blake2::{
    digest::{consts::U16, KeyInit, Mac},
    Blake2s256, Blake2sMac, Digest,
};
use byteorder::{BigEndian, ByteOrder, LittleEndian};
use pnet_packet::icmp::{self, echo_reply, echo_request, IcmpTypes, MutableIcmpPacket};
use pnet_packet::ip::IpNextHeaderProtocols;
use pnet_packet::ipv4::{self, MutableIpv4Packet};
use pnet_packet::Packet;
use snow::{Builder, HandshakeState};
use std::net::{Ipv4Addr, UdpSocket};
use std::str::FromStr;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const TEST_SERVER: &str = "demo.wireguard.com:12913";
const PROTOCOL: &str = "Noise_IKpsk2_25519_ChaChaPoly_BLAKE2s";
const PROLOGUE: &[u8] = b"WireGuard v1 zx2c4 Jason@zx2c4.com";

fn decode_key(encoded: &str) -> [u8; 32] {
    STANDARD.decode(encoded).unwrap().try_into().unwrap()
}

fn initiator(private: &[u8; 32], peer: &[u8; 32], psk: &[u8; 32]) -> HandshakeState {
    Builder::new(PROTOCOL.parse().unwrap())
        .local_private_key(private)
        .unwrap()
        .remote_public_key(peer)
        .unwrap()
        .prologue(PROLOGUE)
        .unwrap()
        .psk(2, psk)
        .unwrap()
        .build_initiator()
        .unwrap()
}

fn tai64n(now: Duration) -> [u8; 12] {
    let mut stamp = [0; 12];
    BigEndian::write_u64(&mut stamp, 0x4000_0000_0000_000a + now.as_secs());
    BigEndian::write_u32(&mut stamp[8..], now.subsec_nanos());
    stamp
}

fn mac1(peer: &[u8; 32], data: &[u8]) -> [u8; 16] {
    let key = Blake2s256::new()
        .chain_update(b"mac1----")
        .chain_update(peer)
        .finalize();
    // WireGuard uses keyed BLAKE2s with a 16-byte output, not a truncated 32-byte hash.
    let mut mac = Blake2sMac::<U16>::new(&key);
    mac.update(data);
    mac.finalize().into_bytes().into()
}

fn initiation(noise: &mut HandshakeState, peer: &[u8; 32], now: Duration) -> [u8; 148] {
    let mut packet = [0; 148];
    packet[0] = 1;
    LittleEndian::write_u32(&mut packet[4..], 28);
    let len = noise
        .write_message(&tai64n(now), &mut packet[8..116])
        .unwrap();
    assert_eq!(len, 108);
    let tag = mac1(peer, &packet[..116]);
    packet[116..132].copy_from_slice(&tag);
    packet
}

fn echo_packet() -> [u8; 48] {
    let mut icmp_packet = [0; 48];
    {
        let mut ipv4 = MutableIpv4Packet::new(&mut icmp_packet).unwrap();
        ipv4.set_version(4);
        ipv4.set_header_length(5);
        ipv4.set_total_length(37);
        ipv4.set_ttl(20);
        ipv4.set_next_level_protocol(IpNextHeaderProtocols::Icmp);
        ipv4.set_source(Ipv4Addr::from_str("10.189.129.2").unwrap());
        ipv4.set_destination(Ipv4Addr::from_str("10.189.129.1").unwrap());
        let checksum = ipv4::checksum(&ipv4.to_immutable());
        ipv4.set_checksum(checksum);
    }
    {
        let mut icmp = echo_request::MutableEchoRequestPacket::new(&mut icmp_packet[20..]).unwrap();
        icmp.set_icmp_type(IcmpTypes::EchoRequest);
        icmp.set_icmp_code(echo_request::IcmpCodes::NoCode);
        icmp.set_identifier(921);
        icmp.set_sequence_number(438);
        icmp.set_payload(b"WireGuard");
    }
    {
        let mut icmp = MutableIcmpPacket::new(&mut icmp_packet[20..]).unwrap();
        let checksum = icmp::checksum(&icmp.to_immutable());
        icmp.set_checksum(checksum);
    }

    icmp_packet
}

fn main() {
    let socket = UdpSocket::bind("0.0.0.0:0").unwrap();

    let their_public = decode_key("qRCwZSKInrMAq5sepfCdaCsRJaoLe5jhtzfiw7CjbwM=");
    let my_private = decode_key("WAmgVYXkbT2bCtdcDwolI88/iVi/aV3/PHcUBTQSYmo=");
    let my_preshared = decode_key("FpCyhws9cxwWoV4xELtfJvjJN+zQVRPISllRWgeopVE=");

    let mut noise = initiator(&my_private, &their_public, &my_preshared);
    let now = SystemTime::now().duration_since(UNIX_EPOCH).unwrap();
    let initiation_packet = initiation(&mut noise, &their_public, now);
    socket.send_to(&initiation_packet, TEST_SERVER).unwrap();

    let mut response_packet = [0; 92];
    let (size, _) = socket.recv_from(&mut response_packet).unwrap();
    assert_eq!(size, response_packet.len());
    assert!(response_packet[0] == 2 /* Type: Response */);
    assert!(response_packet[1] == 0 /* Reserved */);
    assert!(response_packet[2] == 0 /* Reserved */);
    assert!(response_packet[3] == 0 /* Reserved */);
    let their_index = LittleEndian::read_u32(&response_packet[4..]);
    let our_index = LittleEndian::read_u32(&response_packet[8..]);
    assert!(our_index == 28);
    let payload_len = noise
        .read_message(&response_packet[12..60], &mut [])
        .unwrap();
    assert!(payload_len == 0);
    let mut noise = noise.into_transport_mode().unwrap();

    let mut icmp_packet = echo_packet();
    let mut ping_packet = [0; 80];
    ping_packet[0] = 4; /* Type: Data */
    ping_packet[1] = 0; /* Reserved */
    ping_packet[2] = 0; /* Reserved */
    ping_packet[3] = 0; /* Reserved */
    LittleEndian::write_u32(&mut ping_packet[4..], their_index);
    LittleEndian::write_u64(&mut ping_packet[8..], 0);
    noise
        .write_message(&icmp_packet, &mut ping_packet[16..])
        .unwrap();
    socket.send_to(&ping_packet, TEST_SERVER).unwrap();

    let (size, _) = socket.recv_from(&mut ping_packet).unwrap();
    assert_eq!(size, ping_packet.len());
    assert!(ping_packet[0] == 4 /* Type: Data */);
    assert!(ping_packet[1] == 0 /* Reserved */);
    assert!(ping_packet[2] == 0 /* Reserved */);
    assert!(ping_packet[3] == 0 /* Reserved */);
    let our_index_received = LittleEndian::read_u32(&ping_packet[4..]);
    assert!(our_index_received == 28);
    let nonce = LittleEndian::read_u64(&ping_packet[8..]);
    assert!(nonce == 0);
    let payload_len = noise
        .read_message(&ping_packet[16..], &mut icmp_packet)
        .unwrap();
    assert!(payload_len == 48);
    let icmp_reply = echo_reply::EchoReplyPacket::new(&icmp_packet[20..37]).unwrap();
    assert!(
        icmp_reply.get_icmp_type() == IcmpTypes::EchoReply
            && icmp_reply.get_icmp_code() == echo_reply::IcmpCodes::NoCode
    );
    assert!(icmp_reply.get_identifier() == 921 && icmp_reply.get_sequence_number() == 438);
    assert!(icmp_reply.payload() == b"WireGuard");

    let mut keepalive_packet = [0; 32];
    keepalive_packet[0] = 4; /* Type: Data */
    keepalive_packet[1] = 0; /* Reserved */
    keepalive_packet[2] = 0; /* Reserved */
    keepalive_packet[3] = 0; /* Reserved */
    LittleEndian::write_u32(&mut keepalive_packet[4..], their_index);
    LittleEndian::write_u64(&mut keepalive_packet[8..], 1);
    let empty_payload = [0; 0]; /* Empty payload means keepalive */
    noise
        .write_message(&empty_payload, &mut keepalive_packet[16..])
        .unwrap();
    socket.send_to(&keepalive_packet, TEST_SERVER).unwrap();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn timestamp_and_mac_match_wire_format() {
        assert_eq!(
            tai64n(Duration::new(1, 0x01020304)),
            [0x40, 0, 0, 0, 0, 0, 0, 11, 1, 2, 3, 4]
        );
        // Reference from Python hashlib.blake2s for the two ascending byte sequences.
        let peer = std::array::from_fn(|i| i as u8);
        let message: [u8; 116] = std::array::from_fn(|i| i as u8);
        assert_eq!(
            mac1(&peer, &message),
            [58, 125, 27, 134, 95, 6, 47, 74, 244, 103, 127, 29, 136, 215, 234, 116]
        );
    }

    #[test]
    fn local_handshake_ping_and_keepalive() {
        let builder = Builder::new(PROTOCOL.parse().unwrap());
        let server = builder.generate_keypair().unwrap();
        let client = builder.generate_keypair().unwrap();
        let public: [u8; 32] = server.public.try_into().unwrap();
        let psk = [42; 32];
        let mut rx = builder
            .local_private_key(&server.private)
            .unwrap()
            .prologue(PROLOGUE)
            .unwrap()
            .psk(2, &psk)
            .unwrap()
            .build_responder()
            .unwrap();
        let mut tx = initiator(&client.private.try_into().unwrap(), &public, &psk);
        let now = Duration::new(1, 2);
        let packet = initiation(&mut tx, &public, now);
        assert_eq!(&packet[..8], &[1, 0, 0, 0, 28, 0, 0, 0]);
        assert_eq!(&packet[116..132], &mac1(&public, &packet[..116]));
        assert_eq!(&packet[132..], &[0; 16]);
        let mut stamp = [0; 12];
        assert_eq!(rx.read_message(&packet[8..116], &mut stamp).unwrap(), 12);
        assert_eq!(stamp, tai64n(now));
        let mut reply = [0; 48];
        assert_eq!(rx.write_message(&[], &mut reply).unwrap(), 48);
        assert_eq!(tx.read_message(&reply, &mut []).unwrap(), 0);

        let mut tx = tx.into_transport_mode().unwrap();
        let mut rx = rx.into_transport_mode().unwrap();
        let mut encrypted = [0; 64];
        let mut plain = [0; 48];
        let echo = echo_packet();
        assert_eq!(tx.write_message(&echo, &mut encrypted).unwrap(), 64);
        assert_eq!(rx.read_message(&encrypted, &mut plain).unwrap(), 48);
        assert_eq!(plain, echo);
        assert_eq!(&plain[28..37], b"WireGuard");
        assert_eq!(tx.write_message(&[], &mut encrypted).unwrap(), 16);
        assert_eq!(rx.read_message(&encrypted[..16], &mut []).unwrap(), 0);
    }
}
