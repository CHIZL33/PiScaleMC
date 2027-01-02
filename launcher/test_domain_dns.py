#!/usr/bin/env python3
"""Unit tests for PiScaleMC free custom-domain DNS helper."""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path
from typing import List, Tuple

LAUNCHER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(LAUNCHER_DIR))

import domain_dns as dd  # noqa: E402


WINDOWS_SRV_SAMPLE = """Server:  UnKnown
Address:  192.168.1.1

_minecraft._tcp.play.example.com\tSRV service location:
\t  priority       = 0
\t  weight         = 5
\t  port           = 25565
\t  svr hostname   = 12345.gl.at.ply.gg
"""

LINUX_SRV_SAMPLE = """Server:\t\t1.1.1.1
Address:\t1.1.1.1#53

Non-authoritative answer:
_minecraft._tcp.play.example.com\tservice = 10 2 30001 backup.gl.at.ply.gg.
_minecraft._tcp.play.example.com\tservice = 0 5 25565 primary.gl.at.ply.gg.
"""


class TestDomainDns(unittest.TestCase):
    def test_parse_tunnel_endpoint(self) -> None:
        self.assertEqual(
            dd.parse_tunnel_endpoint("  Example.GL.At.Ply.GG:19132.  "),
            {"host": "example.gl.at.ply.gg", "port": 19132, "raw": "Example.GL.At.Ply.GG:19132."},
        )
        self.assertEqual(
            dd.parse_tunnel_endpoint("demo.gl.joinmc.link"),
            {"host": "demo.gl.joinmc.link", "port": None, "raw": "demo.gl.joinmc.link"},
        )
        for bad in ("", "tcp://foo.example.com:25565", "udp://a.b", "foo.com:0", "foo.com:70000", "foo.com:abc", "bad host:25565", "a:b:c"):
            with self.assertRaises(ValueError, msg=bad):
                dd.parse_tunnel_endpoint(bad)

    def test_split_domain_parts(self) -> None:
        self.assertEqual(dd.split_domain_parts("play.example.com"), ("play", "example.com"))
        self.assertEqual(dd.split_domain_parts("example.com"), ("", "example.com"))
        self.assertEqual(dd.split_domain_parts("play.example.co.uk"), ("play", "example.co.uk"))
        self.assertEqual(dd.split_domain_parts("mc.eu.example.com."), ("mc.eu", "example.com"))

    def test_lookup_srv_records_windows_and_linux(self) -> None:
        win_runner = lambda args, timeout: (0, WINDOWS_SRV_SAMPLE)  # noqa: E731
        win_recs = dd.lookup_srv_records("_minecraft._tcp.play.example.com", runner=win_runner)
        self.assertEqual(len(win_recs), 1)
        self.assertEqual(win_recs[0], {
            "priority": 0,
            "weight": 5,
            "port": 25565,
            "target": "12345.gl.at.ply.gg",
        })

        linux_runner = lambda args, timeout: (0, LINUX_SRV_SAMPLE)  # noqa: E731
        linux_recs = dd.lookup_srv_records("_minecraft._tcp.play.example.com", runner=linux_runner)
        self.assertEqual(len(linux_recs), 2)
        # Sorted by (priority, -weight)
        self.assertEqual(linux_recs[0]["target"], "primary.gl.at.ply.gg")
        self.assertEqual(linux_recs[0]["port"], 25565)
        self.assertEqual(linux_recs[1]["target"], "backup.gl.at.ply.gg")

        # Offline / missing nslookup returns empty list gracefully
        def _missing(args: List[str], timeout: float) -> Tuple[int, str]:
            raise FileNotFoundError("nslookup not installed")

        self.assertEqual(dd.lookup_srv_records("_minecraft._tcp.play.example.com", runner=_missing), [])

    def test_resolve_playit_target_unwraps_joinmc_link(self) -> None:
        calls: List[str] = []

        def _fake_lookup(fqdn: str):
            calls.append(fqdn)
            return [{"priority": 0, "weight": 5, "port": 44123, "target": "realnode.gl.at.ply.gg"}]

        res = dd.resolve_playit_target("sample.gl.joinmc.link", None, lookup_fn=_fake_lookup)
        self.assertEqual(calls, ["_minecraft._tcp.sample.gl.joinmc.link"])
        self.assertTrue(res["unwrapped"])
        self.assertEqual(res["host"], "realnode.gl.at.ply.gg")
        self.assertEqual(res["port"], 44123)

        # Direct host:port does not invoke lookup
        direct = dd.resolve_playit_target("realnode.gl.at.ply.gg", 44123, lookup_fn=_fake_lookup)
        self.assertFalse(direct["unwrapped"])
        self.assertEqual(len(calls), 1)

    def test_generate_dns_records_namecom_and_cloudflare(self) -> None:
        fake_lookup = lambda fqdn: [{"priority": 0, "weight": 5, "port": 45678, "target": "node1.gl.at.ply.gg"}]  # noqa: E731
        plan = dd.generate_dns_records(
            custom_domain="play.example.com",
            java_endpoint="demo.gl.joinmc.link",
            bedrock_endpoint="brnode.gl.at.ply.gg:19132",
            provider="name.com",
            resolve_upstream=True,
            lookup_fn=fake_lookup,
        )
        self.assertEqual(plan["provider"], "name.com")
        self.assertEqual(plan["java_connect"], "play.example.com")
        self.assertEqual(plan["bedrock_connect"], "bedrock.example.com:19132")
        self.assertEqual(len(plan["records"]), 2)

        java_rec = plan["records"][0]
        self.assertEqual(java_rec["type"], "SRV")
        self.assertEqual(java_rec["display_host"], "_minecraft._tcp.play")
        self.assertEqual(java_rec["priority"], 0)
        self.assertEqual(java_rec["namecom_answer"], "5 45678 node1.gl.at.ply.gg")
        self.assertEqual(java_rec["answer"], "5 45678 node1.gl.at.ply.gg")

        # Separate bedrock subdomain avoids RFC 1034 CNAME+SRV collision
        br_rec = plan["records"][1]
        self.assertEqual(br_rec["type"], "CNAME")
        self.assertEqual(br_rec["display_host"], "bedrock")
        self.assertEqual(br_rec["fqdn"], "bedrock.example.com")
        self.assertNotEqual(br_rec["fqdn"], plan["custom_domain"])

        # Warnings include Bedrock SRV caveat
        self.assertTrue(any("ignores _minecraft._tcp srv" in w.lower() for w in plan["warnings"]))

        # Cloudflare formatting + apex domain + gray cloud warning
        cf = dd.generate_dns_records(
            custom_domain="example.com",
            java_endpoint="node1.gl.at.ply.gg:45678",
            bedrock_endpoint="",
            provider="cloudflare",
            resolve_upstream=False,
        )
        self.assertEqual(cf["records"][0]["display_host"], "_minecraft._tcp")
        self.assertEqual(cf["records"][0]["proxy_status"], "DNS only (gray)")
        self.assertTrue(any("gray cloud" in w.lower() for w in cf["warnings"]))

    def test_verify_custom_domain_dns_pass_and_trap_detection(self) -> None:
        # Clean pass with matching host, port, and bedrock resolution
        def _ok_runner(args: List[str], timeout: float) -> Tuple[int, str]:
            if "-type=SRV" in args:
                return 0, WINDOWS_SRV_SAMPLE
            return 0, (
                "Server: 1.1.1.1\nAddress: 1.1.1.1#53\n"
                "bedrock.example.com\tcanonical name = br.gl.at.ply.gg.\n"
                "Name:\tbr.gl.at.ply.gg\nAddress: 203.0.113.10\n"
            )

        res_ok = dd.verify_custom_domain_dns(
            "play.example.com",
            expected_java_host="12345.gl.at.ply.gg",
            expected_java_port=25565,
            bedrock_domain="bedrock.example.com",
            runner=_ok_runner,
        )
        self.assertTrue(res_ok["ok"])
        self.assertTrue(res_ok["summary"].startswith("PASS"))

        # RFC 2782 trap detected if SRV target is *.gl.joinmc.link
        trap_out = WINDOWS_SRV_SAMPLE.replace("12345.gl.at.ply.gg", "bad.gl.joinmc.link")
        res_trap = dd.verify_custom_domain_dns(
            "play.example.com",
            runner=lambda args, timeout: (0, trap_out),
        )
        self.assertFalse(res_trap["ok"])
        self.assertTrue(any("RFC 2782" in c["name"] and not c["ok"] for c in res_trap["checks"]))

    def test_no_shell_true_in_domain_dns(self) -> None:
        tree = ast.parse((LAUNCHER_DIR / "domain_dns.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant):
                        self.assertFalse(kw.value.value)


if __name__ == "__main__":
    unittest.main()
