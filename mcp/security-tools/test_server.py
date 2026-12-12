#!/usr/bin/env python3
"""Unit tests for the scoped security-tool MCP server.

Run from the repo root:
    python3 -m unittest discover -s mcp/security-tools
No scanner, no ZAP and no network access are needed: the process runner and the
ZAP client are patched, so a refusal must happen before either is called.
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server  # noqa: E402

SCOPE = """\
# authorized targets
example.com
*.example.com
203.0.113.10
!admin.example.com
"""


class ScopeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.scope = self.tmp / "scope.txt"
        self.scope.write_text(SCOPE, encoding="utf-8")

    def test_in_scope_host_is_allowed_and_argv_uses_the_normalized_host(self):
        with mock.patch.object(server, "_run", return_value=(0, "ok", "")) as run:
            out = server.nmap_scan("https://app.example.com/path", str(self.scope), ports="80,443")
        argv = run.call_args[0][0]
        self.assertEqual(argv[0], "nmap")
        self.assertIn("app.example.com", argv)
        self.assertIn("80,443", argv)
        self.assertNotIn("https://app.example.com/path", argv)
        self.assertIn("exit=0", out)

    def test_out_of_scope_target_is_refused_without_running_anything(self):
        with mock.patch.object(server, "_run", side_effect=AssertionError("must not run")):
            with self.assertRaises(server.Refused):
                server.nmap_scan("evil.test", str(self.scope))

    def test_exclusion_wins_over_the_wildcard_rule(self):
        with mock.patch.object(server, "_run", side_effect=AssertionError("must not run")):
            with self.assertRaises(server.Refused):
                server.nuclei_scan("https://admin.example.com", str(self.scope))

    def test_ip_rule_is_honoured(self):
        with mock.patch.object(server, "_run", return_value=(0, "", "")) as run:
            server.nmap_scan("203.0.113.10", str(self.scope))
        self.assertIn("203.0.113.10", run.call_args[0][0])

    def test_missing_scope_file_is_refused(self):
        with mock.patch.object(server, "_run", side_effect=AssertionError("must not run")):
            with self.assertRaises(server.Refused):
                server.nmap_scan("example.com", str(self.tmp / "nope.txt"))

    def test_scope_without_allow_rules_is_refused(self):
        bad = self.tmp / "bad.txt"
        bad.write_text("!example.com\n", encoding="utf-8")
        with mock.patch.object(server, "_run", side_effect=AssertionError("must not run")):
            with self.assertRaises(server.Refused):
                server.nmap_scan("example.com", str(bad))

    def test_invalid_ports_are_refused(self):
        with mock.patch.object(server, "_run", side_effect=AssertionError("must not run")):
            with self.assertRaises(server.Refused):
                server.nmap_scan("example.com", str(self.scope), ports="80; rm -rf /")

    def test_invalid_severity_is_refused(self):
        with mock.patch.object(server, "_run", side_effect=AssertionError("must not run")):
            with self.assertRaises(server.Refused):
                server.nuclei_scan("example.com", str(self.scope), severity="high; whoami")

    def test_ffuf_requires_an_existing_wordlist(self):
        with mock.patch.object(server, "_run", side_effect=AssertionError("must not run")):
            with self.assertRaises(server.Refused):
                server.ffuf_fuzz("https://app.example.com", str(self.scope), wordlist="/nope/list.txt")

    def test_ffuf_builds_a_fuzz_url(self):
        with mock.patch.object(server, "_run", return_value=(0, "", "")) as run:
            server.ffuf_fuzz("https://app.example.com", str(self.scope), wordlist=str(self.scope))
        self.assertIn("https://app.example.com/FUZZ", run.call_args[0][0])

    def test_sqlmap_uses_conservative_flags(self):
        with mock.patch.object(server, "_run", return_value=(0, "", "")) as run:
            server.sqlmap_scan("https://app.example.com/?id=1", str(self.scope))
        argv = run.call_args[0][0]
        self.assertIn("--batch", argv)
        self.assertIn("--level", argv)
        self.assertIn("1", argv)

    def test_missing_binary_reports_tool_failure(self):
        with mock.patch.object(server.subprocess, "run", side_effect=FileNotFoundError):
            with self.assertRaises(server.ToolFailure):
                server.nmap_scan("example.com", str(self.scope))


class ZapTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scope = Path(tmp.name) / "scope.txt"
        self.scope.write_text(SCOPE, encoding="utf-8")

    def test_active_scan_out_of_scope_never_calls_the_api(self):
        with mock.patch.object(server, "_zap", side_effect=AssertionError("must not call ZAP")):
            with self.assertRaises(server.Refused):
                server.zap_active_scan("https://evil.test", str(self.scope))

    def test_active_scan_in_scope_calls_the_ascan_endpoint(self):
        with mock.patch.object(server, "_zap", return_value="{}") as zap:
            server.zap_active_scan("https://app.example.com", str(self.scope))
        self.assertEqual(zap.call_args[0][0], "/JSON/ascan/action/scan/")
        self.assertEqual(zap.call_args[0][1]["url"], "https://app.example.com")

    def test_alerts_use_baseurl(self):
        with mock.patch.object(server, "_zap", return_value="{}") as zap:
            server.zap_alerts("app.example.com", str(self.scope))
        self.assertEqual(zap.call_args[0][1]["baseurl"], "https://app.example.com")

    def test_status_needs_no_scope(self):
        with mock.patch.object(server, "_zap", return_value="{}") as zap:
            server.zap_status()
        self.assertEqual(zap.call_args[0][0], "/JSON/core/view/version/")


class CliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scope = Path(tmp.name) / "scope.txt"
        self.scope.write_text(SCOPE, encoding="utf-8")

    def test_nmap_dispatches_and_returns_zero(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(server, "_run", return_value=(0, "out", "")) as run, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = server.cli(["nmap", "app.example.com", "--scope", str(self.scope)])
        self.assertEqual(code, 0)
        self.assertIn("app.example.com", run.call_args[0][0])
        self.assertIn("exit=0", out.getvalue())

    def test_ports_flag_reaches_the_tool(self):
        with mock.patch.object(server, "_run", return_value=(0, "", "")) as run, \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            server.cli(["nmap", "app.example.com", "--scope", str(self.scope), "--ports", "80,443"])
        self.assertIn("80,443", run.call_args[0][0])

    def test_out_of_scope_returns_two(self):
        err = io.StringIO()
        with mock.patch.object(server, "_run", side_effect=AssertionError("must not run")), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = server.cli(["nmap", "evil.test", "--scope", str(self.scope)])
        self.assertEqual(code, 2)
        self.assertIn("refused", err.getvalue())

    def test_tool_failure_returns_three(self):
        with mock.patch.object(server, "_run", side_effect=server.ToolFailure("nmap is not installed")), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = server.cli(["nmap", "app.example.com", "--scope", str(self.scope)])
        self.assertEqual(code, 3)

    def test_zap_status_needs_no_scope(self):
        with mock.patch.object(server, "_zap", return_value="{}"), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = server.cli(["zap-status"])
        self.assertEqual(code, 0)

    def test_zap_active_scan_requires_scope(self):
        with mock.patch.object(server, "_zap", side_effect=AssertionError("must not call ZAP")), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                server.cli(["zap-active-scan", "https://app.example.com"])
        self.assertEqual(ctx.exception.code, 2)

    def test_unknown_tool_is_rejected(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                server.cli(["hydra", "app.example.com", "--scope", str(self.scope)])
        self.assertEqual(ctx.exception.code, 2)


class RegistrationTests(unittest.TestCase):
    def test_every_tool_is_exported(self):
        self.assertEqual(len(server.TOOLS), 8)

    def test_build_server_requires_fastmcp(self):
        with mock.patch.object(server, "FastMCP", None):
            with self.assertRaises(server.ToolFailure):
                server.build_server()


if __name__ == "__main__":
    unittest.main()
