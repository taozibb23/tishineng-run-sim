import json
import os
import subprocess
from pathlib import Path

PROFILE_PATH = Path(__file__).resolve().parent.parent / "device_profile.json"


def _android_prop(name):
    """在 Android/Termux 上读取真实设备属性；其他环境返回 None。"""
    if not (os.environ.get("ANDROID_ROOT") or os.path.exists("/system/build.prop")):
        return None
    try:
        out = subprocess.check_output(["getprop", name], timeout=2, text=True).strip()
        return out or None
    except Exception:
        return None


def _load_profile():
    try:
        with open(PROFILE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class DeviceModel:
    """设备画像，默认 OPPO；取值优先级：环境变量 > 真机属性 > device_profile.json > 默认值。"""

    def __init__(self):
        profile = _load_profile()
        self.brand = (os.environ.get("TSN_DEVICE_BRAND") or _android_prop("ro.product.brand")
                      or str(profile.get("brand") or "") or "OPPO")
        self.model = (os.environ.get("TSN_DEVICE_MODEL") or _android_prop("ro.product.model")
                      or str(profile.get("model") or "") or "PLA110")
        self.osver = (os.environ.get("TSN_OS_VERSION") or _android_prop("ro.build.version.release")
                      or str(profile.get("os_version") or profile.get("osver") or "") or "16")
        self.a_list = (os.environ.get("TSN_ABI_LIST") or _android_prop("ro.product.cpu.abi")
                       or str(profile.get("a_list") or "") or "arm64-v8a")


deviceModel = DeviceModel()
