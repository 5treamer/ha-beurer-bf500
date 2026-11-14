"""The installer add-on: its copy of the integration, its version, and what run.sh does."""

import filecmp
import json
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "custom_components" / "beurer_bf500"
ADDON = ROOT / "beurer_bf500_installer"
RUN = ADDON / "run.sh"


def _files(d: Path) -> set[str]:
    return {
        str(p.relative_to(d))
        for p in d.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }


def test_addon_carries_exactly_the_integration():
    copy = ADDON / "beurer_bf500"
    assert _files(SRC) == _files(copy), "run: python3 scripts/sync_addon.py"
    for name in _files(SRC):
        assert filecmp.cmp(SRC / name, copy / name, shallow=False), f"{name} differs: run scripts/sync_addon.py"


def test_addon_version_follows_the_integration():
    manifest = json.loads((SRC / "manifest.json").read_text())
    config = (ADDON / "config.yaml").read_text()
    m = re.search(r'^version:\s*"([^"]+)"', config, re.M)
    assert m and m.group(1) == manifest["version"]


def test_addon_only_maps_the_config_folder():
    config = (ADDON / "config.yaml").read_text()
    maps = re.findall(r"^\s+-\s+(\S+)\s*$", config.split("map:", 1)[1], re.M)
    assert maps == ["homeassistant_config:rw"]
    for forbidden in ("host_network", "hassio_api", "homeassistant_api", "privileged", "full_access"):
        assert forbidden not in config


def _run(src: Path, target: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["sh", str(RUN)], env={"SRC": str(src), "TARGET": str(target), "PATH": "/usr/bin:/bin"},
        capture_output=True, text=True,
    )


def _config_dir(tmp_path: Path) -> Path:
    cfg = tmp_path / "config"
    (cfg / "custom_components" / "other_integration").mkdir(parents=True)
    (cfg / "custom_components" / "other_integration" / "keep.py").write_text("x")
    (cfg / "configuration.yaml").write_text("default_config:\n")
    return cfg


def test_fresh_install_update_and_noop(tmp_path):
    cfg = _config_dir(tmp_path)
    dest = cfg / "custom_components" / "beurer_bf500"

    r = _run(SRC, cfg)
    assert r.returncode == 0, r.stderr
    assert "installed" in r.stdout
    assert _files(dest) == _files(SRC)

    r = _run(SRC, cfg)
    assert r.returncode == 0 and "Nothing to do" in r.stdout

    # An older version with a file that no longer exists gets replaced entirely.
    (dest / "manifest.json").write_text('{"version": "0.0.9"}')
    (dest / "stale.py").write_text("old")
    r = _run(SRC, cfg)
    assert r.returncode == 0, r.stderr
    version = json.loads((SRC / "manifest.json").read_text())["version"]
    assert f"0.0.9 -> {version}" in r.stdout
    assert not (dest / "stale.py").exists()
    assert _files(dest) == _files(SRC)

    # Nothing else in custom_components is touched, no temp folders stay behind.
    assert (cfg / "custom_components" / "other_integration" / "keep.py").read_text() == "x"
    assert sorted(p.name for p in (cfg / "custom_components").iterdir()) == ["beurer_bf500", "other_integration"]


def test_refuses_a_folder_that_is_not_the_ha_config(tmp_path):
    target = tmp_path / "nothing"
    target.mkdir()
    r = _run(SRC, target)
    assert r.returncode == 1
    assert not (target / "custom_components").exists()


def test_refuses_without_integration(tmp_path):
    cfg = _config_dir(tmp_path)
    empty = tmp_path / "empty"
    empty.mkdir()
    r = _run(empty, cfg)
    assert r.returncode == 1
    assert not (cfg / "custom_components" / "beurer_bf500").exists()
