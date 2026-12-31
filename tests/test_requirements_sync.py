"""Offline consistency tests for requirements*.txt and hashed lockfiles."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from scripts.audit_deps import parse_audit_json

ROOT_DIR = Path(__file__).resolve().parent.parent

_SHA256_HASH_RE = re.compile(r"--hash=sha256:[0-9a-f]{64}\b")

_LOCKFILE_ENVS: dict[str, dict[str, str]] = {
    "requirements-lock-macos.txt": {
        "sys_platform": "darwin",
        "platform_machine": "arm64",
        "os_name": "posix",
        "python_version": "3.12",
    },
    "requirements-lock-win.txt": {
        "sys_platform": "win32",
        "platform_machine": "AMD64",
        "os_name": "nt",
        "python_version": "3.12",
    },
    "requirements-lock-win-arm64.txt": {
        "sys_platform": "win32",
        "platform_machine": "ARM64",
        "os_name": "nt",
        "python_version": "3.12",
    },
}


def _iter_logical_lines(path: Path) -> list[str]:
    """Read a requirements file, joining backslash line continuations and stripping comments."""
    lines: list[str] = []
    buf = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            if buf:
                lines.append(buf.strip())
                buf = ""
            continue
        if stripped.endswith("\\"):
            buf += " " + stripped[:-1].strip()
        else:
            buf += " " + stripped
            lines.append(buf.strip())
            buf = ""
    if buf.strip():
        lines.append(buf.strip())
    return lines


def _parse_direct_requirements(path: Path) -> list[Requirement]:
    """Parse pinned direct requirements, recursively following ``-r`` includes."""
    reqs: list[Requirement] = []
    for line in _iter_logical_lines(path):
        if line.startswith("-r "):
            included = path.parent / line[3:].strip()
            reqs.extend(_parse_direct_requirements(included))
            continue
        if line.startswith("-"):
            continue
        reqs.append(Requirement(line))
    return reqs


def _parse_lockfile(path: Path) -> dict[str, tuple[str, list[str]]]:
    """Return ``{canonical_name: (version, sha256_hashes)}`` for a hashed lockfile."""
    entries: dict[str, tuple[str, list[str]]] = {}
    for line in _iter_logical_lines(path):
        if line.startswith("-"):
            continue
        spec_part = line.split("--hash=", 1)[0].strip()
        hashes = _SHA256_HASH_RE.findall(line)
        req = Requirement(spec_part)
        specs = list(req.specifier)
        if len(specs) != 1 or specs[0].operator != "==":
            raise AssertionError(f"Lockfile {path.name} entry is not strictly pinned with ==: {spec_part!r}")
        entries[canonicalize_name(req.name)] = (specs[0].version, hashes)
    return entries


def _pinned_version(req: Requirement) -> str:
    specs = list(req.specifier)
    if len(specs) != 1 or specs[0].operator != "==":
        raise AssertionError(f"Expected exact == pin for {req}")
    return specs[0].version


class TestRequirementsSync(unittest.TestCase):
    def test_headless_and_main_requirements_share_identical_pins(self) -> None:
        main_reqs = {
            canonicalize_name(r.name): _pinned_version(r)
            for r in _parse_direct_requirements(ROOT_DIR / "requirements.txt")
        }
        headless_reqs = {
            canonicalize_name(r.name): _pinned_version(r)
            for r in _parse_direct_requirements(ROOT_DIR / "requirements-headless.txt")
        }

        shared = sorted(set(main_reqs) & set(headless_reqs))
        self.assertGreater(len(shared), 0, "Expected shared packages between requirements.txt and requirements-headless.txt")
        self.assertIn("lxml", headless_reqs, "requirements-headless.txt must include lxml for core.feeds / headless CLI")
        for pkg in shared:
            self.assertEqual(
                headless_reqs[pkg],
                main_reqs[pkg],
                f"Version mismatch for {pkg}: requirements.txt={main_reqs[pkg]} vs requirements-headless.txt={headless_reqs[pkg]}",
            )

    def test_all_lockfiles_match_direct_requirements_and_markers(self) -> None:
        build_reqs = _parse_direct_requirements(ROOT_DIR / "requirements-build.txt")
        headless_reqs = _parse_direct_requirements(ROOT_DIR / "requirements-headless.txt")

        for lock_name, env in _LOCKFILE_ENVS.items():
            lock_path = ROOT_DIR / lock_name
            self.assertTrue(lock_path.is_file(), f"Missing lockfile: {lock_name}")
            locked = _parse_lockfile(lock_path)

            for req in [*build_reqs, *headless_reqs]:
                if req.marker is not None and not req.marker.evaluate(env):
                    continue
                name = canonicalize_name(req.name)
                expected_ver = _pinned_version(req)
                self.assertIn(
                    name,
                    locked,
                    f"{lock_name} is missing required dependency {req.name}=={expected_ver}",
                )
                actual_ver, _ = locked[name]
                self.assertEqual(
                    actual_ver,
                    expected_ver,
                    f"{lock_name} has stale {req.name}=={actual_ver}, expected {expected_ver}",
                )

    def test_all_lockfile_entries_have_sha256_hashes(self) -> None:
        for lock_name in (*_LOCKFILE_ENVS.keys(), "requirements-ci-tools.txt"):
            lock_path = ROOT_DIR / lock_name
            locked = _parse_lockfile(lock_path)
            self.assertGreater(len(locked), 0, f"{lock_name} should not be empty")
            for name, (ver, hashes) in locked.items():
                self.assertGreater(
                    len(hashes),
                    0,
                    f"{lock_name}: package {name}=={ver} is missing --hash=sha256: entries",
                )

    def test_audit_deps_classifies_fixable_and_unfixed_vulns(self) -> None:
        sample = json.dumps(
            {
                "dependencies": [
                    {
                        "name": "pillow",
                        "version": "11.3.0",
                        "vulns": [
                            {"id": "PYSEC-2026-2249", "fix_versions": ["12.1.1"]},
                            {"id": "PYSEC-2026-2249", "fix_versions": ["12.1.1"]},
                            {"id": "CVE-2026-137940", "fix_versions": []},
                        ],
                    },
                    {"name": "certifi", "version": "2026.11.20", "vulns": []},
                ]
            }
        )
        fixable, unfixed = parse_audit_json(sample)
        self.assertEqual([(f.package, f.vuln_id, f.fix_versions) for f in fixable], [("pillow", "PYSEC-2026-2249", ("12.1.1",))])
        self.assertEqual([(u.package, u.vuln_id, u.fix_versions) for u in unfixed], [("pillow", "CVE-2026-137940", ())])


if __name__ == "__main__":
    unittest.main()
