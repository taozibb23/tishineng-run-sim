#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成模拟跑步 GPX（调用 realistic_track，不再使用旧锯齿路线模型）。

示例:
  python3 simulate_run.py --distance 3 --pace 6:00 --start 2026-12-16T07:00:00 --out run.gpx
  python3 simulate_run.py --lat 31.2304 --lon 121.4737 --distance 5 --pace 5:30 --out 5k.gpx
"""
import argparse
import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "TiShiNengRunning"))
sys.path.insert(0, str(ROOT))

from env_loader import load_env  # noqa: E402
load_env()

from realistic_track import generate_auto_route, generate_run  # noqa: E402
from tsn_path_sim import parse_pace, parse_start, write_gpx  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lat", type=float, default=39.9042)
    ap.add_argument("--lon", type=float, default=116.4074)
    ap.add_argument("--distance", type=float, default=3.0)
    ap.add_argument("--pace", default="6:00")
    ap.add_argument("--start", default=None)
    ap.add_argument("--out", default="run.gpx")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--hr", action="store_true", help="兼容旧参数；GPX 中不含心率扩展")
    a = ap.parse_args()

    route, closed = generate_auto_route(a.lat, a.lon, a.distance * 1000, seed=a.seed)
    start_ms = parse_start(a.start)
    res = generate_run(route, closed, a.distance * 1000, start_ms, parse_pace(a.pace), True, seed=a.seed)
    payload = {"geoData": res["geoData"], "stepList": res["stepList"], "sumDistance": res["sumDistance"],
               "isPublic": True}
    write_gpx(payload, a.out)
    print(f"OK {a.out}: 距离 {res['sumDistance']/1000:.3f} km | 用时 {res['durationSec']/60:.2f} min | "
          f"配速 {res['paceMinPerKm']:.2f} min/km | 点数 {len(res['geoData'])}")


if __name__ == "__main__":
    main()
