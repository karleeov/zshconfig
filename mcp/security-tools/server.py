#!/usr/bin/env python3
"""Scoped security-tool MCP server (stdio).

Exposes a small, fixed set of local scanners plus the OWASP ZAP REST API to
MCP clients (Claude Code, pi). Every tool that touches a target requires a
scope file and refuses out-of-scope targets BEFORE any process or HTTP request
starts. A scope file is a mechanical boundary, not proof of authorization.

Registered by deploy.ps1 from mcp/servers.json. Runtime deps come from the
venv that `zsc pentest` creates (~/.local/share/zsc/mcp-venv).
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

MAX_OUTPUT = 20_000
DEFAULT_TIMEOUT = 900
ZAP_BASE = os.environ.get("ZAP_API_BASE", "http://127.0.0.1:8080")
ZAP_API_KEY = os.environ.get("ZAP_API_KEY", "")

# Scanners live in ~/.local/bin (pipx, release binaries) and ~/go/bin (go install).
for _extra in (Path.home() / "go" / "bin", Path.home() / ".local" / "bin"):
    _dir = str(_extra)
    if _extra.is_dir() and _dir not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = _dir + os.pathsep + os.environ.get("PATH", "")

_PORTS = re.compile(r"^(top-\d{1,4}|\d{1,5}(-\d{1,5})?(,\d{1,5}(-\d{1,5})?)*)$")
_SEVERITY = re.compile(r"^(info|low|medium|high|critical)(,(info|low|medium|high|critical))*$")


class Refused(Exception):
    """The request was rejected before any side effect happened."""


class ToolFailure(Exception):
    """The tool could not run (missing binary, unreachable API, timeout)."""


def _load_scope_check():
    candidates = []
    env = os.environ.get("ZSC_SCOPE_CHECK")
    if env:
        candidates.append(Path(env))
    here = Path(__file__).resolve()
    candidates.append(here.parents[2] / "skills" / "chef-knife-roll" / "scripts" / "scope_check.py")
    candidates.append(Path.home() / ".agents" / "skills" / "chef-knife-roll" / "scripts" / "scope_check.py")
    for path in candidates:
        if path.is_file():
            spec = importlib.util.spec_from_file_location("scope_check", path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module  # dataclasses resolves types through sys.modules
            spec.loader.exec_module(module)
            return module
    raise ToolFailure("scope_check.py not found; set ZSC_SCOPE_CHECK")


_SCOPE_MODULE = None


def scope_module():
    global _SCOPE_MODULE
    if _SCOPE_MODULE is None:
        _SCOPE_MODULE = _load_scope_check()
    return _SCOPE_MODULE


def enforce_scope(target: str, scope: str) -> str:
    """Return the normalized host when target is in scope, otherwise raise Refused."""
    sc = scope_module()
    path = Path(scope).expanduser()
    if not path.is_file():
        raise Refused(f"scope file not found: {scope}")
    try:
        rules = sc.load_scope(path)
        host, _ = sc.parse_target(target)
        if not sc.allowed(target, rules):
            raise Refused(f"out of scope: {host} (scope: {path})")
    except sc.ScopeError as exc:
        raise Refused(f"scope error: {exc}") from exc
    return host


def _run(argv: list[str], timeout: int = DEFAULT_TIMEOUT) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise ToolFailure(f"{argv[0]} is not installed (run: zsc pentest)") from exc
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout}s"
    return proc.returncode, proc.stdout, proc.stderr


def _report(argv: list[str], code: int, out: str, err: str) -> str:
    text = (out or "") + (f"\n[stderr]\n{err}" if err else "")
    if len(text) > MAX_OUTPUT:
        text = text[:MAX_OUTPUT] + f"\n... truncated at {MAX_OUTPUT} chars"
    return f"$ {' '.join(argv)}\nexit={code}\n{text}"


def _target_url(target: str, host: str) -> str:
    return target if "://" in target else f"https://{host}"


def nmap_scan(target: str, scope: str, ports: str = "top-100", timeout: int = DEFAULT_TIMEOUT) -> str:
    """Service/version scan of one in-scope host. ports: 'top-N' or '80,443,8000-8100'."""
    host = enforce_scope(target, scope)
    if not _PORTS.fullmatch(ports):
        raise Refused(f"invalid ports spec: {ports!r}")
    if ports.startswith("top-"):
        argv = ["nmap", "-sV", "-T3", "--top-ports", ports[4:], "-oN", "-", host]
    else:
        argv = ["nmap", "-sV", "-T3", "-p", ports, "-oN", "-", host]
    return _report(argv, *_run(argv, timeout))


def nuclei_scan(target: str, scope: str, severity: str = "medium,high,critical", timeout: int = DEFAULT_TIMEOUT) -> str:
    """Template scan of one in-scope URL at a conservative rate."""
    host = enforce_scope(target, scope)
    if not _SEVERITY.fullmatch(severity):
        raise Refused(f"invalid severity list: {severity!r}")
    argv = [
        "nuclei", "-u", _target_url(target, host),
        "-rl", "20", "-c", "10", "-severity", severity, "-silent", "-jsonl",
    ]
    return _report(argv, *_run(argv, timeout))


def ffuf_fuzz(target: str, scope: str, wordlist: str = "", timeout: int = DEFAULT_TIMEOUT) -> str:
    """Directory/endpoint fuzzing of one in-scope URL at 20 requests/second."""
    host = enforce_scope(target, scope)
    url = _target_url(target, host)
    if not url.endswith("/"):
        url += "/"
    path = Path(wordlist).expanduser() if wordlist else Path.home() / "tools" / "wordlists" / "directories.txt"
    if not path.is_file():
        raise Refused(f"wordlist not found: {path} (run: zsc pentest)")
    argv = [
        "ffuf", "-u", url + "FUZZ", "-w", str(path),
        "-rate", "20", "-mc", "200,204,301,302,307,401,403", "-s",
    ]
    return _report(argv, *_run(argv, timeout))


def sqlmap_scan(target: str, scope: str, timeout: int = DEFAULT_TIMEOUT) -> str:
    """Non-interactive SQL injection check of one in-scope URL (level 1, risk 1)."""
    host = enforce_scope(target, scope)
    argv = ["sqlmap", "-u", _target_url(target, host), "--batch", "--level", "1", "--risk", "1", "--disable-color"]
    return _report(argv, *_run(argv, timeout))


def _zap(path: str, params: dict, timeout: int = 60) -> str:
    query = dict(params)
    if ZAP_API_KEY:
        query["apikey"] = ZAP_API_KEY
    url = f"{ZAP_BASE}{path}?{urllib.parse.urlencode(query)}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.read().decode("utf-8", "replace")
    except OSError as exc:
        raise ToolFailure(
            f"ZAP API unreachable at {ZAP_BASE} ({exc}); start it with "
            "~/tools/zaproxy/zap.sh -daemon -host 127.0.0.1 -port 8080"
        ) from exc


def zap_status() -> str:
    """ZAP version and reachability (no target, no scope needed)."""
    return _zap("/JSON/core/view/version/", {})


def zap_spider(target: str, scope: str) -> str:
    """Start a ZAP spider crawl of one in-scope URL."""
    host = enforce_scope(target, scope)
    return _zap("/JSON/spider/action/scan/", {"url": _target_url(target, host)})


def zap_active_scan(target: str, scope: str) -> str:
    """Start a ZAP active scan of one in-scope URL. Active testing: authorized targets only."""
    host = enforce_scope(target, scope)
    return _zap("/JSON/ascan/action/scan/", {"url": _target_url(target, host)})


def zap_alerts(target: str, scope: str) -> str:
    """Read ZAP alerts recorded for one in-scope base URL."""
    host = enforce_scope(target, scope)
    return _zap("/JSON/core/view/alerts/", {"baseurl": _target_url(target, host)})


TOOLS = [
    nmap_scan, nuclei_scan, ffuf_fuzz, sqlmap_scan,
    zap_status, zap_spider, zap_active_scan, zap_alerts,
]

try:
    from fastmcp import FastMCP
except ImportError:  # the unit tests and CLI mode run without the MCP runtime
    FastMCP = None


def build_server():
    if FastMCP is None:
        raise ToolFailure("fastmcp is not installed (run: zsc pentest)")
    mcp = FastMCP("security-tools")
    for fn in TOOLS:
        mcp.tool(fn)
    return mcp


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zsc sec",
        description="Scoped security tools — the same guardrails as the MCP server.",
    )
    sub = parser.add_subparsers(dest="tool", required=True)

    def target_tool(name: str, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("target")
        p.add_argument("--scope", required=True, help="scope file covering the target")
        return p

    p = target_tool("nmap", "service/version scan of one host")
    p.add_argument("--ports", default="top-100", help="'top-N' or '80,443,8000-8100'")
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)

    p = target_tool("nuclei", "template scan of one URL at a conservative rate")
    p.add_argument("--severity", default="medium,high,critical")
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)

    p = target_tool("ffuf", "directory/endpoint fuzzing of one URL at 20 req/s")
    p.add_argument("--wordlist", default="")
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)

    p = target_tool("sqlmap", "non-interactive SQL injection check (level 1, risk 1)")
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)

    sub.add_parser("zap-status", help="ZAP version and reachability (no target, no scope)")
    target_tool("zap-spider", "start a ZAP spider crawl of one URL")
    target_tool("zap-active-scan", "start a ZAP active scan of one URL")
    target_tool("zap-alerts", "read ZAP alerts for one base URL")
    return parser


def cli(argv: list[str]) -> int:
    """CLI entry: `server.py cli <tool> ...`. Exit 0 ok, 2 refused, 3 tool failure."""
    args = build_parser().parse_args(argv)
    try:
        if args.tool == "nmap":
            out = nmap_scan(args.target, args.scope, ports=args.ports, timeout=args.timeout)
        elif args.tool == "nuclei":
            out = nuclei_scan(args.target, args.scope, severity=args.severity, timeout=args.timeout)
        elif args.tool == "ffuf":
            out = ffuf_fuzz(args.target, args.scope, wordlist=args.wordlist, timeout=args.timeout)
        elif args.tool == "sqlmap":
            out = sqlmap_scan(args.target, args.scope, timeout=args.timeout)
        elif args.tool == "zap-status":
            out = zap_status()
        elif args.tool == "zap-spider":
            out = zap_spider(args.target, args.scope)
        elif args.tool == "zap-active-scan":
            out = zap_active_scan(args.target, args.scope)
        else:
            out = zap_alerts(args.target, args.scope)
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except ToolFailure as exc:
        print(f"tool failure: {exc}", file=sys.stderr)
        return 3
    print(out)
    return 0


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "cli":
        return cli(sys.argv[2:])
    build_server().run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
