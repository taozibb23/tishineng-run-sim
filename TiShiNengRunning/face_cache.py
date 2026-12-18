from __future__ import annotations

import json
import os
import random
import time
from dataclasses import dataclass
from pathlib import Path

from env_loader import load_env

load_env()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_DIR = "face_cache"
DEFAULT_STATE_PATH = "routes/face_cache_state.json"
PHOTO_STEMS = ("01", "02", "03")
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


class FaceCacheError(RuntimeError):
    """本地人脸照片库不可用或抽取失败。"""


@dataclass(frozen=True)
class CachedFaceSet:
    """一套照片：文件夹名就是编号，里面必须有 01/02/03 三张。"""

    name: str
    directory: Path
    photos: dict[str, Path]

    def image_path(self, face_type: int) -> Path:
        stem = f"{int(face_type):02d}"
        path = self.photos.get(stem)
        if path is None:
            raise FaceCacheError(f"照片组 {self.name} 缺少 {stem}")
        return path

    def read_image(self, face_type: int) -> bytes:
        path = self.image_path(face_type)
        try:
            return path.read_bytes()
        except OSError as exc:
            raise FaceCacheError(f"读取照片失败：{path}：{exc}") from exc


def _repo_path(value: str | None, default: str) -> Path:
    raw = Path(value or default)
    return raw if raw.is_absolute() else PROJECT_ROOT / raw


def face_cache_root() -> Path:
    return _repo_path(os.environ.get("TSN_FACE_CACHE_DIR"), DEFAULT_CACHE_DIR)


def face_cache_state_path() -> Path:
    return _repo_path(os.environ.get("TSN_FACE_CACHE_STATE"), DEFAULT_STATE_PATH)


def _find_photo(folder: Path, stem: str) -> Path | None:
    candidates = []
    try:
        entries = sorted(folder.iterdir())
    except OSError as exc:
        raise FaceCacheError(f"读取照片文件夹失败：{folder}：{exc}") from exc
    for path in entries:
        if not path.is_file() or path.stem != stem:
            continue
        # 接受 01.jpg / 01.jpeg / 01.png / 01.webp，也接受没有后缀的 01。
        if path.suffix == "" or path.suffix.lower() in IMAGE_SUFFIXES:
            candidates.append(path)
    return candidates[0] if candidates else None


def discover_sets(root: Path | None = None) -> list[CachedFaceSet]:
    """扫描编号文件夹；只有包含完整 01/02/03 的文件夹才算有效的一组。"""
    root = Path(root) if root is not None else face_cache_root()
    if not root.exists():
        return []
    if not root.is_dir():
        raise FaceCacheError(f"人脸照片库路径不是文件夹：{root}")
    found: list[CachedFaceSet] = []
    for folder in root.iterdir():
        if not folder.is_dir() or not folder.name.isdigit():
            continue
        photos: dict[str, Path] = {}
        for stem in PHOTO_STEMS:
            path = _find_photo(folder, stem)
            if path is not None:
                photos[stem] = path
        if len(photos) == len(PHOTO_STEMS):
            found.append(CachedFaceSet(folder.name, folder, photos))
    found.sort(key=lambda item: (int(item.name), item.name))
    return found


class FaceCache:
    """在编号照片组中做不放回随机抽取，并把抽签进度存到本机 routes/。"""

    def __init__(self, root: Path | None = None, state_path: Path | None = None):
        self.root = Path(root) if root is not None else face_cache_root()
        self.state_path = Path(state_path) if state_path is not None else face_cache_state_path()
        self._rng = random.Random()

    def list_sets(self) -> list[CachedFaceSet]:
        return discover_sets(self.root)

    def _load_state(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        return {}

    def _save_state(self, data: dict) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_name(self.state_path.name + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError as exc:
            raise FaceCacheError(f"保存人脸照片抽取进度失败：{self.state_path}：{exc}") from exc

    def choose(self, account_id: int | str) -> CachedFaceSet:
        sets = self.list_sets()
        if not sets:
            raise FaceCacheError(
                f"人脸照片库为空或没有完整照片组：{self.root}；"
                "每个有效文件夹必须有 01、02、03 三张照片"
            )
        by_name = {item.name: item for item in sets}
        names = [item.name for item in sets]
        state = self._load_state()
        root_label = str(self.root)
        if state.get("face_cache") not in (None, root_label):
            state = {}
        state["face_cache"] = root_label
        accounts = state.get("accounts")
        if not isinstance(accounts, dict):
            accounts = {}
            state["accounts"] = accounts
        account_key = str(account_id)
        record = accounts.get(account_key)
        if not isinstance(record, dict):
            record = {}

        used: list[str] = []
        for raw in record.get("used") or []:
            name = str(raw)
            if name in by_name and name not in used:
                used.append(name)
        recent: list[str] = []
        source_recent = record.get("recent") or (record.get("used") or [])
        if not source_recent and record.get("last"):
            source_recent = [record.get("last")]
        for raw in source_recent:
            name = str(raw)
            if name in by_name and name not in recent:
                recent.append(name)
        recent = recent[-5:]
        last = str(record.get("last") or (used[-1] if used else ""))
        # 最近 5 次抽过的也排除；实际窗口不超过“组数-1”，避免小照片库永远无解。
        window = min(5, max(0, len(names) - 1))
        recent_forbidden = set(recent[-window:]) if window else set()

        if len(used) >= len(names):
            used = []
        candidates = [name for name in names if name not in used and name not in recent_forbidden]
        if not candidates:
            # 本轮没有可选时重新开一轮，但仍避开最近抽过的组。
            used = []
            candidates = [name for name in names if name not in recent_forbidden]
        if not candidates:
            candidates = [name for name in names if name != last] or names
            used = []

        choice = self._rng.choice(candidates)
        used.append(choice)
        recent.append(choice)
        record["used"] = used
        record["recent"] = recent[-5:]
        record["last"] = choice
        record["updated"] = int(time.time())
        accounts[account_key] = record
        state["version"] = 1
        self._save_state(state)
        return by_name[choice]


__all__ = ["CachedFaceSet", "FaceCache", "FaceCacheError", "discover_sets", "face_cache_root"]
