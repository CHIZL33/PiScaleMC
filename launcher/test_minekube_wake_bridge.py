#!/usr/bin/env python3
"""Unit tests for launcher/minekube_wake_bridge.py."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

LAUNCHER_DIR = Path(__file__).resolve().parent
if str(LAUNCHER_DIR) not in sys.path:
    sys.path.insert(0, str(LAUNCHER_DIR))

import minekube_wake_bridge as wb  # noqa: E402


class _FakeSocket:
    def __init__(self, data: bytes):
        self._buf = io.BytesIO(data)

    def recv(self, n: int) -> bytes:
        return self._buf.read(n)


class TestProtobufCodec(unittest.TestCase):
    def test_varint_roundtrip(self) -> None:
        for val in (0, 1, 14, 127, 128, 300, 16384, 2**32 + 7):
            enc = wb.encode_varint(val)
            dec, pos = wb.decode_varint(enc)
            self.assertEqual(dec, val)
            self.assertEqual(pos, len(enc))

    def test_varint_rejects_negative_and_truncated(self) -> None:
        with self.assertRaises(ValueError):
            wb.encode_varint(-1)
        with self.assertRaises(ValueError):
            wb.decode_varint(b"\x80")

    def test_decode_watch_response_session_bedrock(self) -> None:
        raw = wb.encode_watch_response_session(
            session_id="sess-123",
            player_name="_PlayerOne",
            player_uuid="6b620ca9-925b-54fd-83c2-78567c9ffbce",
            protocol=2,
            tunnel_service_addr="wss://edge.example.invalid/tunnel",
        )
        msg = wb.decode_watch_response(raw)
        self.assertEqual(msg.kind, "session")
        assert msg.session is not None
        self.assertEqual(msg.session.session_id, "sess-123")
        self.assertEqual(msg.session.player_name, "_PlayerOne")
        self.assertEqual(msg.session.player_uuid, "6b620ca9-925b-54fd-83c2-78567c9ffbce")
        self.assertEqual(msg.session.protocol, "bedrock")
        self.assertEqual(msg.session.tunnel_service_addr, "wss://edge.example.invalid/tunnel")

    def test_decode_watch_response_readiness_challenge(self) -> None:
        # field 2 (length-delimited) = ReadinessChallenge
        raw = wb._encode_field_bytes(2, wb._encode_field_string(1, "req-1"))
        msg = wb.decode_watch_response(raw)
        self.assertEqual(msg.kind, "readiness_challenge")
        self.assertIsNone(msg.session)

    def test_encode_session_rejection_wire_layout(self) -> None:
        raw = wb.encode_session_rejection("sess-999", code=14, message="Waking up!")
        top = wb.parse_proto_fields(raw)
        self.assertEqual(len(top), 1)
        self.assertEqual(top[0][0], 1)
        self.assertEqual(top[0][1], 2)
        inner = dict((f, v) for f, _w, v in wb.parse_proto_fields(top[0][2]))  # type: ignore[arg-type]
        self.assertEqual(inner[1], b"sess-999")
        status_fields = dict((f, v) for f, _w, v in wb.parse_proto_fields(inner[2]))  # type: ignore[arg-type]
        self.assertEqual(status_fields[1], 14)
        self.assertEqual(status_fields[2], b"Waking up!")


class TestWebSocketFrames(unittest.TestCase):
    def test_rfc6455_accept_vector(self) -> None:
        # Official RFC 6455 Section 1.3 test vector
        self.assertEqual(
            wb.compute_ws_accept("dGhlIHNhbXBsZSBub25jZQ=="),
            "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=",
        )

    def test_frame_roundtrip_short_and_extended_masked(self) -> None:
        for payload in (b"", b"hello", b"x" * 300):
            frame = wb.encode_ws_frame(wb.WS_OP_BINARY, payload, mask=True, mask_key=b"\x01\x02\x03\x04")
            fin, opcode, decoded = wb.read_ws_frame(_FakeSocket(frame))  # type: ignore[arg-type]
            self.assertTrue(fin)
            self.assertEqual(opcode, wb.WS_OP_BINARY)
            self.assertEqual(decoded, payload)

    def test_frame_roundtrip_unmasked_server_frame(self) -> None:
        payload = b"server-ping"
        frame = wb.encode_ws_frame(wb.WS_OP_PING, payload, mask=False)
        fin, opcode, decoded = wb.read_ws_frame(_FakeSocket(frame))  # type: ignore[arg-type]
        self.assertTrue(fin)
        self.assertEqual(opcode, wb.WS_OP_PING)
        self.assertEqual(decoded, payload)

    def test_close_frame_contains_status_code(self) -> None:
        frame = wb.encode_ws_close(1000, "waking server", mask=False)
        _fin, opcode, payload = wb.read_ws_frame(_FakeSocket(frame))  # type: ignore[arg-type]
        self.assertEqual(opcode, wb.WS_OP_CLOSE)
        self.assertEqual(payload[:2], b"\x03\xe8")  # 1000 big-endian
        self.assertEqual(payload[2:], b"waking server")


class TestCredentialsLoading(unittest.TestCase):
    def test_load_from_files_and_repr_redacts_token(self) -> None:
        secret_val = "T-super-secret-do-not-leak"
        with tempfile.TemporaryDirectory() as tmp:
            server_dir = Path(tmp)
            connect_dir = server_dir / "plugins" / "connect"
            connect_dir.mkdir(parents=True)
            (connect_dir / "config.yml").write_text(
                "endpoint: demo-endpoint\nallow-offline-mode-players: false\n",
                encoding="utf-8",
            )
            (connect_dir / "token.json").write_text(
                json.dumps({"token": secret_val}),
                encoding="utf-8",
            )
            creds = wb.load_connect_credentials(server_dir, env={})
            self.assertEqual(creds.endpoint, "demo-endpoint")
            self.assertFalse(creds.allow_offline_mode)
            self.assertNotIn(secret_val, repr(creds))
            headers = creds.build_headers()
            self.assertEqual(headers["Authorization"], f"Bearer {secret_val}")
            self.assertEqual(headers["Connect-Endpoint"], "demo-endpoint")
            self.assertEqual(headers["Connect-Endpoint-Offline-Mode"], "false")

    def test_env_token_overrides_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            server_dir = Path(tmp)
            connect_dir = server_dir / "plugins" / "connect"
            connect_dir.mkdir(parents=True)
            (connect_dir / "config.yml").write_text("endpoint: env-demo\n", encoding="utf-8")
            (connect_dir / "token.json").write_text('{"token":"file-tok"}', encoding="utf-8")
            creds = wb.load_connect_credentials(server_dir, env={"CONNECT_TOKEN": "env-tok"})
            self.assertEqual(creds.token, "env-tok")


class TestWakeBridgeStateMachine(unittest.TestCase):
    def _creds(self) -> wb.ConnectCredentials:
        return wb.ConnectCredentials(endpoint="demo-node", token="T-fake-test-token")

    def test_wake_handoff_closes_ws_before_starting_server(self) -> None:
        events = []
        sent_frames = []
        now = [100.0]

        def send_bin(payload: bytes) -> None:
            events.append("reject")
            sent_frames.append(payload)

        def close_ws() -> None:
            events.append("close")

        def wake_cb(proposal: wb.SessionProposal) -> bool:
            events.append(f"wake:{proposal.player_name}")
            return True

        bridge = wb.WakeBridge(
            self._creds(),
            on_wake=wake_cb,
            wake_cooldown_seconds=90.0,
            clock=lambda: now[0],
            log=lambda _msg: None,
        )
        raw = wb.encode_watch_response_session("s1", player_name="Alex", protocol=1)
        woke = bridge.handle_watch_response(raw, send_bin, close_ws)
        self.assertTrue(woke)
        self.assertEqual(events, ["reject", "close", "wake:Alex"])
        self.assertEqual(len(sent_frames), 1)

        # Duplicate session id is rejected over the wire but never re-wakes
        woke_dup = bridge.handle_watch_response(raw, send_bin, close_ws)
        self.assertFalse(woke_dup)
        self.assertEqual(events, ["reject", "close", "wake:Alex", "reject"])

        # New session within cooldown does not trigger another wake
        now[0] = 130.0
        raw2 = wb.encode_watch_response_session("s2", player_name="Steve", protocol=2)
        self.assertFalse(bridge.handle_watch_response(raw2, send_bin, close_ws))

        # After cooldown elapses, a new session wakes again
        now[0] = 200.0
        raw3 = wb.encode_watch_response_session("s3", player_name="Steve", protocol=2)
        self.assertTrue(bridge.handle_watch_response(raw3, send_bin, close_ws))
        self.assertEqual(events[-2:], ["close", "wake:Steve"])

    def test_dry_run_never_calls_wake_callback(self) -> None:
        called = []
        bridge = wb.WakeBridge(
            self._creds(),
            on_wake=lambda _p: (called.append(True) or True),
            dry_run=True,
            log=lambda _msg: None,
        )
        raw = wb.encode_watch_response_session("dry-1", player_name="Alex", protocol=1)
        self.assertTrue(bridge.handle_watch_response(raw, lambda _b: None, lambda: None))
        self.assertEqual(called, [])

    def test_run_stays_detached_when_server_is_running(self) -> None:
        checks = []

        def is_running() -> bool:
            checks.append(True)
            if len(checks) >= 2:
                bridge.stop()
            return True

        bridge = wb.WakeBridge(
            self._creds(),
            is_server_running=is_running,
            sleep=lambda _s: None,
            log=lambda _msg: None,
        )
        with mock.patch.object(wb, "MinimalWebSocketClient") as ws_cls:
            rc = bridge.run()
        self.assertEqual(rc, 0)
        ws_cls.assert_not_called()

    def test_maintenance_lock_blocks_wake_and_sends_custom_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "maintenance.lock"
            wb.set_maintenance_lock(lock_path, True, reason="Updating plugins — back soon!")
            locked, reason = wb.read_maintenance_lock(lock_path)
            self.assertTrue(locked)
            self.assertEqual(reason, "Updating plugins — back soon!")

            sent = []
            closed = []
            woke = []
            bridge = wb.WakeBridge(
                self._creds(),
                on_wake=lambda _p: (woke.append(True) or True),
                maintenance_lock_path=lock_path,
                log=lambda _msg: None,
            )
            raw = wb.encode_watch_response_session("m1", player_name="Alex", protocol=1)
            did_wake = bridge.handle_watch_response(raw, sent.append, lambda: closed.append(True))
            self.assertFalse(did_wake)
            self.assertEqual(closed, [])
            self.assertEqual(woke, [])
            self.assertEqual(len(sent), 1)
            self.assertIn(b"Updating plugins", sent[0])

            # Unlocking allows normal wake again
            wb.set_maintenance_lock(lock_path, False)
            locked2, _ = wb.read_maintenance_lock(lock_path)
            self.assertFalse(locked2)
            did_wake2 = bridge.handle_watch_response(raw, sent.append, lambda: closed.append(True))
            self.assertTrue(did_wake2)
            self.assertEqual(len(closed), 1)
            self.assertEqual(len(woke), 1)


if __name__ == "__main__":
    unittest.main()
