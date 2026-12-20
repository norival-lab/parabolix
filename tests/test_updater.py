"""Unit tests for the GitHub Releases updater module."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import zipfile

import pytest

from parabolix.storage import SettingsStore
from parabolix.updater import (
    is_allowed_download_url,
    is_newer_version,
    is_valid_repo_slug,
    merge_mobiles_for_update,
    parse_release_payload,
    parse_version,
    prepare_and_launch_windows_swap,
    safe_extract_zip,
)


def test_version_parsing_and_comparison() -> None:
    assert parse_version("v1.2.3") == (1, 2, 3)
    assert parse_version("1.2") == (1, 2)
    assert parse_version("V2.0.1-beta.1") == (2, 0, 1)

    assert is_newer_version("v1.0.1", "1.0.0") is True
    assert is_newer_version("v1.2", "1.1.9") is True
    assert is_newer_version("v1.0.0", "1.0.0") is False
    assert is_newer_version("v0.9.9", "1.0.0") is False
    assert is_newer_version("1.0", "1.0.0") is False


def test_repo_slug_and_url_validation() -> None:
    assert is_valid_repo_slug("usuario/parabolix") is True
    assert is_valid_repo_slug("my-org/gb_tool.v2") is True
    assert is_valid_repo_slug("invalid") is False
    assert is_valid_repo_slug("https://github.com/a/b") is False
    assert is_valid_repo_slug("a/b/c") is False

    assert is_allowed_download_url("https://github.com/u/r/releases/download/v1.1.0/Parabolix-win64.zip") is True
    assert is_allowed_download_url("https://objects.githubusercontent.com/abc/file.zip") is True
    assert is_allowed_download_url("http://github.com/u/r/file.zip") is False
    assert is_allowed_download_url("https://evil.example.com/Parabolix.zip") is False
    assert is_allowed_download_url("https://notgithub.com/file.zip") is False


def test_parse_release_payload_selects_best_zip() -> None:
    payload = {
        "tag_name": "v1.2.0",
        "html_url": "https://github.com/u/parabolix/releases/tag/v1.2.0",
        "body": "Notas da versao",
        "assets": [
            {
                "name": "other.zip",
                "browser_download_url": "https://github.com/u/parabolix/releases/download/v1.2.0/other.zip",
                "size": 100,
            },
            {
                "name": "Parabolix-win64.zip",
                "browser_download_url": "https://github.com/u/parabolix/releases/download/v1.2.0/Parabolix-win64.zip",
                "size": 50000,
            },
            {
                "name": "checksums.txt",
                "browser_download_url": "https://github.com/u/parabolix/releases/download/v1.2.0/checksums.txt",
                "size": 50,
            },
        ],
    }
    info = parse_release_payload(payload)
    assert info.tag_name == "v1.2.0"
    assert info.version_str == "1.2.0"
    assert info.asset_name == "Parabolix-win64.zip"
    assert info.asset_size == 50000

    no_zip_info = parse_release_payload({"tag_name": "v1.2.1", "html_url": "https://github.com/u/r", "assets": []})
    assert no_zip_info.download_url == ""


def test_safe_extract_zip_flat_nested_and_zip_slip(tmp_path) -> None:
    # Flat zip
    flat_zip = tmp_path / "flat.zip"
    with zipfile.ZipFile(flat_zip, "w") as zf:
        zf.writestr("Parabolix.exe", b"exe")
        zf.writestr("data/mobiles.json", b"{}")
    root_flat = safe_extract_zip(flat_zip, tmp_path / "out_flat")
    assert (root_flat / "Parabolix.exe").exists()

    # Nested folder zip
    nested_zip = tmp_path / "nested.zip"
    with zipfile.ZipFile(nested_zip, "w") as zf:
        zf.writestr("Parabolix/Parabolix.exe", b"exe")
        zf.writestr("Parabolix/data/mobiles.json", b"{}")
    root_nested = safe_extract_zip(nested_zip, tmp_path / "out_nested")
    assert root_nested.name == "Parabolix"
    assert (root_nested / "Parabolix.exe").exists()

    # Zip Slip attempt must raise
    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escape.txt", b"boom")
    with pytest.raises(RuntimeError, match="inseguro"):
        safe_extract_zip(evil_zip, tmp_path / "out_evil")


def test_merge_mobiles_for_update_preserves_custom_profiles(tmp_path) -> None:
    cur = tmp_path / "cur_mobiles.json"
    inc = tmp_path / "inc_mobiles.json"

    cur.write_text(
        json.dumps(
            {
                "active_profile": "MeuServidor",
                "profiles": {
                    "Clássico": [{"name": "Armor", "gravity": 70.0, "wind_factor": 0.70}],
                    "MeuServidor": [{"name": "Armor", "gravity": 79.5, "wind_factor": 0.85}],
                },
            }
        ),
        encoding="utf-8",
    )
    inc.write_text(
        json.dumps(
            {
                "active_profile": "Clássico",
                "profiles": {
                    "Clássico": [{"name": "Armor", "gravity": 72.69, "wind_factor": 0.75}],
                },
            }
        ),
        encoding="utf-8",
    )

    merge_mobiles_for_update(cur, inc)
    merged = json.loads(inc.read_text(encoding="utf-8"))
    assert merged["active_profile"] == "MeuServidor"
    assert merged["profiles"]["Clássico"][0]["gravity"] == pytest.approx(72.69)
    assert "MeuServidor" in merged["profiles"]
    assert merged["profiles"]["MeuServidor"][0]["gravity"] == pytest.approx(79.5)


def test_settings_store_reads_update_config_fallback(tmp_path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    fresh = SettingsStore(path=data_dir / "settings.json")
    assert fresh.get("github_repo") == "norival-lab/parabolix"

    (data_dir / "settings.json").write_text(json.dumps({"github_repo": ""}), encoding="utf-8")
    (data_dir / "update_config.json").write_text(
        json.dumps({"github_repo": "wardi/parabolix"}), encoding="utf-8"
    )
    cfg = SettingsStore(path=data_dir / "settings.json")
    assert cfg.get("github_repo") == "wardi/parabolix"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only PowerShell swap updater")
def test_windows_swap_script_copies_into_accented_path(tmp_path) -> None:
    app_dir = tmp_path / "Área de Teste" / "Parabolix"
    staged_dir = tmp_path / "staged_pkg" / "Parabolix"
    work_dir = tmp_path / "upd_work"

    (app_dir / "data").mkdir(parents=True)
    (staged_dir / "data").mkdir(parents=True)

    (app_dir / "Parabolix.exe").write_bytes(b"old")
    (app_dir / "data" / "settings.json").write_text(json.dumps({"mobile": "Boomer"}), encoding="utf-8")
    (app_dir / "data" / "mobiles.json").write_text(
        json.dumps(
            {
                "active_profile": "MeuServidor",
                "profiles": {
                    "Clássico": [{"name": "Armor", "gravity": 70.0, "wind_factor": 0.70}],
                    "MeuServidor": [{"name": "Armor", "gravity": 80.0, "wind_factor": 0.85}],
                },
            }
        ),
        encoding="utf-8",
    )

    (staged_dir / "Parabolix.exe").write_bytes(b"new-v103")
    (staged_dir / "data" / "mobiles.json").write_text(
        json.dumps(
            {
                "active_profile": "Clássico",
                "profiles": {
                    "Clássico": [{"name": "Armor", "gravity": 72.69, "wind_factor": 0.75}],
                },
            }
        ),
        encoding="utf-8",
    )

    dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.5)"])
    try:
        prepare_and_launch_windows_swap(
            app_dir,
            staged_dir,
            dummy.pid,
            relaunch=False,
            work_dir=work_dir,
        )
        dummy.wait(timeout=5)
    finally:
        if dummy.poll() is None:
            dummy.kill()

    exe_path = app_dir / "Parabolix.exe"
    deadline = time.time() + 10.0
    while time.time() < deadline:
        if exe_path.read_bytes() == b"new-v103":
            break
        time.sleep(0.2)

    assert exe_path.read_bytes() == b"new-v103"
    saved_settings = json.loads((app_dir / "data" / "settings.json").read_text(encoding="utf-8"))
    assert saved_settings["mobile"] == "Boomer"

    merged = json.loads((app_dir / "data" / "mobiles.json").read_text(encoding="utf-8"))
    assert merged["active_profile"] == "MeuServidor"
    assert merged["profiles"]["Clássico"][0]["gravity"] == pytest.approx(72.69)
    assert merged["profiles"]["MeuServidor"][0]["gravity"] == pytest.approx(80.0)

    log_path = work_dir / "update.log"
    assert log_path.exists()
    assert "Atualizacao finalizada" in log_path.read_text(encoding="utf-8")
