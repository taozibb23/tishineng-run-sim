#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检查 tsn_path_sim.py 输出 JSON 的物理/统计自洽性。用法: python3 validate_run_json.py run.json"""
import json
import math
import statistics
import sys

R = 6371000.0


def hav(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(min(1.0, a)))


def check(path):
    d = json.load(open(path, encoding="utf-8"))
    g = d.get("geoData", [])
    pub = bool(d.get("isPublic", "a" in (g[0] if g else {})))
    errors, warns = [], []
    if len(g) < 10:
        print("FAIL: 点数过少")
        return 1
    if pub:
        lat = lambda p: p["a"]; lon = lambda p: p["o"]; ts = lambda p: p["t"]
    else:
        lat = lambda p: p["latitude"]; lon = lambda p: p["longitude"]; ts = lambda p: p["time"]

    times = [ts(p) for p in g]
    dts = [(times[i] - times[i - 1]) / 1000.0 for i in range(1, len(times))]
    if any(x <= 0 for x in dts):
        errors.append("时间戳非递增")

    chord = sum(hav(lat(g[i - 1]), lon(g[i - 1]), lat(g[i]), lon(g[i])) for i in range(1, len(g)))
    claimed = float(d.get("sumDistance", chord))
    req = d.get("requestedDistance")
    if abs(chord - claimed) / max(1.0, chord) > 0.005:
        errors.append(f"重算距离 {chord:.1f}m 与 sumDistance {claimed:.1f}m 不一致")
    if req is not None and abs(chord - float(req)) / max(1.0, float(req)) > 0.01:
        warns.append(f"折线距离 {chord:.1f}m 与请求距离 {float(req):.1f}m 偏差超过 1%")

    speeds = [float(p["s"] if pub else p["speed"]) for p in g]
    mean_v = statistics.mean(speeds)
    cv = statistics.pstdev(speeds) / mean_v if mean_v else 0
    lag1 = None
    if len(speeds) > 5:
        var = sum((x - mean_v) ** 2 for x in speeds)
        if var:
            lag1 = sum((speeds[i] - mean_v) * (speeds[i - 1] - mean_v) for i in range(1, len(speeds))) / var
    if lag1 is not None and lag1 < 0.5:
        warns.append(f"速度 lag-1 自相关偏低: {lag1:.2f}")
    if speeds[0] > mean_v * 0.85:
        warns.append(f"首点速度 {speeds[0]:.2f} m/s 已是均速的 {speeds[0]/mean_v:.0%}，缺少起步过渡")
    if len(set(round(x, 3) for x in dts)) < 5:
        warns.append("采样间隔过于单一")

    if pub:
        e_last = int(g[-1].get("e", 0))
        s_sum = sum(d.get("stepList", []))
        if e_last and s_sum != e_last:
            errors.append(f"sum(stepList)={s_sum} 与末点累计步数 e={e_last} 不一致")
        duration = d.get("durationSec")
        if duration and d.get("paceMinPerKm"):
            calc = (duration / 60.0) / (chord / 1000.0) if chord else 0
            if abs(calc - float(d["paceMinPerKm"])) > 0.05:
                warns.append(f"paceMinPerKm 标注 {d['paceMinPerKm']} 与计算 {calc:.2f} 不一致")

    # 转向统计
    turns = []
    for i in range(1, len(g) - 1):
        a, b, c = g[i - 1], g[i], g[i + 1]
        v1 = ((lon(b) - lon(a)) * math.cos(math.radians(lat(a))) * 111320, (lat(b) - lat(a)) * 110540)
        v2 = ((lon(c) - lon(b)) * math.cos(math.radians(lat(b))) * 111320, (lat(c) - lat(b)) * 110540)
        n1, n2 = math.hypot(*v1), math.hypot(*v2)
        if n1 and n2:
            cs = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
            turns.append(math.degrees(math.acos(cs)))
    sharp = sum(1 for x in turns if x > 150)
    if turns and sharp / len(turns) > 0.05:
        warns.append(f"急折返比例过高: {sharp}/{len(turns)} 个转向 >150°")

    # 步频/步长量级
    if pub:
        dur = (times[-1] - times[0]) / 1000.0
        cad = (g[-1].get("e", 0) / dur * 60) if dur else 0
        if cad and not (130 <= cad <= 200):
            warns.append(f"平均步频 {cad:.1f} spm 超出常见范围 130-200")

    print(f"点数 {len(g)} | 折线 {chord/1000:.3f} km | 标签 {claimed/1000:.3f} km | 用时 {d.get('durationSec', 0)/60:.2f} min")
    print(f"Δt min/mean/max = {min(dts):.3f}/{statistics.mean(dts):.3f}/{max(dts):.3f} s | 速度均值 {mean_v:.2f} m/s | CV {cv:.1%} | lag-1 {lag1 if lag1 is None else round(lag1, 3)}")
    print(f"转向中位数 {statistics.median(turns) if turns else 0:.1f}° | >150° {sharp}/{len(turns)}")
    if pub:
        print(f"步数合计 {sum(d.get('stepList', []))} | 末点 e {g[-1].get('e')} | 分桶 {len(d.get('stepList', []))}")
    for w in warns:
        print("WARN:", w)
    for e in errors:
        print("FAIL:", e)
    print("RESULT:", "PASS" if not errors else "FAIL")
    return 0 if not errors else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("用法: python3 validate_run_json.py run.json")
        sys.exit(2)
    sys.exit(check(sys.argv[1]))
