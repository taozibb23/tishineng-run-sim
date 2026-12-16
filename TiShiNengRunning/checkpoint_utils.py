#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打卡点字段归一化与 campusList 提取的共用工具。"""
import json


def _num(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def normalize_checkpoints(raw_points):
    """把服务端 pointList 规范成统一结构；全部带有效 sort 时按 sort 排序。"""
    if isinstance(raw_points, str):
        try:
            raw_points = json.loads(raw_points)
        except (TypeError, ValueError):
            raw_points = []
    if not isinstance(raw_points, list):
        return []
    out = []
    for item in raw_points:
        if not isinstance(item, dict):
            continue
        lat = _num(item.get("latitude", item.get("lat")))
        lon = _num(item.get("longitude", item.get("lon")))
        if lat is None or lon is None:
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        out.append({
            "lat": lat,
            "lon": lon,
            "id": item.get("id"),
            "content": item.get("content") or item.get("name") or "",
            "sort": item.get("sort"),
            "okRadius": _num(item.get("okRadius", item.get("radius"))),
            "isMustPoint": item.get("isMustPoint"),
        })
    if out and all(_num(p.get("sort")) is not None for p in out):
        out.sort(key=lambda p: _num(p.get("sort")))
    return out


def extract_setting_points(setting, campus_id=None):
    """从 exerciseSetting 中取出打卡点；campusList 存在时按 campusId 选校区。"""
    if not isinstance(setting, dict):
        return [], None
    points = setting.get("list", [])
    if points == "":
        points = []
    chosen_campus = None
    campus_list = setting.get("campusList")
    if isinstance(campus_list, list) and campus_list:
        campus_map = {}
        for c in campus_list:
            if isinstance(c, dict) and "id" in c:
                campus_map[c["id"]] = c.get("point", [])
        if campus_id in campus_map:
            points = campus_map[campus_id]
            chosen_campus = campus_id
        elif campus_map:
            chosen_campus = next(iter(campus_map))
            points = campus_map[chosen_campus]
    return normalize_checkpoints(points), chosen_campus
