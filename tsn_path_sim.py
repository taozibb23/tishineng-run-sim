#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 TiShiNeng 兼容的跑步轨迹 JSON。

轨迹来源二选一，均不复用真实历史记录：
  1) --gpx 鼠标绘制/导出的 GPX（推荐先打开 route_draw.html 画线）
  2) 不给 --gpx 时，按 --lat/--lon 自动生成闭合环路

示例：
  python3 tsn_path_sim.py --gpx route.gpx --distance 3 --pace 6:00 --out run.json
  python3 tsn_path_sim.py --lat 31.2304 --lon 121.4737 --distance 5 --pace 5:30 --out run5k.json
"""
import argparse
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "TiShiNengRunning"))

from env_loader import load_env  # noqa: E402
load_env()

from realistic_track import (  # noqa: E402
    generate_auto_route, generate_run, load_route_file, load_route_meta,
)


def parse_pace(s):
    if isinstance(s, (int, float)):
        return float(s) * 60.0
    if ":" in s:
        m, sec = s.split(":", 1)
        return int(m) * 60 + float(sec)
    return float(s) * 60.0


def parse_start(s):
    if not s:
        dt = datetime.datetime.now().replace(microsecond=0)
        return int(dt.timestamp() * 1000)
    dt = datetime.datetime.fromisoformat(s)
    return int(dt.timestamp() * 1000)


def write_gpx(payload, filename):
    pts = payload["geoData"]
    pub = payload["isPublic"]
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<gpx version="1.1" creator="tsn_path_sim.py" xmlns="http://www.topografix.com/GPX/1/1">',
             '<trk><name>Generated Run</name><type>running</type><trkseg>']
    for p in pts:
        if pub:
            lat, lon, ts = p["a"], p["o"], p["t"]
        else:
            lat, lon, ts = p["latitude"], p["longitude"], p["time"]
        t = datetime.datetime.fromtimestamp(ts / 1000, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        lines.append(f'<trkpt lat="{lat}" lon="{lon}"><time>{t}</time></trkpt>')
    lines.append("</trkseg></trk></gpx>")
    Path(filename).write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gpx", default=None, help="鼠标绘制导出的 GPX 或 JSON 路线")
    ap.add_argument("--lat", type=float, default=39.9042)
    ap.add_argument("--lon", type=float, default=116.4074)
    ap.add_argument("--distance", type=float, default=None, help="公里；JSON 路线可自动读取")
    ap.add_argument("--pace", default=None, help="目标平均配速 分:秒/km；JSON 路线可自动读取")
    ap.add_argument("--start", default=None, help="ISO 开始时间，默认当前时间")
    ap.add_argument("--start-ms", type=int, default=None)
    ap.add_argument("--private", action="store_true", help="输出私版字段")
    ap.add_argument("--closed", action="store_true", help="强制按闭合环路循环")
    ap.add_argument("--open", dest="force_open", action="store_true", help="强制按开放路线折返")
    ap.add_argument("--out", default="tsn_run.json")
    ap.add_argument("--gpx-out", default=None, help="同时导出 GPX")
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args()

    start_ms = a.start_ms if a.start_ms is not None else parse_start(a.start)
    route_meta = {}
    if a.gpx:
        route, closed = load_route_file(a.gpx)
        route_meta = load_route_meta(a.gpx)
        if a.closed:
            closed = True
        if a.force_open:
            closed = False
    else:
        route, closed = generate_auto_route(a.lat, a.lon,
                                            (a.distance if a.distance is not None else 3.0) * 1000,
                                            seed=a.seed)
    distance_km = a.distance if a.distance is not None else float(route_meta.get('distance_km', 3.0))
    if a.pace is not None:
        pace_s = parse_pace(a.pace)
    elif route_meta.get('pace_sec_per_km') is not None:
        pace_s = float(route_meta['pace_sec_per_km'])
    else:
        pace_s = parse_pace('6:00')

    res = generate_run(route, closed, distance_km * 1000, start_ms, pace_s,
                       is_public=not a.private, seed=a.seed)
    payload = {
        "geoData": res["geoData"],
        "stepList": res["stepList"],
        "sumDistance": res["sumDistance"],
        "isPublic": res["isPublic"],
        "requestedDistance": res["requestedDistance"],
        "pathDistance": res["pathDistance"],
        "durationSec": res["durationSec"],
        "avgSpeedKmh": res["avgSpeedKmh"],
        "paceMinPerKm": res["paceMinPerKm"],
        "startPoint": res["startPoint"],
        "endPoint": res["endPoint"],
        "routeMode": "gpx" if a.gpx else "auto",
        "closed": closed,
    }
    Path(a.out).write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if a.gpx_out:
        write_gpx(payload, a.gpx_out)
    print(f"OK {a.out}: 折线距离 {res['sumDistance']/1000:.3f} km | 用时 {res['durationSec']/60:.2f} min | "
          f"配速 {res['paceMinPerKm']:.2f} min/km | 步数 {sum(res['stepList'])} | "
          f"点数 {len(res['geoData'])}")


if __name__ == "__main__":
    main()
