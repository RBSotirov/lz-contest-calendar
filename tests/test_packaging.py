"""Static checks of the packaging files: lock files, Dockerfile, compose, licence and ruff config."""

import re
import tomllib
from collections.abc import Iterator
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEV_ONLY = ("pytest", "ruff", "iniconfig", "pluggy")


def _normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirements(path: Path) -> Iterator[tuple[str, str, list[str]]]:
    """Yield (PEP 503 name, version, sha256 hashes) for each pinned requirement of a lock file."""
    text = path.read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    for entry in re.sub(r"\\\s*\n", " ", "\n".join(lines)).splitlines():
        entry = re.sub(r";.*?(?=\s--hash|$)", "", entry).strip()
        if not entry:
            continue
        match = re.match(r"([A-Za-z0-9._-]+)==(\S+)", entry)
        assert match, f"{path.name}: not a pinned requirement: {entry!r}"
        yield _normalise(match[1]), match[2], re.findall(r"--hash=sha256:[0-9a-f]{64}", entry)


def _lock(name: str) -> dict[str, tuple[str, list[str]]]:
    return {pkg: (version, hashes) for pkg, version, hashes in _requirements(ROOT / name)}


def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _dockerfile_stages() -> dict[str, list[str]]:
    stages: dict[str, list[str]] = {}
    current: list[str] | None = None
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    for line in re.sub(r"\\\s*\n", " ", text).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.match(r"FROM\s+\S+\s+AS\s+(\S+)", line, re.IGNORECASE)
        if match:
            current = stages.setdefault(match[1], [])
        elif current is not None:
            current.append(line)
    return stages


def test_runtime_lock_is_pinned_and_hashed() -> None:
    lock = _lock("requirements.txt")
    assert lock
    for pkg, (_version, hashes) in lock.items():
        assert hashes, f"{pkg} has no --hash=sha256"


def test_runtime_lock_covers_project_dependencies() -> None:
    lock = _lock("requirements.txt")
    for dep in _pyproject()["project"]["dependencies"]:
        name = _normalise(re.split(r"[<>=!~\[;\s]", dep, maxsplit=1)[0])
        assert name in lock, f"{name} is not pinned in requirements.txt"


def test_runtime_lock_has_no_dev_tools() -> None:
    lock = _lock("requirements.txt")
    for pkg in DEV_ONLY:
        assert pkg not in lock


def test_dev_lock_matches_runtime_versions() -> None:
    runtime = _lock("requirements.txt")
    dev = _lock("requirements-dev.txt")
    assert "pytest" in dev
    assert "ruff" in dev
    for pkg, (version, _hashes) in runtime.items():
        assert pkg in dev, f"{pkg} missing from requirements-dev.txt"
        assert dev[pkg][0] == version, f"{pkg}: {dev[pkg][0]} in dev lock, {version} in runtime lock"
    for pkg, (_version, hashes) in dev.items():
        assert hashes, f"{pkg} has no --hash=sha256 in requirements-dev.txt"


def test_dockerfile_stages() -> None:
    stages = _dockerfile_stages()
    assert list(stages) == ["base", "test", "runtime"]

    for name in ("base", "runtime"):
        body = "\n".join(stages[name])
        for forbidden in ("requirements-dev.txt", "pytest", "ruff", ".[test]"):
            assert forbidden not in body, f"{forbidden!r} in the {name} stage"

    for name, lines in stages.items():
        for line in lines:
            if "pip install" in line:
                assert "--require-hashes" in line, f"{name}: {line}"
                assert re.search(r"-r requirements[\w-]*\.txt", line), f"{name}: {line}"

    base = stages["base"]
    for copy in ("COPY src/ /app/src/", "COPY templates/ /app/templates/", "COPY i18n/ /app/i18n/"):
        assert copy in base
    for line in base:
        if line.startswith("COPY "):
            assert len(line.split()) == 3, f"multi-source COPY in base: {line}"
            assert not line.startswith("COPY . "), line

    assert any("-r requirements-dev.txt" in line for line in stages["test"])

    runtime = stages["runtime"]
    assert any(line.startswith("HEALTHCHECK") for line in runtime)
    assert "USER app" in runtime

    cmd = next(line for line in stages["test"] if line.startswith("CMD"))
    assert "pytest" in cmd


def test_compose_services() -> None:
    services = yaml.safe_load((ROOT / "compose.yml").read_text(encoding="utf-8"))["services"]
    assert services["lzcc"]["build"]["target"] == "runtime"
    assert services["lzcc-test"]["build"]["target"] == "test"
    assert services["lzcc-test"]["profiles"] == ["test"]
    assert services["lzcc-test"]["network_mode"] == "none"


def test_license_is_mit() -> None:
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert text.splitlines()[0] == "MIT License"
    assert "Copyright (c) 2026 Radoslav Sotirov, LZ3RBS" in text


def test_ruff_is_configured() -> None:
    config = _pyproject()
    ruff = config["tool"]["ruff"]
    assert ruff["target-version"] == "py312"
    assert ruff["lint"]["select"]
    project = config["project"]
    assert not any(
        _normalise(re.split(r"[<>=!~\[;\s]", dep, maxsplit=1)[0]) == "ruff" for dep in project["dependencies"]
    )
    assert project["optional-dependencies"]["lint"] == ["ruff"]
    assert project["license"] == "MIT"
