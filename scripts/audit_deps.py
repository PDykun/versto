#!/usr/bin/env python3
"""Unified dependency vulnerability audit wrapper for local CI and GitHub Actions.

Runs ``pip-audit --no-deps --disable-pip --format json`` against the repository's
hashed lockfiles and headless requirements, separating actionable vulnerabilities
(those with a released fix version) from unfixed upstream advisories.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent

DEFAULT_TARGETS: tuple[str, ...] = (
    "requirements-lock-macos.txt",
    "requirements-lock-win.txt",
    "requirements-lock-win-arm64.txt",
    "requirements-headless.txt",
)


@dataclass(frozen=True)
class VulnFinding:
    package: str
    version: str
    vuln_id: str
    fix_versions: tuple[str, ...]


def parse_audit_json(raw_stdout: str) -> tuple[list[VulnFinding], list[VulnFinding]]:
    """Parse ``pip-audit --format json`` stdout into (fixable, unfixed) findings."""
    payload = json.loads(raw_stdout)
    deps = payload.get("dependencies")
    if not isinstance(deps, list):
        raise ValueError("Unexpected pip-audit JSON format: missing 'dependencies' list")

    fixable: list[VulnFinding] = []
    unfixed: list[VulnFinding] = []
    seen: set[tuple[str, str, str]] = set()

    for dep in deps:
        if not isinstance(dep, dict):
            continue
        pkg = str(dep.get("name", ""))
        ver = str(dep.get("version", ""))
        for vuln in dep.get("vulns") or ():
            if not isinstance(vuln, dict):
                continue
            vuln_id = str(vuln.get("id", ""))
            key = (pkg.lower(), ver, vuln_id)
            if key in seen:
                continue
            seen.add(key)
            fixes = tuple(str(v) for v in (vuln.get("fix_versions") or ()) if v)
            finding = VulnFinding(package=pkg, version=ver, vuln_id=vuln_id, fix_versions=fixes)
            if fixes:
                fixable.append(finding)
            else:
                unfixed.append(finding)

    return fixable, unfixed


def resolve_pip_audit_cmd() -> list[str] | None:
    """Locate a callable ``pip-audit`` command (venv, PATH, or ``uvx``)."""
    venv_candidate = Path(sys.executable).resolve().parent / "pip-audit"
    if venv_candidate.is_file() and os.access(venv_candidate, os.X_OK):
        return [str(venv_candidate)]

    if found := shutil.which("pip-audit"):
        return [found]

    uvx = shutil.which("uvx")
    if not uvx and Path("/opt/homebrew/bin/uvx").is_file():
        uvx = "/opt/homebrew/bin/uvx"
    if uvx:
        return [uvx, "pip-audit"]

    return None


def build_audit_env() -> dict[str, str]:
    """Build subprocess environment with certifi CA bundle fallback for macOS sandboxes."""
    env = os.environ.copy()
    if not env.get("SSL_CERT_FILE"):
        try:
            import certifi

            env["SSL_CERT_FILE"] = certifi.where()
        except ImportError:
            pass
    env.setdefault("UV_NATIVE_TLS", "false")
    return env


def _looks_like_network_error(stderr: str) -> bool:
    lowered = stderr.lower()
    markers = (
        "connectionerror",
        "failed to resolve",
        "nodename nor servname",
        "temporary failure in name resolution",
        "timed out",
        "network is unreachable",
        "failed to fetch",
        "could not find a version",
        "newconnectionerror",
        "osstatus",
    )
    return any(marker in lowered for marker in markers)


def audit_file(
    cmd_prefix: list[str],
    req_path: Path,
    *,
    env: dict[str, str],
    allow_offline: bool,
) -> tuple[list[VulnFinding], list[VulnFinding], bool]:
    """Run pip-audit for a single requirements file.

    Returns ``(fixable, unfixed, skipped_offline)``.
    """
    cmd = [*cmd_prefix, "--no-deps", "--disable-pip", "--format", "json", "-r", str(req_path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)

    stdout = proc.stdout.strip()
    if stdout:
        try:
            fixable, unfixed = parse_audit_json(stdout)
            return fixable, unfixed, False
        except (json.JSONDecodeError, ValueError):
            pass

    stderr = proc.stderr.strip()
    if allow_offline and _looks_like_network_error(stderr):
        print(f"[SKIP] {req_path.name}: offline / network unavailable ({stderr.splitlines()[-1] if stderr else 'no output'})")
        return [], [], True

    raise RuntimeError(f"pip-audit failed for {req_path.name} (exit {proc.returncode}): {stderr or stdout}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit pinned Python dependencies via pip-audit.")
    parser.add_argument(
        "files",
        nargs="*",
        help="Requirements/lock files to audit (defaults to all platform lockfiles + headless).",
    )
    parser.add_argument(
        "--fail-on-unfixed",
        action="store_true",
        help="Also exit non-zero when vulnerabilities have no released fix version.",
    )
    parser.add_argument(
        "--allow-offline",
        action="store_true",
        help="Skip with warning instead of failing if PyPI/OSV is unreachable.",
    )
    parser.add_argument(
        "--strict-tool",
        action="store_true",
        help="Exit non-zero if pip-audit / uvx is not installed.",
    )
    args = parser.parse_args(argv)

    cmd_prefix = resolve_pip_audit_cmd()
    if cmd_prefix is None:
        msg = "pip-audit (or uvx) not found. Install with: .venv/bin/pip install pip-audit (or brew install uv)."
        if args.strict_tool:
            print(f"[FAIL] {msg}", file=sys.stderr)
            return 2
        print(f"[SKIP] {msg}")
        return 0

    targets = [Path(f) if Path(f).is_absolute() else (ROOT_DIR / f) for f in (args.files or DEFAULT_TARGETS)]
    env = build_audit_env()

    has_failure = False
    for req_path in targets:
        if not req_path.is_file():
            print(f"[FAIL] Missing requirements file: {req_path}", file=sys.stderr)
            has_failure = True
            continue

        try:
            fixable, unfixed, skipped = audit_file(
                cmd_prefix,
                req_path,
                env=env,
                allow_offline=args.allow_offline,
            )
        except RuntimeError as exc:
            print(f"[FAIL] {exc}", file=sys.stderr)
            has_failure = True
            continue

        if skipped:
            continue

        if fixable or (args.fail_on_unfixed and unfixed):
            has_failure = True
            print(f"[FAIL] {req_path.name}: {len(fixable)} fixable, {len(unfixed)} unfixed")
        elif unfixed:
            print(f"[WARN] {req_path.name}: 0 fixable, {len(unfixed)} unfixed advisory (no fix released yet)")
        else:
            print(f"[OK] {req_path.name}: 0 vulnerabilities")

        for item in fixable:
            print(f"  - FIXABLE: {item.package}=={item.version} {item.vuln_id} -> fix: {', '.join(item.fix_versions)}")
        for item in unfixed:
            print(f"  - UNFIXED: {item.package}=={item.version} {item.vuln_id} (no fix version yet)")

    return 1 if has_failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
