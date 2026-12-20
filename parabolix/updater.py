"""GitHub Releases auto-updater for Parabolix (stdlib only)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen
import zipfile

from PySide6.QtCore import QThread, Signal


DEFAULT_GITHUB_REPO = "norival-lab/parabolix"
REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
ALLOWED_DOWNLOAD_HOSTS = ("github.com", "githubusercontent.com")


@dataclass(slots=True)
class ReleaseInfo:
    tag_name: str
    version_str: str
    html_url: str
    notes: str
    asset_name: str
    download_url: str
    asset_size: int = 0


def is_valid_repo_slug(repo: str) -> bool:
    return bool(REPO_SLUG_RE.match(repo.strip()))


def parse_version(tag: str) -> tuple[int, ...]:
    cleaned = tag.strip().lstrip("vV").split("-", 1)[0].split("+", 1)[0]
    parts: list[int] = []
    for piece in cleaned.split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) if parts else (0,)


def is_newer_version(latest_tag: str, current_version: str) -> bool:
    latest = parse_version(latest_tag)
    current = parse_version(current_version)
    length = max(len(latest), len(current))
    latest_padded = latest + (0,) * (length - len(latest))
    current_padded = current + (0,) * (length - len(current))
    return latest_padded > current_padded


def is_allowed_download_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").lower()
    return any(host == allowed or host.endswith(f".{allowed}") for allowed in ALLOWED_DOWNLOAD_HOSTS)


def parse_release_payload(payload: dict) -> ReleaseInfo:
    tag_name = str(payload.get("tag_name", "")).strip()
    if not tag_name:
        raise RuntimeError("A release do GitHub não possui tag de versão válida.")
    version_str = tag_name.lstrip("vV")
    html_url = str(payload.get("html_url", "")).strip()
    notes = str(payload.get("body", "") or "").strip()

    assets = payload.get("assets") or []
    zip_assets = [
        a for a in assets
        if isinstance(a, dict)
        and str(a.get("name", "")).lower().endswith(".zip")
        and a.get("browser_download_url")
    ]
    chosen: Optional[dict] = None
    for a in zip_assets:
        lname = str(a.get("name", "")).lower()
        if "win64" in lname or "parabolix" in lname:
            chosen = a
            break
    if chosen is None and zip_assets:
        chosen = zip_assets[0]

    return ReleaseInfo(
        tag_name=tag_name,
        version_str=version_str,
        html_url=html_url,
        notes=notes,
        asset_name=str(chosen.get("name", "")) if chosen else "",
        download_url=str(chosen.get("browser_download_url", "")) if chosen else "",
        asset_size=int(chosen.get("size", 0) or 0) if chosen else 0,
    )


def fetch_latest_release(repo: str, current_version: str, timeout: int = 15) -> ReleaseInfo:
    slug = repo.strip()
    if not is_valid_repo_slug(slug):
        raise RuntimeError("Formato inválido. Use usuario/repositorio (ex: meuuser/parabolix).")

    api_url = f"https://api.github.com/repos/{slug}/releases/latest"
    req = Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"Parabolix/{current_version}",
        },
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            payload = json.loads(raw)
    except HTTPError as exc:
        if exc.code == 404:
            raise RuntimeError("Repositório ou release publicada não encontrados no GitHub.") from exc
        if exc.code == 403:
            raise RuntimeError("Acesso bloqueado (limite da API do GitHub ou repositório privado).") from exc
        raise RuntimeError(f"Erro do GitHub (HTTP {exc.code}) ao buscar atualização.") from exc
    except URLError as exc:
        raise RuntimeError(f"Sem conexão com o GitHub: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError("Resposta inválida recebida da API do GitHub.") from exc

    return parse_release_payload(payload)


def download_file(
    url: str,
    dest: Path,
    on_progress: Optional[Callable[[int, int], None]] = None,
    timeout: int = 30,
) -> Path:
    if not is_allowed_download_url(url):
        raise RuntimeError("URL de download não permitida (aceito apenas HTTPS do GitHub).")

    dest.parent.mkdir(parents=True, exist_ok=True)
    req = Request(url, headers={"User-Agent": "Parabolix-Updater"})
    try:
        with urlopen(req, timeout=timeout) as resp:
            final_url = resp.geturl()
            if final_url and not is_allowed_download_url(final_url):
                raise RuntimeError("Redirecionamento de download não permitido (aceito apenas HTTPS do GitHub).")
            total = int(resp.headers.get("Content-Length", "0") or 0)
            downloaded = 0
            with dest.open("wb") as fh:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total)
    except URLError as exc:
        raise RuntimeError(f"Falha ao baixar atualização: {exc.reason}") from exc
    return dest


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> Path:
    """Safely extract zip guarding against Zip Slip, returning the app root directory."""
    if dest_dir.exists():
        shutil.rmtree(dest_dir, ignore_errors=True)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()

    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            member_path = (dest_resolved / info.filename).resolve()
            if member_path != dest_resolved and dest_resolved not in member_path.parents:
                raise RuntimeError(f"Arquivo compactado inválido (caminho inseguro): {info.filename}")
        zf.extractall(dest_resolved)

    # Support either flat root (Parabolix.exe inside dest_dir) or single nested folder
    if (dest_resolved / "Parabolix.exe").exists():
        return dest_resolved
    subdirs = [p for p in dest_resolved.iterdir() if p.is_dir()]
    if len(subdirs) == 1 and (subdirs[0] / "Parabolix.exe").exists():
        return subdirs[0]
    for p in dest_resolved.rglob("Parabolix.exe"):
        return p.parent
    return dest_resolved


def merge_mobiles_for_update(current_mobiles_path: Path, incoming_mobiles_path: Path) -> None:
    """Update 'Clássico' defaults while keeping user-created custom profiles and active_profile."""
    if not current_mobiles_path.exists():
        return
    if not incoming_mobiles_path.exists():
        incoming_mobiles_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(current_mobiles_path, incoming_mobiles_path)
        return

    try:
        current_data = json.loads(current_mobiles_path.read_text(encoding="utf-8"))
        incoming_data = json.loads(incoming_mobiles_path.read_text(encoding="utf-8"))
        current_profiles = current_data.get("profiles", {})
        incoming_profiles = incoming_data.get("profiles", {})
        if not isinstance(current_profiles, dict) or not isinstance(incoming_profiles, dict):
            return

        merged_profiles = dict(incoming_profiles)
        for pname, plist in current_profiles.items():
            # Preserve custom profiles created by the user; refresh 'Clássico' from incoming release
            if pname != "Clássico" and pname not in merged_profiles:
                merged_profiles[pname] = plist

        active = str(current_data.get("active_profile", incoming_data.get("active_profile", "Clássico")))
        if active not in merged_profiles:
            active = next(iter(merged_profiles), "Clássico")

        merged = {
            "active_profile": active,
            "profiles": merged_profiles,
        }
        incoming_mobiles_path.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        # Keep incoming defaults if current file is malformed
        pass


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def prepare_and_launch_windows_swap(
    app_dir: Path,
    staged_dir: Path,
    current_pid: int,
    relaunch: bool = True,
    work_dir: Optional[Path] = None,
) -> Path:
    """Preserve user data and launch a hidden PowerShell updater that swaps files and relaunches."""
    cur_data = app_dir / "data"
    staged_data = staged_dir / "data"
    staged_data.mkdir(parents=True, exist_ok=True)

    cur_settings = cur_data / "settings.json"
    if cur_settings.exists():
        shutil.copy2(cur_settings, staged_data / "settings.json")

    cur_update_cfg = cur_data / "update_config.json"
    if cur_update_cfg.exists() and not (staged_data / "update_config.json").exists():
        shutil.copy2(cur_update_cfg, staged_data / "update_config.json")

    cur_templates = cur_data / "wind_templates.json"
    if cur_templates.exists():
        shutil.copy2(cur_templates, staged_data / "wind_templates.json")

    merge_mobiles_for_update(cur_data / "mobiles.json", staged_data / "mobiles.json")

    update_root = Path(work_dir) if work_dir is not None else (Path(tempfile.gettempdir()) / "parabolix_update")
    update_root.mkdir(parents=True, exist_ok=True)
    ps1_path = update_root / "apply_update.ps1"

    app_str = _ps_quote(str(app_dir.resolve()))
    staged_str = _ps_quote(str(staged_dir.resolve()))
    exe_str = _ps_quote(str((app_dir / "Parabolix.exe").resolve()))
    relaunch_lit = "$true" if relaunch else "$false"

    ps1_content = f"""$ErrorActionPreference = "Stop"
$OldPid = {int(current_pid)}
$StagedDir = {staged_str}
$AppDir = {app_str}
$ExePath = {exe_str}
$Relaunch = {relaunch_lit}
$LogPath = Join-Path $PSScriptRoot "update.log"

function Write-Log([string]$Msg) {{
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path $LogPath -Value "[$ts] $Msg" -Encoding UTF8
}}

try {{
    Write-Log "Iniciando atualizacao. PID=$OldPid AppDir=$AppDir StagedDir=$StagedDir"
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $deadline) {{
        $proc = Get-Process -Id $OldPid -ErrorAction SilentlyContinue
        if (-not $proc) {{ break }}
        Start-Sleep -Milliseconds 400
    }}
    Start-Sleep -Milliseconds 300

    $stagedResolved = (Resolve-Path -LiteralPath $StagedDir).Path
    $items = Get-ChildItem -LiteralPath $stagedResolved -Recurse -Force
    foreach ($item in $items) {{
        $rel = $item.FullName.Substring($stagedResolved.Length).TrimStart('\\', '/')
        $destPath = Join-Path $AppDir $rel
        if ($item.PSIsContainer) {{
            if (-not (Test-Path -LiteralPath $destPath)) {{
                New-Item -ItemType Directory -LiteralPath $destPath -Force | Out-Null
            }}
        }} else {{
            $destParent = Split-Path -Parent $destPath
            if (-not (Test-Path -LiteralPath $destParent)) {{
                New-Item -ItemType Directory -LiteralPath $destParent -Force | Out-Null
            }}
            $copied = $false
            for ($attempt = 1; $attempt -le 6; $attempt++) {{
                try {{
                    Copy-Item -LiteralPath $item.FullName -Destination $destPath -Force
                    $copied = $true
                    break
                }} catch {{
                    Start-Sleep -Milliseconds 400
                }}
            }}
            if (-not $copied) {{
                throw "Falha ao copiar: $rel"
            }}
        }}
    }}

    Write-Log "Copia concluida com sucesso."
    if ($Relaunch -and (Test-Path -LiteralPath $ExePath)) {{
        Write-Log "Reabrindo $ExePath"
        Start-Process -FilePath $ExePath -WorkingDirectory $AppDir
    }}
    Write-Log "Atualizacao finalizada."
}} catch {{
    Write-Log "ERRO: $($_.Exception.Message)"
    exit 1
}}
"""
    # UTF-8 with BOM so Windows PowerShell 5.1 preserves Portuguese accented paths
    ps1_path.write_text(ps1_content, encoding="utf-8-sig")

    creation_flags = 0
    if sys.platform == "win32":
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    subprocess.Popen(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(ps1_path),
        ],
        creationflags=creation_flags,
        close_fds=True,
    )
    return ps1_path


def update_from_git_source(repo_dir: Path) -> tuple[bool, str]:
    """Run git pull --ff-only when running Parabolix directly from a cloned repo."""
    if not (repo_dir / ".git").exists():
        return False, "Pasta não é um repositório Git."
    try:
        proc = subprocess.run(
            ["git", "pull", "--ff-only"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            timeout=30,
        )
    except FileNotFoundError:
        return False, "Git não encontrado no PATH."
    except subprocess.TimeoutExpired:
        return False, "Tempo esgotado ao executar git pull."

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return False, f"Falha no git pull: {detail[:180]}"
    output = (proc.stdout or "").strip()
    if "Already up to date" in output or "already up to date" in output.lower():
        return True, "Código-fonte já está atualizado."
    return True, "Código atualizado via git pull! Reinicie o Parabolix."


class UpdateCheckWorker(QThread):
    checked = Signal(object, bool, str)  # (ReleaseInfo | None, is_newer, message)
    failed = Signal(str)

    def __init__(self, repo: str, current_version: str, parent=None) -> None:
        super().__init__(parent)
        self.repo = repo
        self.current_version = current_version

    def run(self) -> None:
        try:
            info = fetch_latest_release(self.repo, self.current_version)
            newer = is_newer_version(info.tag_name, self.current_version)
            if newer:
                msg = f"Nova versão {info.tag_name} disponível!"
            else:
                msg = f"Você já está na última versão (v{self.current_version.lstrip('vV')})."
            self.checked.emit(info, newer, msg)
        except Exception as exc:
            self.failed.emit(str(exc))


class UpdateDownloadWorker(QThread):
    progress = Signal(int)
    ready_to_restart = Signal(str)  # mode: "frozen" | "source" | "browser"
    failed = Signal(str)

    def __init__(self, release: ReleaseInfo, app_dir: Path, parent=None) -> None:
        super().__init__(parent)
        self.release = release
        self.app_dir = app_dir

    def run(self) -> None:
        try:
            if not getattr(sys, "frozen", False):
                ok, msg = update_from_git_source(self.app_dir)
                if ok:
                    self.progress.emit(100)
                    self.ready_to_restart.emit(f"source:{msg}")
                    return
                if self.release.html_url:
                    self.ready_to_restart.emit(f"browser:{self.release.html_url}")
                    return
                self.failed.emit(msg)
                return

            if not self.release.download_url:
                if self.release.html_url:
                    self.ready_to_restart.emit(f"browser:{self.release.html_url}")
                    return
                raise RuntimeError("A release não contém um arquivo .zip para download.")

            temp_root = Path(tempfile.gettempdir()) / "parabolix_update"
            zip_path = temp_root / (self.release.asset_name or "Parabolix-win64.zip")
            extract_dir = temp_root / "staged"

            def _report(downloaded: int, total: int) -> None:
                if total > 0:
                    pct = int(max(0, min(100, round((downloaded / total) * 100))))
                    self.progress.emit(pct)

            download_file(self.release.download_url, zip_path, on_progress=_report)
            self.progress.emit(100)
            app_root = safe_extract_zip(zip_path, extract_dir)
            prepare_and_launch_windows_swap(self.app_dir, app_root, os.getpid())
            self.ready_to_restart.emit("frozen:Reiniciando para aplicar atualização...")
        except Exception as exc:
            self.failed.emit(str(exc))
