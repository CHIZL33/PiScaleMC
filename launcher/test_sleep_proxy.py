#!/usr/bin/env python3
"""Unit tests for PiScaleMC Sleep-on-Empty Auto-Hibernate Proxy."""

from __future__ import annotations

import json
import socket
import struct
import sys
import threading
import unittest
from pathlib import Path
from typing import Any, Dict, List

LAUNCHER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(LAUNCHER_DIR))

import sleep_proxy as sp  # noqa: E402


def _build_handshake_packet(
    protocol_version: int,
    server_address: str,
    server_port: int,
    next_state: int,
) -> bytes:
    payload = (
        sp.encode_varint(protocol_version)
        + sp.encode_mc_string(server_address)
        + struct.pack(">H", server_port)
        + sp.encode_varint(next_state)
    )
    return sp.encode_packet(0x00, payload)


class TestSleepProxy(unittest.TestCase):
    def test_varint_roundtrip(self) -> None:
        samples = [0, 1, 2, 127, 128, 255, 767, 25565, 2097151, 2147483647, -1, -2147483648]
        for val in samples:
            encoded = sp.encode_varint(val)
            self.assertGreaterEqual(len(encoded), 1)
            self.assertLessEqual(len(encoded), 5)
            decoded, next_offset = sp.decode_varint(encoded, 0)
            self.assertEqual(decoded, val)
            self.assertEqual(next_offset, len(encoded))

    def test_varint_bounds_and_overflow(self) -> None:
        with self.assertRaises(ValueError):
            sp.encode_varint(2147483648)
        with self.assertRaises(ValueError):
            sp.encode_varint(-2147483649)
        with self.assertRaises(sp.ProtocolError):
            sp.decode_varint(b"\x80\x80\x80\x80\x80\x01", 0)

    def test_status_ping_pong_over_loopback(self) -> None:
        wake_events: List[Dict[str, Any]] = []
        proxy = sp.SleepProxy(
            host="127.0.0.1",
            port=0,
            motd="§ePiScaleMC Sleeping — Join to Wake Up!",
            max_players=32,
            on_wake=wake_events.append,
        )
        t = threading.Thread(target=proxy.serve_until_wake, daemon=True)
        t.start()
        try:
            self.assertTrue(proxy.wait_until_ready(timeout=3.0))
            self.assertIsNotNone(proxy.bound_port)
            port = proxy.bound_port
            assert port is not None

            with socket.create_connection(("127.0.0.1", port), timeout=3.0) as client:
                # 1. Handshake (protocol 767 = MC 1.21, next_state = 1 Status)
                client.sendall(_build_handshake_packet(767, "127.0.0.1", port, 1))
                # 2. Status Request (0x00, empty payload)
                client.sendall(sp.encode_packet(0x00, b""))

                # 3. Read Status Response (0x00)
                pkt_id, payload = sp.read_packet(client)
                self.assertEqual(pkt_id, 0x00)
                status_str, _ = sp.decode_mc_string(payload, 0)
                status = json.loads(status_str)
                self.assertEqual(status["version"]["protocol"], 767)
                self.assertEqual(status["players"]["online"], 0)
                self.assertEqual(status["players"]["max"], 32)
                self.assertEqual(status["description"]["text"], "§ePiScaleMC Sleeping — Join to Wake Up!")

                # 4. Ping Request (0x01) -> Pong Response (0x01)
                ping_token = struct.pack(">q", 123456789012345)
                client.sendall(sp.encode_packet(0x01, ping_token))
                pong_id, pong_payload = sp.read_packet(client)
                self.assertEqual(pong_id, 0x01)
                self.assertEqual(pong_payload, ping_token)

            # Status ping must NOT trigger wake
            self.assertEqual(wake_events, [])
        finally:
            proxy.stop()
            t.join(timeout=3.0)

    def test_login_disconnect_and_wake_trigger(self) -> None:
        wake_events: List[Dict[str, Any]] = []
        proxy = sp.SleepProxy(
            host="127.0.0.1",
            port=0,
            disconnect_message="§aWaking up PiScaleMC... Reconnect in 20 seconds!",
            on_wake=wake_events.append,
        )
        result_holder: Dict[str, Any] = {}

        def _runner() -> None:
            result_holder["result"] = proxy.serve_until_wake()

        t = threading.Thread(target=_runner, daemon=True)
        t.start()
        try:
            self.assertTrue(proxy.wait_until_ready(timeout=3.0))
            port = proxy.bound_port
            assert port is not None

            with socket.create_connection(("127.0.0.1", port), timeout=3.0) as client:
                # 1. Handshake (protocol 769 = MC 1.21.4, next_state = 2 Login)
                client.sendall(_build_handshake_packet(769, "127.0.0.1", port, 2))
                # 2. Login Start (0x00, username + 16-byte dummy UUID)
                login_payload = sp.encode_mc_string("Steve_123") + (b"\x00" * 16)
                client.sendall(sp.encode_packet(0x00, login_payload))

                # 3. Read Login Disconnect (0x00)
                pkt_id, payload = sp.read_packet(client)
                self.assertEqual(pkt_id, 0x00)
                reason_str, _ = sp.decode_mc_string(payload, 0)
                reason = json.loads(reason_str)
                self.assertEqual(reason["text"], "§aWaking up PiScaleMC... Reconnect in 20 seconds!")

            # Proxy should exit cleanly on its own and invoke on_wake
            t.join(timeout=3.0)
            self.assertFalse(t.is_alive())
            self.assertEqual(len(wake_events), 1)
            self.assertTrue(wake_events[0]["woken"])
            self.assertEqual(wake_events[0]["player"], "Steve_123")
            self.assertEqual(wake_events[0]["protocol_version"], 769)
            self.assertEqual(result_holder["result"], wake_events[0])

            # Listener socket must already be closed so the port can be re-bound immediately
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check_sock:
                check_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                check_sock.bind(("127.0.0.1", port))
        finally:
            proxy.stop()
            t.join(timeout=3.0)

    def test_wake_allowlist_blocks_unlisted_and_allows_listed(self) -> None:
        wake_events: List[Dict[str, Any]] = []
        proxy = sp.SleepProxy(
            host="127.0.0.1",
            port=0,
            wake_allowlist=["Steve_123", "Alex"],
            on_wake=wake_events.append,
        )
        t = threading.Thread(target=proxy.serve_until_wake, daemon=True)
        t.start()
        try:
            self.assertTrue(proxy.wait_until_ready(timeout=3.0))
            port = proxy.bound_port
            assert port is not None

            # 1. Unlisted scanner/player gets polite disconnect and does NOT wake
            with socket.create_connection(("127.0.0.1", port), timeout=3.0) as client:
                client.sendall(_build_handshake_packet(769, "127.0.0.1", port, 2))
                client.sendall(sp.encode_packet(0x00, sp.encode_mc_string("MasscanBot") + (b"\x00" * 16)))
                pkt_id, payload = sp.read_packet(client)
                self.assertEqual(pkt_id, 0x00)
                reason_str, _ = sp.decode_mc_string(payload, 0)
                reason = json.loads(reason_str)
                self.assertIn("allowlist", reason["text"].lower())

            self.assertEqual(wake_events, [])
            self.assertTrue(t.is_alive())

            # 2. Listed player (case-insensitive) wakes the server cleanly
            with socket.create_connection(("127.0.0.1", port), timeout=3.0) as client:
                client.sendall(_build_handshake_packet(769, "127.0.0.1", port, 2))
                client.sendall(sp.encode_packet(0x00, sp.encode_mc_string("alex") + (b"\x00" * 16)))
                pkt_id, payload = sp.read_packet(client)
                self.assertEqual(pkt_id, 0x00)
                reason_str, _ = sp.decode_mc_string(payload, 0)
                reason = json.loads(reason_str)
                self.assertIn("Waking up", reason["text"])

            t.join(timeout=3.0)
            self.assertFalse(t.is_alive())
            self.assertEqual(len(wake_events), 1)
            self.assertEqual(wake_events[0]["player"], "alex")
            self.assertEqual(len(proxy._workers), 0)
        finally:
            proxy.stop()
            t.join(timeout=3.0)

    def test_bedrock_udp_raknet_ping_pong_and_junk_ignored(self) -> None:
        wake_events: List[Dict[str, Any]] = []
        proxy = sp.SleepProxy(
            host="127.0.0.1",
            port=0,
            bedrock_port=0,
            motd="§ePiScaleMC;Sleep\nNow!",
            max_players=24,
            server_guid=0x0123456789ABCDEF,
            on_wake=wake_events.append,
        )
        t = threading.Thread(target=proxy.serve_until_wake, daemon=True)
        t.start()
        try:
            self.assertTrue(proxy.wait_until_ready(timeout=3.0))
            udp_port = proxy.bound_bedrock_port
            assert udp_port is not None

            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                client.settimeout(0.35)
                # 1. Junk packet -> must be ignored (no reply, no wake)
                client.sendto(b"\x01not-a-valid-raknet-packet", ("127.0.0.1", udp_port))
                with self.assertRaises(socket.timeout):
                    client.recvfrom(2048)

                # 2. Bad-magic 0x05 -> must be ignored (no wake)
                client.sendto(b"\x05" + (b"\xAA" * 16) + b"\x0b" + (b"\x00" * 32), ("127.0.0.1", udp_port))
                with self.assertRaises(socket.timeout):
                    client.recvfrom(2048)

                # 3. Valid Unconnected Ping (0x01) -> Unconnected Pong (0x1C)
                ping_time = struct.pack(">Q", 987654321)
                client_guid = struct.pack(">Q", 11223344)
                ping_pkt = bytes([sp.RAKNET_ID_UNCONNECTED_PING]) + ping_time + sp.RAKNET_MAGIC + client_guid
                client.settimeout(3.0)
                client.sendto(ping_pkt, ("127.0.0.1", udp_port))
                pong, _ = client.recvfrom(2048)
                self.assertEqual(pong[0], sp.RAKNET_ID_UNCONNECTED_PONG)
                self.assertEqual(pong[1:9], ping_time)
                self.assertEqual(struct.unpack(">Q", pong[9:17])[0], 0x0123456789ABCDEF)
                self.assertEqual(pong[17:33], sp.RAKNET_MAGIC)
                str_len = struct.unpack(">H", pong[33:35])[0]
                status = pong[35:35 + str_len].decode("utf-8")
                expected_prefix = (
                    f"MCPE;§ePiScaleMC Sleep Now!;766;1.21.4;0;24;"
                    f"{0x0123456789ABCDEF};PiScaleMC;Survival;1;{udp_port};{udp_port};"
                )
                self.assertEqual(status, expected_prefix)

            # Ping & junk must NOT trigger wake
            self.assertEqual(wake_events, [])
        finally:
            proxy.stop()
            t.join(timeout=3.0)

    def test_bedrock_udp_open_connection_1_wakes_and_closes_both_sockets(self) -> None:
        wake_events: List[Dict[str, Any]] = []
        proxy = sp.SleepProxy(
            host="127.0.0.1",
            port=0,
            bedrock_port=0,
            bedrock_cooldown=5.0,
            on_wake=wake_events.append,
        )
        t = threading.Thread(target=proxy.serve_until_wake, daemon=True)
        t.start()
        try:
            self.assertTrue(proxy.wait_until_ready(timeout=3.0))
            tcp_port = proxy.bound_port
            udp_port = proxy.bound_bedrock_port
            assert tcp_port is not None and udp_port is not None

            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                # Open Connection Request 1 (0x05) + RakNet magic + protocol 11 + padding
                req1 = bytes([sp.RAKNET_ID_OPEN_CONNECTION_REQUEST_1]) + sp.RAKNET_MAGIC + bytes([11]) + (b"\x00" * 16)
                client.sendto(req1, ("127.0.0.1", udp_port))

            t.join(timeout=3.0)
            self.assertFalse(t.is_alive())
            self.assertEqual(len(wake_events), 1)
            self.assertTrue(wake_events[0]["woken"])
            self.assertEqual(wake_events[0]["source"], "bedrock")
            self.assertEqual(wake_events[0]["protocol_version"], 11)

            # Both TCP and UDP ports must be cleanly closed and re-bindable immediately
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check_tcp:
                check_tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                check_tcp.bind(("127.0.0.1", tcp_port))
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as check_udp:
                check_udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                check_udp.bind(("127.0.0.1", udp_port))
        finally:
            proxy.stop()
            t.join(timeout=3.0)

    def test_bounded_cooldown_map(self) -> None:
        cmap = sp._BoundedCooldownMap(cooldown_seconds=10.0, max_entries=5)
        self.assertTrue(cmap.allow("10.0.0.1", now=0.0))
        self.assertFalse(cmap.allow("10.0.0.1", now=5.0))
        self.assertTrue(cmap.allow("10.0.0.1", now=10.1))
        for i in range(25):
            cmap.allow(f"192.0.2.{i}", now=float(i))
        self.assertLessEqual(len(cmap), 5)

    def test_global_udp_pong_token_bucket(self) -> None:
        bucket = sp._GlobalTokenBucket(rate_per_sec=2.0, capacity=2.0)
        self.assertTrue(bucket.allow(now=0.0))
        self.assertTrue(bucket.allow(now=0.0))
        self.assertFalse(bucket.allow(now=0.0))
        self.assertTrue(bucket.allow(now=0.5))

    def test_cli_parser_defaults(self) -> None:
        args = sp.build_parser().parse_args([
            "--port", "25570",
            "--bedrock-port", "19132",
            "--max-players", "15",
            "--dry-run",
            "--wake-cmd", "echo hi",
            "--wake-allowlist", "Alice, Bob",
        ])
        self.assertEqual(args.host, "0.0.0.0")
        self.assertEqual(args.port, 25570)
        self.assertEqual(args.bedrock_port, 19132)
        self.assertEqual(args.max_players, 15)
        self.assertTrue(args.dry_run)
        self.assertEqual(args.wake_cmd, "echo hi")
        self.assertEqual(sp.parse_allowlist(args.wake_allowlist), ["Alice", "Bob"])
        self.assertIsNone(sp.parse_allowlist(None))


if __name__ == "__main__":
    unittest.main()
