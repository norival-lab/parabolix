"""JSON persistence for mobile profiles and overlay settings."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys
from typing import Optional

from parabolix.physics import MobileParams


DEFAULT_PROFILE_NAME = "Clássico"

DEFAULT_MOBILES_DATA: list[dict] = [
    # Mecânico
    {"name": "Aduka", "mobile_class": "Mecânico", "gravity": 63.99, "wind_factor": 0.675, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Armor", "mobile_class": "Mecânico", "gravity": 72.69, "wind_factor": 0.750, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Bigfoot", "mobile_class": "Mecânico", "gravity": 87.10, "wind_factor": 0.876, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Kalsiddon", "mobile_class": "Mecânico", "gravity": 65.12, "wind_factor": 0.661, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Knight", "mobile_class": "Mecânico", "gravity": 66.83, "wind_factor": 0.670, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Nakmachine", "mobile_class": "Mecânico", "gravity": 91.75, "wind_factor": 0.932, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Raonlauncher", "mobile_class": "Mecânico", "gravity": 79.42, "wind_factor": 0.805, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    # Biônico
    {"name": "Boomer", "mobile_class": "Biônico", "gravity": 61.77, "wind_factor": 1.280, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Dragon", "mobile_class": "Biônico", "gravity": 52.24, "wind_factor": 0.584, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Grub", "mobile_class": "Biônico", "gravity": 61.22, "wind_factor": 0.614, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Ice", "mobile_class": "Biônico", "gravity": 61.22, "wind_factor": 0.614, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "J.Frog", "mobile_class": "Biônico", "gravity": 51.73, "wind_factor": 0.547, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Trico", "mobile_class": "Biônico", "gravity": 83.22, "wind_factor": 0.857, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Turtle", "mobile_class": "Biônico", "gravity": 72.69, "wind_factor": 0.750, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    # Escudo
    {"name": "A.sate", "mobile_class": "Escudo", "gravity": 75.71, "wind_factor": 0.786, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "JD", "mobile_class": "Escudo", "gravity": 61.22, "wind_factor": 0.614, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Lightening", "mobile_class": "Escudo", "gravity": 63.99, "wind_factor": 0.722, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
    {"name": "Mage", "mobile_class": "Escudo", "gravity": 69.73, "wind_factor": 0.774, "wind_against_mult": 1.0, "wind_with_mult": 1.0},
]

DEFAULT_MOBILES_BY_NAME: dict[str, MobileParams] = {
    item["name"]: MobileParams.from_dict(item) for item in DEFAULT_MOBILES_DATA
}

CLASS_ORDER = ("Mecânico", "Biônico", "Escudo")

DEFAULT_SETTINGS: dict = {
    "x": None,
    "y": None,
    "mobile": "Armor",
    "direction": 1,
    "distance": 8.0,
    "angle": 40,
    "wind_strength": 1,
    "wind_deg": 180,
    "opacity": 0.94,
    "auto_opacity": True,
    "idle_opacity": 0.55,
    "collapsed": False,
    "include_30_in_matrix": False,
    "github_repo": "norival-lab/parabolix",
    "check_updates_on_start": True,
    "bar_width": None,
    "bar_scale": 1.0,
    "wind_roi": None,
    "wind_auto_read": False,
    "wind_invert_180": False,
}


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


class MobilesStore:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path is not None else get_base_dir() / "data" / "mobiles.json"
        self.active_profile: str = DEFAULT_PROFILE_NAME
        self.profiles: dict[str, list[MobileParams]] = {}
        self.load()

    def _reset_to_defaults(self) -> None:
        self.active_profile = DEFAULT_PROFILE_NAME
        self.profiles = {
            DEFAULT_PROFILE_NAME: [MobileParams.from_dict(deepcopy(item)) for item in DEFAULT_MOBILES_DATA]
        }

    def load(self) -> None:
        if not self.path.exists():
            self._reset_to_defaults()
            self.save()
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            profiles_raw = raw.get("profiles", {})
            parsed: dict[str, list[MobileParams]] = {}
            for pname, plist in profiles_raw.items():
                if isinstance(plist, list) and plist:
                    parsed[str(pname)] = [MobileParams.from_dict(item) for item in plist]
            if not parsed:
                raise ValueError("No profiles found")
            self.profiles = parsed
            active = str(raw.get("active_profile", DEFAULT_PROFILE_NAME))
            self.active_profile = active if active in self.profiles else next(iter(self.profiles))
        except Exception:
            self._reset_to_defaults()
            self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "active_profile": self.active_profile,
            "profiles": {
                pname: [m.to_dict() for m in plist] for pname, plist in self.profiles.items()
            },
        }
        self.path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    def profile_names(self) -> list[str]:
        return list(self.profiles.keys())

    def set_active_profile(self, name: str) -> bool:
        if name in self.profiles:
            self.active_profile = name
            self.save()
            return True
        return False

    def create_profile(self, name: str, clone_from: Optional[str] = None) -> bool:
        clean = name.strip()
        if not clean or clean in self.profiles:
            return False
        source_name = clone_from if clone_from in self.profiles else self.active_profile
        self.profiles[clean] = [
            MobileParams.from_dict(m.to_dict()) for m in self.profiles[source_name]
        ]
        self.active_profile = clean
        self.save()
        return True

    def list_mobiles(self, profile: Optional[str] = None) -> list[MobileParams]:
        pname = profile if profile in self.profiles else self.active_profile
        return self.profiles[pname]

    def get_mobile(self, name: str, profile: Optional[str] = None) -> MobileParams:
        mobiles = self.list_mobiles(profile)
        for m in mobiles:
            if m.name == name:
                return m
        return mobiles[0]

    def update_mobile(self, params: MobileParams, save_now: bool = True) -> None:
        mobiles = self.list_mobiles()
        for idx, m in enumerate(mobiles):
            if m.name == params.name:
                mobiles[idx] = MobileParams.from_dict(params.to_dict())
                break
        else:
            mobiles.append(MobileParams.from_dict(params.to_dict()))
        if save_now:
            self.save()

    def restore_mobile_default(self, name: str) -> Optional[MobileParams]:
        default = DEFAULT_MOBILES_BY_NAME.get(name)
        if default is None:
            return None
        restored = MobileParams.from_dict(default.to_dict())
        self.update_mobile(restored, save_now=True)
        return restored


class SettingsStore:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path is not None else get_base_dir() / "data" / "settings.json"
        self.data: dict = deepcopy(DEFAULT_SETTINGS)
        self.load()

    def _load_bundled_repo_fallback(self) -> str:
        cfg_path = self.path.parent / "update_config.json"
        if not cfg_path.exists():
            return ""
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                return str(raw.get("github_repo", "")).strip()
        except Exception:
            pass
        return ""

    def load(self) -> None:
        if not self.path.exists():
            self.data = deepcopy(DEFAULT_SETTINGS)
        else:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                merged = deepcopy(DEFAULT_SETTINGS)
                if isinstance(raw, dict):
                    for key in DEFAULT_SETTINGS:
                        if key in raw:
                            merged[key] = raw[key]
                self.data = merged
            except Exception:
                self.data = deepcopy(DEFAULT_SETTINGS)
        if not str(self.data.get("github_repo", "")).strip():
            fallback = self._load_bundled_repo_fallback()
            if fallback:
                self.data["github_repo"] = fallback

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")

    def get(self, key: str, default=None):
        return self.data.get(key, default)

    def set(self, key: str, value, save_now: bool = False) -> None:
        self.data[key] = value
        if save_now:
            self.save()
