#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地地图路线服务器。

打开 http://127.0.0.1:8090/route_draw.html 后：
- 搜索/拖动到学校，点击地图描路线；
- 填目标距离与配速，点“保存到项目”；
- 服务会把路线保存为 routes/route_YYYYMMDD_HHMMSS.json 和 routes/latest.json；
  主程序“开始跑步”会自动打开本页并等待保存，保存后自动继续。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import socket
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ROUTES = ROOT / "routes"
sys.path.insert(0, str(ROOT / "TiShiNengRunning"))

from env_loader import load_env  # noqa: E402
load_env()

from checkpoint_utils import extract_setting_points, normalize_checkpoints  # noqa: E402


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


def validate_live_payload(data):
    """实时画线模式的路线快照，允许暂时只有 0/1 个点。"""
    if not isinstance(data, dict):
        raise ValueError("请求内容不是对象")
    raw = data.get("waypoints")
    if not isinstance(raw, list) or len(raw) > 5000:
        raise ValueError("waypoints 格式不对")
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
        account_id = int(data.get("account_id"))
        run_type = int(data.get("run_type", 3))
        distance_km = float(data.get("distance_km"))
        pace_sec = float(data.get("pace_sec_per_km"))
    except (TypeError, ValueError):
        raise ValueError("账号、跑步类型、距离或配速格式不对")
    if not (0 < distance_km <= 50):
        raise ValueError("距离需要在 0~50 公里之间")
    if not (60 <= pace_sec <= 3600):
        raise ValueError("配速超出合理范围")
    return {
        "account_id": account_id,
        "run_type": run_type,
        "waypoints": pts,
        "closed": False,
        "distance_km": distance_km,
        "pace_sec_per_km": round(pace_sec, 2),
        "pace": str(data.get("pace") or ""),
        "coord_sys": "gcj02",
    }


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
        "coord_sys": str(data.get("coord_sys") or "gcj02").lower(),
    }



async def _accounts_async():
    try:
        from database import get_db
        from models import TsnAccount_Model
        from sqlalchemy import select
        from sqlalchemy.orm import selectinload
        rows = []
        async for db in get_db():
            result = await db.execute(
                select(TsnAccount_Model).options(selectinload(TsnAccount_Model.school))
            )
            for a in result.scalars().all():
                rows.append({
                    "id": a.id,
                    "username": a.username,
                    "school": a.school.school_name if a.school else "未知学校",
                    "sys_type": a.school.sys_type if a.school else None,
                })
        return rows, None
    except Exception as e:
        msg = str(e)
        if "no such table" in msg.lower():
            msg = "还没有授权账号：先在终端 ./start.sh → 1 更新学校列表 → 2 授权账号，然后点刷新账号。"
        else:
            msg = f"读取账号失败（先确认已在终端授权账号）：{msg}"
        return [], msg


async def _checkpoints_async(account_id, run_type, latitude, longitude):
    from database import get_db
    from services.tsnAccount.tsnAccountDao import getTsnAccountByid
    from tsnClient import getTsnClientById

    async for db in get_db():
        account = await getTsnAccountByid(account_id, db)
        if account is None:
            raise ValueError("账号不存在，请先在终端完成授权")
        client = await getTsnClientById(account_id, db)
        if client.isPublic():
            run_type_map = {1: 2, 2: 1, 3: 0}  # 晨跑/阳光/自由 -> 公版 runType
            setting = await client.getExerciseSetting(run_type_map.get(int(run_type), 0), longitude, latitude)
        else:
            setting = await client.getSportSetting(int(run_type))
        # 地图预览时拿到的这份 setting 保存下来，主程序开跑时复用它，
        # 避免开跑时再次 getSetting 得到另一组随机打卡点。
        if isinstance(setting, dict):
            try:
                prepared = {
                    'timestamp': int(time.time() * 1000),
                    'account_id': int(account_id),
                    'run_type': int(run_type),
                    'public': bool(client.isPublic()),
                    'setting': setting,
                }
                ROUTES.mkdir(parents=True, exist_ok=True)
                tmp = ROUTES / 'prepared_setting.json.tmp'
                tmp.write_text(json.dumps(prepared, ensure_ascii=False), encoding='utf-8')
                os.replace(str(tmp), str(ROUTES / 'prepared_setting.json'))
            except OSError as e:
                print(f'[prepared-setting] 保存失败: {e}', flush=True)
        campus_id = None
        campus_list = setting.get("campusList") if isinstance(setting, dict) else None
        if isinstance(campus_list, list) and campus_list:
            try:
                user_info = await client.getLoginUserInfo()
                campus_id = user_info.get("campusId")
            except Exception:
                campus_id = None
        points, chosen_campus = extract_setting_points(setting, campus_id)
        meta = {}
        if isinstance(setting, dict):
            for key in ("totalRange", "identify", "geofence"):
                if key in setting:
                    meta[key] = setting[key]
        return {
            "points": points,
            "campus_id": chosen_campus,
            "totalRange": meta.get("totalRange"),
            "identify": meta.get("identify"),
            "setting_keys": sorted(setting.keys()) if isinstance(setting, dict) else [],
        }


def _active_run_checkpoints(account_id, run_type):
    """正在跑步时禁止重新 getSetting；返回当前这次跑步的打卡点。"""
    live_path = ROUTES / "live_run.json"
    if not live_path.exists():
        return None
    try:
        live = json.loads(live_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if live.get("status") != "running":
        return None
    try:
        if abs(time.time() * 1000 - int(live.get("timestamp", 0))) > 180000:
            return None
        if int(live.get("account_id", -1)) != int(account_id):
            return None
        if int(live.get("run_type", -1)) != int(run_type):
            return None
    except (TypeError, ValueError):
        return None
    points = []
    cp_path = ROUTES / "live_checkpoints.json"
    if cp_path.exists():
        try:
            cp_data = json.loads(cp_path.read_text(encoding="utf-8"))
            if int(cp_data.get("account_id", -1)) == int(account_id) and int(cp_data.get("run_type", -1)) == int(run_type):
                points = cp_data.get("points") or []
        except (OSError, ValueError, TypeError):
            points = []
    if not points:
        points = live.get("checkpoints") or []
    result = {
        "ok": True,
        "active_run": True,
        "points": normalize_checkpoints(points),
        "message": "正在跑步，使用本趟跑步的打卡点；不会重新获取新点表",
    }
    try:
        prepared = json.loads((ROUTES / "prepared_setting.json").read_text(encoding="utf-8"))
        tr = (prepared.get("setting") or {}).get("totalRange")
        if tr is not None:
            result["totalRange"] = tr
    except (OSError, ValueError, TypeError):
        pass
    return result


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, fmt, *args):
        return

    def end_headers(self):
        # 地图页面/JS 改了以后避免浏览器继续使用旧缓存；实时路线也按不缓存处理。
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        super().end_headers()

    def _json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", ""):
            self.send_response(302)
            self.send_header("Location", "/route_draw.html")
            self.end_headers()
            return
        if path == "/api/accounts":
            accounts, err = asyncio.run(_accounts_async())
            self._json(200, {"ok": True, "accounts": accounts, "message": err or ""})
            return
        super().do_GET()

    def do_POST(self):
        path = self.path.split("?")[0]
        if path not in ("/api/save_route", "/api/checkpoints", "/api/live_route"):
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
        except (ValueError, json.JSONDecodeError) as e:
            self._json(400, {"ok": False, "error": "JSON 格式错误：%s" % e})
            return

        if path == "/api/checkpoints":
            try:
                account_id = int(data.get("account_id"))
                run_type = int(data.get("run_type", 3))
                latitude = float(data.get("latitude"))
                longitude = float(data.get("longitude"))
            except (TypeError, ValueError):
                self._json(400, {"ok": False, "error": "account_id / run_type / 经纬度格式不对"})
                return
            if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
                self._json(400, {"ok": False, "error": "经纬度超出范围"})
                return
            active = _active_run_checkpoints(account_id, run_type)
            if active is not None:
                self._json(200, active)
                return
            try:
                result = asyncio.run(_checkpoints_async(account_id, run_type, latitude, longitude))
            except Exception as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            result["ok"] = True
            self._json(200, result)
            return

        if path == "/api/live_route":
            try:
                payload = validate_live_payload(data)
            except ValueError as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            payload["timestamp"] = int(time.time() * 1000)
            try:
                ROUTES.mkdir(parents=True, exist_ok=True)
                tmp = ROUTES / "live_draw.json.tmp"
                tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                os.replace(str(tmp), str(ROUTES / "live_draw.json"))
            except OSError as e:
                self._json(500, {"ok": False, "error": "写入实时路线失败：%s" % e})
                return
            self._json(200, {"ok": True, "points": len(payload["waypoints"]),
                               "distance_km": payload["distance_km"],
                               "pace_sec_per_km": payload["pace_sec_per_km"]})
            return

        try:
            payload = validate_payload(data)
        except ValueError as e:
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


def start_background_server(host="127.0.0.1", port=8090):
    """在当前进程内启动地图服务线程；主程序退出时线程一起结束。返回 (httpd, port)。"""
    httpd = None
    chosen = None
    for p in range(int(port), int(port) + 20):
        try:
            httpd = ThreadingHTTPServer((host, p), Handler)
            chosen = p
            break
        except OSError:
            continue
    if httpd is None:
        return None, None
    thread = threading.Thread(target=httpd.serve_forever, name="tsn-map-server", daemon=True)
    thread.start()
    return httpd, chosen


def main():
    ap = argparse.ArgumentParser(description="本地地图路线服务器")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8090)
    args = ap.parse_args()
    os.chdir(ROOT)  # 保证 SQLite tsn_data.db 与主程序在项目根目录时一致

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
