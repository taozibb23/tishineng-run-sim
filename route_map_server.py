#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地地图路线服务器。

打开 http://127.0.0.1:8090/route_draw.html 后：
- 搜索/拖动到学校，点击地图描路线；
- 填目标距离与配速，点“保存到项目”；
- 服务会把路线保存为 routes/route_YYYYMMDD_HHMMSS.json 和 routes/latest.json，
  之后在主程序选“轨迹来源 2”，直接回车即可使用最新路线。
"""
from __future__ import annotations

import argparse
import json
import math
import socket
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ROUTES = ROOT / "routes"


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    except OSError:
        ip = ""
    finally:
        s.close()
    if not ip or ip.startswith("127."):
        return None
    return ip


def gpx_text(waypoints, closed):
    out = list(waypoints)
    if closed and len(out) >= 2:
        out.append(out[0])
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<gpx version="1.1" creator="route_draw.html" xmlns="http://www.topografix.com/GPX/1/1">',
             '<trk><name>Drawn Route</name><type>running</type><trkseg>']
    for w in out:
        lines.append(f'<trkpt lat="{w["lat"]:.7f}" lon="{w["lon"]:.7f}"></trkpt>')
    lines.append('</trkseg></trk></gpx>')
    return "\n".join(lines) + "\n"


def validate_payload(data):
    if not isinstance(data, dict):
        raise ValueError("请求内容不是对象")
    raw = data.get("waypoints")
    if not isinstance(raw, list) or len(raw) < 2:
        raise ValueError("至少需要两个路线点")
    pts = []
    for i, item in enumerate(raw):
        try:
            if isinstance(item, dict):
                lat, lon = float(item["lat"]), float(item["lon"])
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                lat, lon = float(item[0]), float(item[1])
            else:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"第 {i + 1} 个路线点格式不对")
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError(f"第 {i + 1} 个路线点经纬度超出范围")
        pts.append({"lat": round(lat, 7), "lon": round(lon, 7)})
    try:
        distance_km = float(data.get("distance_km"))
        pace_sec = float(data.get("pace_sec_per_km"))
    except (TypeError, ValueError):
        raise ValueError("距离或配速格式不对")
    if not (0 < distance_km <= 50):
        raise ValueError("距离需要在 0~50 公里之间")
    if not (60 <= pace_sec <= 3600):
        raise ValueError("配速超出合理范围")
    closed = bool(data.get("closed"))
    pace = str(data.get("pace") or "")
    if not pace:
        m, s = divmod(int(round(pace_sec)), 60)
        pace = f"{m}:{s:02d}"
    drawn = data.get("drawn_length_m")
    try:
        drawn = float(drawn) if drawn is not None else None
    except (TypeError, ValueError):
        drawn = None
    return {
        "waypoints": pts,
        "closed": closed,
        "distance_km": distance_km,
        "pace": pace,
        "pace_sec_per_km": round(pace_sec, 2),
        "drawn_length_m": round(drawn, 1) if drawn is not None else None,
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, fmt, *args):
        return

    def _json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", ""):
            self.send_response(302)
            self.send_header("Location", "/route_draw.html")
            self.end_headers()
            return
        super().do_GET()

    def do_POST(self):
        if self.path.split("?")[0] != "/api/save_route":
            self._json(404, {"ok": False, "error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 5 * 1024 * 1024:
            self._json(400, {"ok": False, "error": "请求体大小不对"})
            return
        try:
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            payload = validate_payload(data)
        except (ValueError, json.JSONDecodeError) as e:
            self._json(400, {"ok": False, "error": str(e)})
            return

        ROUTES.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        base = f"route_{stamp}"
        suffix = 1
        while (ROUTES / f"{base}.json").exists():
            base = f"route_{stamp}_{suffix}"
            suffix += 1
        json_path = ROUTES / f"{base}.json"
        gpx_path = ROUTES / f"{base}.gpx"
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        gpx_path.write_text(gpx_text(payload["waypoints"], payload["closed"]), encoding="utf-8")
        (ROUTES / "latest.json").write_text(json_path.read_text(encoding="utf-8"), encoding="utf-8")
        (ROUTES / "latest.gpx").write_text(gpx_path.read_text(encoding="utf-8"), encoding="utf-8")
        try:
            rel_json = str(json_path.relative_to(ROOT))
            rel_gpx = str(gpx_path.relative_to(ROOT))
        except ValueError:
            rel_json, rel_gpx = str(json_path), str(gpx_path)
        print(f"[saved] {rel_json}  distance={payload['distance_km']}km pace={payload['pace']}/km", flush=True)
        self._json(200, {
            "ok": True, "json": rel_json, "gpx": rel_gpx,
            "latest": "routes/latest.json",
            "distance_km": payload["distance_km"], "pace": payload["pace"],
        })


def main():
    ap = argparse.ArgumentParser(description="本地地图路线服务器")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8090)
    args = ap.parse_args()

    httpd = None
    chosen = args.port
    for p in range(args.port, args.port + 20):
        try:
            httpd = ThreadingHTTPServer((args.host, p), Handler)
            chosen = p
            break
        except OSError:
            continue
    if httpd is None:
        raise SystemExit("端口被占用，换一个 --port 再试")

    print("\n" + "=" * 62)
    print("路线绘制地图已启动，请在浏览器打开：")
    print(f"  http://127.0.0.1:{chosen}/route_draw.html")
    ip = lan_ip() if args.host in ("0.0.0.0", "") else None
    if ip:
        print(f"  http://{ip}:{chosen}/route_draw.html")
    print("画线后点“保存到项目”，会写入 routes/latest.json")
    print("按 Ctrl+C 停止地图服务。")
    print("=" * 62 + "\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
