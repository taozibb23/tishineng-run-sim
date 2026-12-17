#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""真实感跑步轨迹生成（不依赖历史运动记录）。

输入：鼠标绘制的 GPX/JSON 路线，或自动生成的闭合环路。
输出：TiShiNeng 公版/私版上传点位、分段步数，以及可直接写 GPX 的点列。

设计要点：
- 路线先简化再做 Chaikin 平滑，避免把原始 GPS 噪点当拐角；
- 采样约 1 Hz，偶发丢点；速度用带自相关的随机过程 + 起步热身 + 偶发慢走段；
- 横向 GPS 噪声用 AR(1) 过程，轨迹不会精确落在规划路线上；
- 步频由速度推出，步数按分钟汇总且总和严格等于末点累计步数；
- 上报距离按最终坐标的 haversine 折线重算，服务端复算结果一致。
"""
from __future__ import annotations

import bisect
import datetime
import json
import math
import random
import xml.etree.ElementTree as ET

EARTH_R = 6371000.0
M_PER_DEG_LAT = 110540.0
M_PER_DEG_LON = 111320.0


def haversine(lat1, lon1, lat2, lon2):
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(math.sqrt(min(1.0, a)))


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _rdp(points, eps):
    if len(points) < 3:
        return list(points)
    stack = [(0, len(points) - 1)]
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    while stack:
        s, e = stack.pop()
        if e <= s + 1:
            continue
        ax, ay = points[s]
        bx, by = points[e]
        dx, dy = bx - ax, by - ay
        den = dx * dx + dy * dy
        max_d = -1.0
        idx = -1
        for i in range(s + 1, e):
            px, py = points[i]
            if den == 0:
                d = math.hypot(px - ax, py - ay)
            else:
                t = ((px - ax) * dx + (py - ay) * dy) / den
                t = max(0.0, min(1.0, t))
                d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
            if d > max_d:
                max_d = d
                idx = i
        if max_d > eps and idx > -1:
            keep[idx] = True
            stack.append((s, idx))
            stack.append((idx, e))
    return [p for p, k in zip(points, keep) if k]


def _chaikin(points, closed, iterations=3):
    pts = list(points)
    for _ in range(iterations):
        out = []
        n = len(pts)
        if closed:
            for i in range(n):
                p, q = pts[i], pts[(i + 1) % n]
                out.append((0.75 * p[0] + 0.25 * q[0], 0.75 * p[1] + 0.25 * q[1]))
                out.append((0.25 * p[0] + 0.75 * q[0], 0.25 * p[1] + 0.75 * q[1]))
        else:
            out.append(pts[0])
            for i in range(n - 1):
                p, q = pts[i], pts[i + 1]
                out.append((0.75 * p[0] + 0.25 * q[0], 0.75 * p[1] + 0.25 * q[1]))
                out.append((0.25 * p[0] + 0.75 * q[0], 0.25 * p[1] + 0.75 * q[1]))
            out.append(pts[-1])
        pts = out
    return pts


def _resample_with_cum(points, closed, spacing):
    """points 为局部米制坐标；返回重采样点（闭合时末点=首点）及累积距离。"""
    pts = list(points)
    if closed:
        pts.append(pts[0])
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + _dist(pts[i - 1], pts[i]))
    total = cum[-1]
    if total <= 0:
        raise ValueError("路线长度为零")
    intervals = max(1, int(round(total / max(0.1, spacing))))
    out = []
    j = 0
    for k in range(intervals + 1):
        s = total * k / intervals
        while j < len(cum) - 2 and cum[j + 1] < s:
            j += 1
        seg = cum[j + 1] - cum[j]
        frac = (s - cum[j]) / seg if seg > 1e-12 else 0.0
        p, q = pts[j], pts[j + 1]
        out.append((p[0] + (q[0] - p[0]) * frac, p[1] + (q[1] - p[1]) * frac))
    cum2 = [0.0]
    for i in range(1, len(out)):
        cum2.append(cum2[-1] + _dist(out[i - 1], out[i]))
    return out, cum2


class DensePath:
    """局部平面上的密采样路线，支持闭合环路与开放路线折返。"""

    def __init__(self, waypoints, closed, spacing=0.5, simplify_tol=1.8, smooth_iters=3):
        # waypoints: [(lon, lat), ...]
        if len(waypoints) < 2:
            raise ValueError("路线至少需要两个点")
        self.lat0 = float(waypoints[0][1])
        self.lon0 = float(waypoints[0][0])
        self.lon_scale = M_PER_DEG_LON * math.cos(math.radians(self.lat0))
        xy = [((float(lon) - self.lon0) * self.lon_scale, (float(lat) - self.lat0) * M_PER_DEG_LAT)
              for lon, lat in waypoints]
        self.closed = bool(closed)
        if self.closed and _dist(xy[0], xy[-1]) < 3.0:
            xy = xy[:-1]
        if len(xy) > 30:
            xy = _rdp(xy, simplify_tol)
        xy = _chaikin(xy, self.closed, iterations=smooth_iters)
        self.pts, self.cum = _resample_with_cum(xy, self.closed, spacing)
        self.total = self.cum[-1]

    def _map_s(self, s):
        if self.closed:
            return s % self.total, 1.0
        cycle = 2.0 * self.total
        x = s % cycle
        if x <= self.total:
            return x, 1.0
        return cycle - x, -1.0

    def _locate(self, s_eff):
        i = bisect.bisect_right(self.cum, s_eff) - 1
        i = max(0, min(i, len(self.pts) - 2))
        seg = (self.pts[i + 1][0] - self.pts[i][0], self.pts[i + 1][1] - self.pts[i][1])
        seglen = self.cum[i + 1] - self.cum[i]
        frac = (s_eff - self.cum[i]) / seglen if seglen > 1e-12 else 0.0
        return i, max(0.0, min(1.0, frac)), seg, seglen

    def position(self, s):
        s_eff, direction = self._map_s(s)
        i, frac, seg, seglen = self._locate(s_eff)
        p = self.pts[i]
        x = p[0] + seg[0] * frac
        y = p[1] + seg[1] * frac
        if seglen > 1e-12:
            tx, ty = seg[0] / seglen * direction, seg[1] / seglen * direction
        else:
            tx, ty = direction, 0.0
        return (x, y), (tx, ty), s_eff, direction

    def curvature(self, s):
        if not self.closed:
            _, _, se, _ = self.position(s)
            if se < 5.0 or se > self.total - 5.0:
                return 0.0
        t1 = self.position(s - 3.0)[1]
        t2 = self.position(s + 3.0)[1]
        cross = t1[0] * t2[1] - t1[1] * t2[0]
        dot = t1[0] * t2[0] + t1[1] * t2[1]
        return abs(math.atan2(cross, dot)) / 6.0

    def edge_distance(self, s):
        if self.closed:
            return 1e9
        _, _, se, _ = self.position(s)
        return min(se, self.total - se)

    def force_through(self, checkpoints, default_radius=50.0):
        """把未覆盖的打卡点直接插进密采样路径（平滑之后仍然经过点位）。"""
        if not checkpoints or not self.pts:
            return 0
        pts = list(self.pts)
        end_limit = len(pts) - 1 if self.closed else len(pts)
        cursor = 0
        adjusted = 0
        for p in checkpoints:
            if not isinstance(p, dict):
                continue
            try:
                lat = float(p.get("latitude"))
                lon = float(p.get("longitude"))
            except (TypeError, ValueError):
                continue
            try:
                radius = float(p.get("okRadius")) if p.get("okRadius") not in (None, "") else default_radius
            except (TypeError, ValueError):
                radius = default_radius
            if radius <= 0:
                radius = default_radius
            x = (lon - self.lon0) * self.lon_scale
            y = (lat - self.lat0) * M_PER_DEG_LAT
            best_idx = None
            best_dist = None
            hit_idx = None
            for i in range(cursor, end_limit):
                d = math.hypot(pts[i][0] - x, pts[i][1] - y)
                if best_dist is None or d < best_dist:
                    best_dist = d
                    best_idx = i
                if d <= radius:
                    hit_idx = i
                    break
            if hit_idx is not None:
                cursor = hit_idx + 1
                continue
            insert_at = end_limit if best_idx is None else min(end_limit, best_idx + 1)
            pts.insert(insert_at, (x, y))
            end_limit += 1
            cursor = insert_at + 1
            adjusted += 1
        if adjusted:
            if self.closed:
                pts[-1] = pts[0]
            self.pts = pts
            cum = [0.0]
            for i in range(1, len(pts)):
                cum.append(cum[-1] + _dist(pts[i - 1], pts[i]))
            self.cum = cum
            self.total = cum[-1]
        return adjusted

    def to_lonlat(self, x, y):
        lat = self.lat0 + y / M_PER_DEG_LAT
        lon = self.lon0 + x / self.lon_scale
        return lon, lat


def _load_json_route(data):
    if isinstance(data, dict):
        arr = data.get("waypoints") or data.get("route") or data.get("points") or data.get("coordinates")
        closed = data.get("closed")
    else:
        arr = data
        closed = None
    if not isinstance(arr, list):
        raise ValueError("JSON 轨迹格式不支持")
    pts = []
    for item in arr:
        if isinstance(item, dict):
            lon = float(item["lon"] if "lon" in item else item["longitude"])
            lat = float(item["lat"] if "lat" in item else item["latitude"])
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            lon, lat = float(item[0]), float(item[1])
        else:
            raise ValueError("无法解析的轨迹点: %r" % (item,))
        pts.append((lon, lat))
    if closed is None:
        closed = haversine(pts[0][1], pts[0][0], pts[-1][1], pts[-1][0]) < 30.0
    return pts, bool(closed)


def load_route_file(path):
    """读取鼠标绘制/导出的 GPX 或 JSON 路线；返回 ([(lon,lat)], closed)。"""
    text = open(path, "r", encoding="utf-8").read()
    if path.lower().endswith(".json") or text.lstrip().startswith(("{", "[")):
        return _load_json_route(json.loads(text))
    root = ET.fromstring(text)
    pts = []
    # 优先 trkpt，其次 rtept
    for wanted in ("trkpt", "rtept"):
        for el in root.iter():
            tag = el.tag.split("}")[-1]
            if tag == wanted and "lat" in el.attrib and "lon" in el.attrib:
                pts.append((float(el.attrib["lon"]), float(el.attrib["lat"])))
        if pts:
            break
    if len(pts) < 2:
        raise ValueError("GPX 中没有足够的轨迹点")
    closed = haversine(pts[0][1], pts[0][0], pts[-1][1], pts[-1][0]) < 30.0
    return pts, closed


def route_via_checkpoints(route, closed, points, default_radius=50.0):
    """在路线中按顺序补入未覆盖的打卡点，返回 (新路线, 补入数量)。"""
    pts = [(float(lon), float(lat)) for lon, lat in route]
    if not pts:
        return pts, 0
    adjusted = 0
    cursor = 0
    for p in points or []:
        if not isinstance(p, dict):
            continue
        try:
            lat = float(p.get("latitude"))
            lon = float(p.get("longitude"))
        except (KeyError, TypeError, ValueError):
            continue
        try:
            radius = float(p.get("okRadius")) if p.get("okRadius") not in (None, "") else default_radius
        except (TypeError, ValueError):
            radius = default_radius
        if radius <= 0:
            radius = default_radius
        best_idx = None
        best_dist = None
        hit_idx = None
        for i in range(cursor, len(pts)):
            d = haversine(pts[i][1], pts[i][0], lat, lon)
            if best_dist is None or d < best_dist:
                best_dist = d
                best_idx = i
            if d <= radius:
                hit_idx = i
                break
        if hit_idx is not None:
            cursor = hit_idx + 1
            continue
        insert_at = len(pts) if best_idx is None else min(len(pts), best_idx + 1)
        pts.insert(insert_at, (lon, lat))
        cursor = insert_at + 1
        adjusted += 1
    return pts, adjusted


def load_route_meta(path):
    """读取 route_draw.html 导出的 JSON 中的距离与配速信息。"""
    if not str(path).lower().endswith('.json'):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    meta = {}
    if data.get('distance_km') is not None:
        try:
            meta['distance_km'] = float(data['distance_km'])
        except (TypeError, ValueError):
            pass
    if data.get('pace_sec_per_km') is not None:
        try:
            meta['pace_sec_per_km'] = float(data['pace_sec_per_km'])
        except (TypeError, ValueError):
            pass
    if 'pace_sec_per_km' not in meta and data.get('pace') is not None:
        try:
            pace = str(data['pace']).strip()
            if ':' in pace:
                mm, ss = pace.split(':', 1)
                meta['pace_sec_per_km'] = int(mm) * 60 + float(ss)
            else:
                meta['pace_sec_per_km'] = float(pace) * 60.0
        except (TypeError, ValueError):
            pass
    return meta


def generate_auto_route(lat, lon, target_distance_m, seed=None):
    """生成一条不规则的平滑闭合环路；环路周长取 450~800m，超过部分跑多圈。"""
    rng = random.Random(seed)
    perimeter = min(float(target_distance_m), rng.uniform(450.0, 800.0))
    perimeter = max(perimeter, min(float(target_distance_m), 120.0))
    n = rng.randint(8, 11)
    ph1, ph2 = rng.uniform(0, 2 * math.pi), rng.uniform(0, 2 * math.pi)
    ctrl = []
    for i in range(n):
        th = 2 * math.pi * i / n + rng.uniform(-0.07, 0.07)
        r = 1.0 + 0.12 * math.sin(2 * th + ph1) + 0.06 * math.sin(3 * th + ph2)
        ctrl.append((r * math.cos(th) * 1.15, r * math.sin(th) * 0.88))
    sm = _chaikin(ctrl, True, iterations=4)
    pts = sm + [sm[0]]
    length = sum(_dist(pts[i - 1], pts[i]) for i in range(1, len(pts)))
    scale = perimeter / length
    lon_scale = M_PER_DEG_LON * math.cos(math.radians(lat))
    route = [(lon + x * scale / lon_scale, lat + y * scale / M_PER_DEG_LAT) for x, y in sm]
    return route, True


# ---------------- 运动生成 ----------------

def _smoothstep(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _build_dt_and_factor(target_time, rng):
    """返回约 1Hz 的采样间隔序列和归一化前的速度因子。"""
    n_max = int(target_time * 1.18) + 400
    dts, factors = [], []
    t = 0.0
    phi = 0.93
    z = 0.0
    ramp = rng.uniform(18.0, 30.0)
    slow_period = rng.uniform(160.0, 260.0)
    slow_phase = rng.uniform(0, 2 * math.pi)
    slow_amp = rng.uniform(0.015, 0.03)
    walk = None
    if target_time > 420.0 and rng.random() < 0.5:
        wl = rng.uniform(8.0, 20.0)
        ws = rng.uniform(max(45.0, ramp + 20.0), max(50.0, target_time * 0.8))
        walk = (ws, ws + wl)
    for _ in range(n_max):
        if rng.random() < 0.006:
            dt = max(1.8, 2.0 + rng.gauss(0, 0.05))
        else:
            dt = min(1.10, max(0.92, 1.0 + rng.gauss(0, 0.028)))
        z = phi * z + rng.gauss(0.0, math.sqrt(1 - phi * phi))
        f = 1.0 + 0.045 * z + slow_amp * math.sin(2 * math.pi * t / slow_period + slow_phase)
        f *= 0.36 + 0.64 * _smoothstep(t / ramp)
        if walk and walk[0] < t < walk[1]:
            edge = min(t - walk[0], walk[1] - t)
            f *= 1.0 - 0.65 * _smoothstep(edge / 3.0)
        factors.append(max(0.22, min(1.18, f)))
        dts.append(dt)
        t += dt
    return dts, factors


PACE_MIN_SEC_PER_KM = 270.0  # 4:30/km
PACE_MAX_SEC_PER_KM = 420.0  # 7:00/km


def _non_round_distance(rng, lo, hi):
    """生成一位小数的距离，避免整数和整百米的距离。"""
    for _ in range(500):
        v = round(rng.uniform(lo, hi), 1)
        if not (lo < v < hi):
            continue
        if abs(v - round(v)) < 1e-9:
            continue
        if abs(v - 100.0 * round(v / 100.0)) < 1e-9:
            continue
        return v
    v = round((lo + hi) / 2.0, 1)
    if abs(v - round(v)) < 1e-9:
        v += 0.1
    if abs(v - 100.0 * round(v / 100.0)) < 1e-9:
        v += 0.3
    return max(lo + 0.1, min(hi - 0.1, v))


def build_natural_pace_schedule(distance_m, base_pace, seed=None,
                                pace_min=PACE_MIN_SEC_PER_KM,
                                pace_max=PACE_MAX_SEC_PER_KM):
    """按“速度变化间隔 200~1000m、每次变化持续 150~500m”生成配速分段。

    返回 [(start_m, end_m, pace_s_per_km), ...]，每段配速都在 4:30~7:00 内；
    变化间隔和持续距离都是一位小数，避开整数与 200m/300m/... 这类整百米值。
    """
    rng = random.Random(seed)
    base = max(pace_min, min(pace_max, float(base_pace)))
    target = float(distance_m)
    total = target + 500.0
    segments = []
    cursor = 0.0
    # 第一次变速度前先跑的距离
    next_start = _non_round_distance(rng, 200.0, 1000.0)
    while next_start < target:
        hold = _non_round_distance(rng, 150.0, 500.0)
        # 不生成会被终点截断的变速度段，保证每次变化都持续 150~500m
        if next_start + hold >= target:
            break
        if next_start > cursor:
            segments.append((cursor, next_start, base))
        alt = max(pace_min, min(pace_max, rng.uniform(pace_min, pace_max)))
        segments.append((next_start, next_start + hold, alt))
        cursor = next_start + hold
        # 下一次变速度的起点间隔必须 200~1000m，并且不覆盖本次持续段
        low = max(200.0, hold + 1.0)
        interval = _non_round_distance(rng, low, 1000.0)
        next_start = next_start + interval
    if cursor < total:
        segments.append((cursor, total, base))
    return segments


def _kmh(v):
    return v * 3.6


def _generate_run_core(route, closed, target_distance_m, start_timestamp_ms, pace_s_per_km,
                       is_public=True, seed=None, lat_noise_m=1.25, force_checkpoints=None,
                       smooth_iters=3, simplify_tol=1.8, pace_schedule=None):
    """内层：按给定路径弧长目标生成，返回结果（sumDistance 为 GPS 折线距离）。

    route: [(lon,lat), ...]；closed: 是否闭合；target_distance_m: 目标米数；
    pace_s_per_km: 目标平均配速（秒/公里）；start_timestamp_ms: 跑步开始时间（毫秒）。
    返回 dict：geoData / stepList / sumDistance / durationSec / pace / ...
    """
    rng = random.Random(seed)
    path = DensePath(route, closed, simplify_tol=simplify_tol, smooth_iters=smooth_iters)
    if force_checkpoints:
        path.force_through(force_checkpoints)
    target = float(target_distance_m)
    target_time = target * float(pace_s_per_km) / 1000.0
    if target <= 0 or target_time <= 0:
        raise ValueError("距离和配速必须为正")

    samples = []
    if pace_schedule:
        segs = list(pace_schedule)
        seg_idx = 0
        s = 0.0
        elapsed = 0.0
        while s < target:
            while seg_idx + 1 < len(segs) and s >= segs[seg_idx][1]:
                seg_idx += 1
            pace_here = segs[seg_idx][2] if seg_idx < len(segs) else float(pace_s_per_km)
            v = 1000.0 / max(1.0, float(pace_here))
            if rng.random() < 0.006:
                dt = max(1.8, 2.0 + rng.gauss(0, 0.05))
            else:
                dt = min(1.10, max(0.92, 1.0 + rng.gauss(0, 0.028)))
            dt_eff = dt
            if s + v * dt_eff >= target:
                dt_eff = max(0.05, (target - s) / v)
                s_new = target
            else:
                s_new = s + v * dt_eff
            elapsed += dt_eff
            samples.append({"s": s_new, "v": v, "dt": dt_eff, "t": elapsed, "ds": s_new - s})
            s = s_new
    else:
        dts, factors = _build_dt_and_factor(target_time, rng)

        # 迭代缩放基础速度，使总用时命中目标配速
        v_avg = target / target_time
        for _ in range(5):
            s = 0.0
            elapsed = 0.0
            samples = []
            for i, dt in enumerate(dts):
                if s >= target:
                    break
                v = v_avg * factors[i]
                kappa = path.curvature(s)
                if kappa > 0:
                    v = min(v, math.sqrt(2.4 / kappa))
                if not closed:
                    edge = path.edge_distance(s)
                    if edge < 10.0:
                        v *= 0.55 + 0.45 * edge / 10.0
                v = max(0.18, v)
                dt_eff = dt
                if s + v * dt >= target:
                    dt_eff = max(0.05, (target - s) / v)
                    s_new = target
                else:
                    s_new = s + v * dt
                elapsed += dt_eff
                samples.append({"s": s_new, "v": v, "dt": dt_eff, "t": elapsed, "ds": s_new - s})
                s = s_new
                if s >= target:
                    break
            if not samples:
                raise RuntimeError("轨迹生成失败")
            ratio = elapsed / target_time
            if abs(ratio - 1.0) <= 0.002:
                break
            v_avg *= ratio

    # 横向相关 GPS 噪声
    phi_noise = 0.88
    noise = rng.uniform(0.0, 0.5)
    inv = path.closed  # 占位，无实际作用
    geo = []
    step_list = []
    steps_total = 0
    step_float = 0.0
    bucket_steps = 0
    bucket_time = 0.0
    last_ts = None
    for idx, smp in enumerate(samples):
        (px, py), (tx, ty), _, _ = path.position(smp["s"])
        noise = phi_noise * noise + rng.gauss(0.0, lat_noise_m * math.sqrt(1 - phi_noise ** 2))
        nx, ny = -ty, tx
        ex, ey = rng.gauss(0.0, 0.30), rng.gauss(0.0, 0.30)
        x = px + nx * noise + ex
        y = py + ny * noise + ey
        lon, lat = path.to_lonlat(x, y)
        lat = round(lat, 7)
        lon = round(lon, 7)
        elapsed_ms = int(round(smp["t"] * 1000))
        ts = int(start_timestamp_ms) + elapsed_ms
        if last_ts is not None and ts <= last_ts:
            ts = last_ts + 1
        last_ts = ts
        v = smp["v"]
        # 上报速度带一丁点独立噪声，避免与位移/时间完全相等
        v_report = max(0.05, v * (1.0 + rng.gauss(0.0, 0.02)))
        if pace_schedule:
            # 自然速度模式下，上报速度也必须落在 4:30~7:00/km 对应的速度范围内
            v_report = max(1000.0 / PACE_MAX_SEC_PER_KM,
                           min(1000.0 / PACE_MIN_SEC_PER_KM, v_report))
        speed_field = round(v_report, 2)
        # 步频随速度变化，步长在 0.9~1.05m 量级
        cadence = 175.0 + 15.0 * (v - 2.78)
        cadence = max(110.0, min(200.0, cadence))
        step_float += cadence / 60.0 * smp["dt"]
        new_steps = int(math.floor(step_float + 1e-9))
        added = new_steps - steps_total
        steps_total = new_steps
        if bucket_time + smp["dt"] > 60.0:
            step_list.append(bucket_steps)
            bucket_steps = 0
            bucket_time = 0.0
        bucket_steps += added
        bucket_time += smp["dt"]
        c_seconds = elapsed_ms // 1000
        if is_public:
            pt = {
                "a": lat, "c": c_seconds, "e": steps_total, "i": False,
                "l": 1, "o": lon, "s": speed_field, "t": ts,
                "distance": round(smp["ds"], 6),
            }
        else:
            pt = {
                "countTime": 0, "latitude": lat, "locationType": 1, "longitude": lon,
                "puase": False, "speed": speed_field, "stability": 0, "time": ts,
                "distance": round(smp["ds"], 6),
            }
        geo.append(pt)
    step_list.append(bucket_steps)
    if len(geo) >= 2:
        if is_public:
            geo[-1]["i"] = True
            geo[-2]["i"] = True
        else:
            geo[-1]["puase"] = True
            geo[-2]["puase"] = True

    # 轨迹自洽距离（服务端按上传点重算的口径）
    chord = 0.0
    for i in range(1, len(geo)):
        p, q = geo[i - 1], geo[i]
        if is_public:
            chord += haversine(p["a"], p["o"], q["a"], q["o"])
        else:
            chord += haversine(p["latitude"], p["longitude"], q["latitude"], q["longitude"])
    duration = (last_ts - int(start_timestamp_ms)) / 1000.0
    pace_min = (duration / 60.0) / max(1e-9, chord / 1000.0)
    start_pt, end_pt = geo[0], geo[-1]
    if is_public:
        start_ll = (start_pt["a"], start_pt["o"])
        end_ll = (end_pt["a"], end_pt["o"])
    else:
        start_ll = (start_pt["latitude"], start_pt["longitude"])
        end_ll = (end_pt["latitude"], end_pt["longitude"])
    return {
        "geoData": geo,
        "stepList": step_list,
        "sumDistance": chord,
        "pathDistance": target,
        "durationSec": duration,
        "avgSpeedKmh": round(chord / duration * 3.6, 2) if duration else 0.0,
        "paceMinPerKm": round(pace_min, 2),
        "pace": pace_min,
        "startPoint": start_ll,
        "endPoint": end_ll,
        "startTimestamp": int(start_timestamp_ms),
        "endTimestamp": last_ts,
        "isPublic": is_public,
    }


def generate_run(route, closed, target_distance_m, start_timestamp_ms, pace_s_per_km,
                 is_public=True, seed=None, lat_noise_m=1.25, force_checkpoints=None,
                 smooth_iters=3, simplify_tol=1.8, natural_pace=False):
    """生成一次跑步的完整点位数据；迭代使 GPS 折线距离与要求距离一致。"""
    requested = float(target_distance_m)
    if seed is None:
        seed = random.randrange(1, 2 ** 31 - 1)
    target_time = requested * float(pace_s_per_km) / 1000.0
    path_target = requested
    res = None
    for _ in range(5):
        # 自然速度模式使用按距离分段的绝对配速（4:30~7:00），不再围绕平均配速缩放
        pace_schedule = (build_natural_pace_schedule(path_target, pace_s_per_km, seed=seed)
                         if natural_pace else None)
        inner_pace = target_time * 1000.0 / path_target
        res = _generate_run_core(route, closed, path_target, start_timestamp_ms, inner_pace,
                                 is_public, seed, lat_noise_m, force_checkpoints=force_checkpoints,
                                 smooth_iters=smooth_iters, simplify_tol=simplify_tol,
                                 pace_schedule=pace_schedule)
        chord = res["sumDistance"]
        if abs(chord - requested) <= max(0.3, requested * 0.001):
            break
        path_target *= requested / chord
    res["requestedDistance"] = requested
    res["pathDistance"] = path_target
    res["paceMinPerKm"] = round((res["durationSec"] / 60.0) / max(1e-9, res["sumDistance"] / 1000.0), 2)
    res["avgSpeedKmh"] = round(res["sumDistance"] / max(1e-9, res["durationSec"]) * 3.6, 2)
    return res


def compute_ok_points(track, point_list, is_public=True, default_radius=50.0):
    """按轨迹实际经过顺序生成 okPointList；未经过的检查点不虚报。"""
    if not point_list:
        return []
    hits = []
    cursor = 0
    for p in point_list:
        if not isinstance(p, dict) or "latitude" not in p or "longitude" not in p:
            continue
        plat = float(p["latitude"])
        plon = float(p["longitude"])
        radius = float(p.get("okRadius", default_radius) or default_radius)
        found = -1
        for j in range(cursor, len(track)):
            q = track[j]
            if is_public:
                qlat, qlon = q["a"], q["o"]
                ts = q["t"]
            else:
                qlat, qlon = q["latitude"], q["longitude"]
                ts = q["time"]
            if haversine(plat, plon, qlat, qlon) <= radius:
                found = j
                break
        if found < 0:
            continue
        q = track[found]
        ts = q["t"] if is_public else q["time"]
        item = {
            "latitude": plat,
            "content": p.get("content", ""),
            "id": p.get("id"),
            "time": datetime.datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d %H:%M:%S"),
            "longitude": plon,
        }
        if "sort" in p:
            item["sort"] = p["sort"]
        hits.append(item)
        cursor = found + 1
    return hits


def find_checkpoint_hits(track, point_list, is_public=True, default_radius=50.0):
    """按顺序返回轨迹实际经过的打卡点（带 track_index 和真实时间戳）。"""
    hits = []
    cursor = 0
    for p_idx, p in enumerate(point_list or []):
        if not isinstance(p, dict) or "latitude" not in p or "longitude" not in p:
            continue
        try:
            plat = float(p["latitude"])
            plon = float(p["longitude"])
            radius = float(p.get("okRadius", default_radius) or default_radius)
        except (TypeError, ValueError):
            continue
        found = -1
        for j in range(cursor, len(track)):
            q = track[j]
            if is_public:
                qlat, qlon = q["a"], q["o"]
            else:
                qlat, qlon = q["latitude"], q["longitude"]
            if haversine(plat, plon, qlat, qlon) <= radius:
                found = j
                break
        if found < 0:
            continue
        q = track[found]
        ts = q["t"] if is_public else q["time"]
        hits.append({
            "point_index": p_idx,
            "track_index": found,
            "timestamp": int(ts),
            "latitude": qlat,
            "longitude": qlon,
        })
        cursor = found + 1
    return hits


def build_ok_points_for_upload(track, point_list, is_public=True, default_radius=50.0, bypass=True):
    """上传用 okPointList。

    路线覆盖全部有效打卡点时沿用真实经过时间；缺少部分且 bypass=True 时，
    保留实际经过点的时间，仅给漏掉的点按相邻真实时间插值补齐，绕过只认 okPointList 的检查。
    """
    valid = []
    for p in point_list or []:
        if not isinstance(p, dict):
            continue
        try:
            float(p["latitude"])
            float(p["longitude"])
            valid.append(p)
        except (KeyError, TypeError, ValueError):
            continue
    if not valid:
        return []

    def make_item(p, ts):
        item = {
            "latitude": float(p["latitude"]),
            "content": p.get("content", ""),
            "id": p.get("id"),
            "time": datetime.datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d %H:%M:%S"),
            "longitude": float(p["longitude"]),
        }
        if "sort" in p:
            item["sort"] = p["sort"]
        return item

    def track_ts(q):
        return int(q["t"] if is_public else q["time"])

    # 顺序匹配真实经过的打卡点
    hit_time = {}
    cursor = 0
    for idx, p in enumerate(valid):
        plat, plon = float(p["latitude"]), float(p["longitude"])
        try:
            radius = float(p.get("okRadius", default_radius) or default_radius)
        except (TypeError, ValueError):
            radius = default_radius
        found = -1
        for j in range(cursor, len(track)):
            q = track[j]
            if is_public:
                qlat, qlon = q["a"], q["o"]
            else:
                qlat, qlon = q["latitude"], q["longitude"]
            if haversine(plat, plon, qlat, qlon) <= radius:
                found = j
                break
        if found >= 0:
            hit_time[idx] = track_ts(track[found])
            cursor = found + 1

    if not bypass or len(hit_time) >= len(valid):
        return [make_item(p, hit_time[i]) for i, p in enumerate(valid) if i in hit_time]

    first_ts = track_ts(track[0])
    last_ts = track_ts(track[-1])
    n = len(valid)
    times = [hit_time.get(i) for i in range(n)]
    anchors = [i for i in range(n) if times[i] is not None]
    if not anchors:
        for i in range(n):
            times[i] = int(first_ts + (last_ts - first_ts) * (i + 1) / (n + 1))
    else:
        # 第一个真实点之前按时间插值
        a = anchors[0]
        for i in range(a):
            times[i] = int(first_ts + (times[a] - first_ts) * (i + 1) / (a + 1))
        # 相邻真实点之间插值
        for k in range(len(anchors) - 1):
            l, r = anchors[k], anchors[k + 1]
            lt, rt = times[l], times[r]
            for i in range(l + 1, r):
                times[i] = int(lt + (rt - lt) * (i - l) / (r - l))
        # 最后一个真实点之后插值
        z = anchors[-1]
        for i in range(z + 1, n):
            times[i] = int(times[z] + (last_ts - times[z]) * (i - z) / (n - z))
    return [make_item(p, int(times[i] or first_ts)) for i, p in enumerate(valid)]

