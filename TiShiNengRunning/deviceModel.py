import os


class DeviceModel:
    """设备画像；可通过环境变量覆盖成与账号历史记录一致的机型。"""

    def __init__(self):
        self.brand = os.environ.get("TSN_DEVICE_BRAND", "Xiaomi")
        self.model = os.environ.get("TSN_DEVICE_MODEL", "25042PN24C")
        self.osver = os.environ.get("TSN_OS_VERSION", "16")
        self.a_list = os.environ.get("TSN_ABI_LIST", "arm64-v8a")


deviceModel = DeviceModel()
