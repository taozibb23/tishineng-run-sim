#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用本机/局域网浏览器为 face_cache 拍一套 3 张人脸照片。

示例：
  python3 capture_face_cache.py --set 1
  python3 capture_face_cache.py

面向照片库的文件结构：
  face_cache/1/01.jpg  02.jpg  03.jpg
  face_cache/2/01.jpg  02.jpg  03.jpg

也可以不用本脚本，直接用手机/相机拍好三张后按上述文件名放进编号文件夹。
"""
from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "TiShiNengRunning"))

from env_loader import load_env  # noqa: E402
load_env()

from face_cache import discover_sets, face_cache_root  # noqa: E402
from live_face import LiveFaceCapture  # noqa: E402


def pick_new_set_dir(root: Path) -> Path:
    valid_names = {item.name for item in discover_sets(root)}
    number = 1
    while str(number) in valid_names:
        number += 1
    return root / str(number)


def has_any_photo(folder: Path) -> bool:
    if not folder.exists():
        return False
    suffixes = {".jpg", ".jpeg", ".png", ".webp"}
    return any(
        path.is_file() and path.stem in {"01", "02", "03"}
        and (path.suffix == "" or path.suffix.lower() in suffixes)
        for path in folder.iterdir()
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="为 face_cache 拍摄一套 01/02/03 人脸照片")
    ap.add_argument("--set", type=int, default=None, help="照片组编号，例如 1；不填则用下一个空编号")
    ap.add_argument("--force", action="store_true", help="目标文件夹已有照片时覆盖")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--timeout", type=float, default=180.0, help="每张等待拍照的秒数")
    args = ap.parse_args()

    root = face_cache_root()
    root.mkdir(parents=True, exist_ok=True)
    if args.set is None:
        target = pick_new_set_dir(root)
    else:
        if args.set <= 0:
            print("照片组编号必须从 1 开始", file=sys.stderr)
            return 2
        target = root / str(args.set)

    if has_any_photo(target) and not args.force:
        print(f"目标 {target} 已有照片；如需覆盖，请加 --force", file=sys.stderr)
        return 2
    target.mkdir(parents=True, exist_ok=True)

    tmp_dir = Path(tempfile.mkdtemp(prefix="tsn_face_cache_capture_"))
    cap = LiveFaceCapture(out_dir=tmp_dir, host=args.host, port=args.port)
    try:
        cap.start()
        print("请用浏览器打开上面打印的地址；每张会提示拍照，默认 3 秒后自动抓拍。", flush=True)
        for index, label in ((1, "第1张"), (2, "第2张"), (3, "第3张")):
            req_id = cap.request_face(index, due_ms=int(time.time() * 1000) + 3000, label=label)
            print(f"等待拍摄 {label}（{index}/3）...", flush=True)
            captured = Path(cap.wait_for_capture(req_id, timeout=args.timeout))
            target_path = target / f"{index:02d}.jpg"
            shutil.copyfile(captured, target_path)
            print(f"已保存：{target_path}", flush=True)
        print(f"照片组完成：{target}", flush=True)
        print("在 .env 里设置 TSN_FACE_SOURCE=cache 后，下一趟跑步会从照片库抽取一组。", flush=True)
        return 0
    except Exception as exc:
        print(f"拍摄失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        cap.stop()
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
