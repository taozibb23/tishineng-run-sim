import os
import subprocess


def _android_prop(name):
    """在 Android/Termux 上读取真实设备属性；其他环境返回 None。"""
    if not (os.environ.get("ANDROID_ROOT") or os.path.exists("/system/build.prop")):
        return None
    try:
        out = subprocess.check_output(["getprop", name], timeout=2, text=True).strip()
        return out or None
    except Exception:
        return None


class DeviceModel:
    """设备画像，默认按 OPPO 手机；可用环境变量或真机属性覆盖。

    服务端如果会与历史记录比对设备型号，请把 TSN_DEVICE_MODEL 设为手机上
    “设置 -> 关于手机 -> 型号”里的真实值（或 adb shell getprop ro.product.model）。
    """

    def __init__(self):
        self.brand = os.environ.get("TSN_DEVICE_BRAND") or _android_prop("ro.product.brand") or "OPPO"
        self.model = os.environ.get("TSN_DEVICE_MODEL") or _android_prop("ro.product.model") or "OPPO"
        self.osver = os.environ.get("TSN_OS_VERSION") or _android_prop("ro.build.version.release") or "14"
        self.a_list = os.environ.get("TSN_ABI_LIST") or _android_prop("ro.product.cpu.abi") or "arm64-v8a"


deviceModel = DeviceModel()
