"""Guard the requirements.txt -> requirements.lock contract.

CI and the Docker image install with `pip install --require-hashes -r
requirements.lock`, so a direct requirement that never made it into the lock is
invisible locally and fails only in those environments. That happened with
Jinja2: it was added to requirements.txt on 2026-07-23 but the lock was last
regenerated on 2026-07-18, so `import server.citizenship_api` raised
ImportError in every lock-installed environment.
"""

import re
from importlib import import_module
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _normalize(name: str) -> str:
    """PEP 503 normalization, minus any extras marker."""
    return re.sub(r"[-_.]+", "-", name.split("[")[0].strip()).lower()


def _direct_requirements() -> set[str]:
    names = set()
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line or line.startswith("-"):
            continue
        names.add(_normalize(re.split(r"[<>=!~;]", line)[0]))
    return names


def _locked_requirements() -> set[str]:
    locked = set()
    for line in (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines():
        match = re.match(r"^([A-Za-z0-9_.-]+)==", line)
        if match:
            locked.add(_normalize(match.group(1)))
    return locked


def test_every_direct_requirement_is_pinned_in_the_lock():
    missing = sorted(_direct_requirements() - _locked_requirements())
    assert not missing, (
        f"requirements.txt declares {missing} with no pin in requirements.lock; "
        "regenerate with `uv pip compile requirements.txt --universal "
        "--python-version 3.11 --generate-hashes -o requirements.lock`"
    )


EXACT_PIN_RE = re.compile(r"^([A-Za-z0-9_.-]+)==([^\s\\;#]+)(?:\s*;[^\\#]*)?(?:\s*\\)?$")
SHA256_HASH_RE = re.compile(r"^--hash=sha256:[0-9a-f]{64}(?:\s*\\)?$")


def _parse_hash_lock(text: str, *, label: str) -> dict[str, set[str]]:
    """Parse a hash-locked pip file line-by-line (EOF-safe, rejects non-exact/unhashed pins)."""
    entries: dict[str, set[str]] = {}
    current_pkg: str | None = None
    current_has_hash = False
    unhashed: list[str] = []
    invalid_lines: list[str] = []

    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        code_part = raw_line.split("#", 1)[0]
        stripped = code_part.strip()
        if not stripped:
            continue
        if raw_line[0] in (" ", "\t"):
            if current_pkg is None or not SHA256_HASH_RE.match(stripped):
                invalid_lines.append(f"{label}:{lineno}: {raw_line.strip()}")
            else:
                current_has_hash = True
            continue
        if current_pkg is not None and not current_has_hash:
            unhashed.append(current_pkg)
        match = EXACT_PIN_RE.match(stripped)
        if not match:
            invalid_lines.append(f"{label}:{lineno}: {raw_line.strip()}")
            current_pkg = None
            current_has_hash = False
            continue
        pkg = _normalize(match.group(1))
        version = match.group(2)
        entries.setdefault(pkg, set()).add(version)
        current_pkg = pkg
        current_has_hash = False

    if current_pkg is not None and not current_has_hash:
        unhashed.append(current_pkg)

    assert not invalid_lines, f"{label} contains non-exact or malformed lines:\n" + "\n".join(invalid_lines)
    assert entries, f"{label} contains no pinned requirements"
    assert not unhashed, f"{label} entries without valid sha256 hashes: {unhashed}"
    return entries


def test_lock_pins_are_exact_and_hashed():
    text = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    _parse_hash_lock(text, label="requirements.lock")


def test_template_rendering_modules_import_under_the_lock():
    """The module whose dependency the lock previously omitted."""
    module = import_module("server.citizenship_api")
    assert hasattr(module, "install_citizenship_routes")
    assert hasattr(module, "navigation_document")


def test_quality_lock_pins_are_exact_and_hashed():
    quality_in = ROOT / "tests" / "requirements-quality.in"
    quality_lock = ROOT / "tests" / "requirements-quality.lock"
    assert quality_in.is_file(), "tests/requirements-quality.in is missing"
    assert quality_lock.is_file(), "tests/requirements-quality.lock is missing"

    direct_pins: dict[str, str] = {}
    bad_in_lines: list[str] = []
    for lineno, raw_line in enumerate(quality_in.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw_line.split("#", 1)[0].strip()
        if not stripped:
            continue
        match = EXACT_PIN_RE.match(stripped)
        if not match:
            bad_in_lines.append(f"tests/requirements-quality.in:{lineno}: {stripped}")
            continue
        direct_pins[_normalize(match.group(1))] = match.group(2)
    assert not bad_in_lines, "tests/requirements-quality.in must contain only exact == pins:\n" + "\n".join(bad_in_lines)
    assert direct_pins, "tests/requirements-quality.in contains no pins"

    locked = _parse_hash_lock(
        quality_lock.read_text(encoding="utf-8"),
        label="tests/requirements-quality.lock",
    )
    mismatches = [
        f"{pkg}=={ver} (locked: {sorted(locked.get(pkg, set()))})"
        for pkg, ver in sorted(direct_pins.items())
        if ver not in locked.get(pkg, set())
    ]
    assert not mismatches, (
        "tests/requirements-quality.lock is out of sync with tests/requirements-quality.in: "
        + ", ".join(mismatches)
    )
