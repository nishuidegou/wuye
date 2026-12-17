# -*- coding: utf-8 -*-
"""
通过 OpenStreetMap Overpass 公开接口搜索「真实小区/社区」（名字 + 坐标）。
无需 API key，数据遵循 ODbL 许可。

用法：
    python fetch_osm.py                 # 默认抓取 宜昌市
    python fetch_osm.py 宜昌市 武汉市    # 抓取指定城市（城市名需与 region.json 一致，如“宜昌市”）
    python fetch_osm.py --radius 10 宜昌市

输出：real_communities.json（随后运行 python build_db.py 会自动合并入 wuye.db）

说明：
- 搜索标签：landuse=residential、place=neighbourhood/quarter/suburb，且带 name。
- Overpass 为公共免费服务，可能繁忙；脚本内置多镜像自动切换与指数退避重试。
- OSM 对中国小区的覆盖远少于高德/百度，结果多少因城市而异；如需更全的真实小区
  数据，建议使用高德 Web 服务 API（需免费 key），可另写 fetcher 接入。
"""
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT_PATH = os.path.join(ROOT, "real_communities.json")

ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]

QUERY = """
[out:json][timeout:{timeout}];
(
  way["landuse"="residential"]["name"]({s},{w},{n},{e});
  relation["landuse"="residential"]["name"]({s},{w},{n},{e});
  way["place"~"neighbourhood|quarter|suburb"]["name"]({s},{w},{n},{e});
  node["place"~"neighbourhood|quarter|suburb"]["name"]({s},{w},{n},{e});
);
out center tags {limit};
"""

GENERIC_NAMES = {
    "住宅区", "居民区", "生活区", "安置区", "城中村", "社区", "新村", "小区",
    "residential", "housing", "Residential Area",
}


def load_city_map():
    """从 build_db 复用城市清单（province/city/中心经纬度）。"""
    import build_db
    cities = build_db.load_cities()
    return {c["city"]: c for c in cities}, cities


def bbox_around(lat, lng, radius_km):
    dlat = radius_km / 111.0
    dlng = radius_km / (111.0 * math.cos(math.radians(lat)))
    return (lat - dlat, lng - dlng, lat + dlat, lng + dlng)


def query_overpass(bbox, timeout=60, limit=500):
    s, w, n, e = bbox
    q = QUERY.format(s=s, w=w, n=n, e=e, timeout=timeout, limit=limit)
    body = urllib.parse.urlencode({"data": q}).encode("utf-8")
    last_err = None
    for attempt in range(len(ENDPOINTS) + 1):
        ep = ENDPOINTS[attempt % len(ENDPOINTS)]
        try:
            req = urllib.request.Request(ep, data=body, headers={"User-Agent": "wuye-map/1.0"})
            resp = urllib.request.urlopen(req, timeout=timeout + 40)
            obj = json.loads(resp.read().decode("utf-8"))
            if "elements" in obj:
                return obj["elements"]
            last_err = "无 elements 字段"
        except Exception as e:
            last_err = "%s: %s" % (ep, str(e)[:100])
            print("  重试 %s -> %s" % (ep, str(e)[:80]))
            time.sleep(3 * (attempt + 1))  # 指数退避
    print("  所有镜像均失败：%s" % last_err)
    return []


def is_community_name(name):
    if not name or len(name) < 2:
        return False
    if name in GENERIC_NAMES:
        return False
    if not re.search(r"[\u4e00-\u9fff]", name):  # 至少含一个汉字
        return False
    return True


def fetch_city(city_name, city_map, radius_km):
    info = city_map.get(city_name)
    if not info:
        print("  未找到城市：%s（可用 python fetch_osm.py --list 查看全部城市）" % city_name)
        return []
    lat, lng = info["lat"], info["lng"]
    bbox = bbox_around(lat, lng, radius_km)
    print("搜索 %s（%s） 范围 %.2f,%.2f ~ %.2f,%.2f ..." %
          (city_name, info["province"], bbox[0], bbox[1], bbox[2], bbox[3]))
    elems = query_overpass(bbox)
    results = []
    for el in elems:
        tags = el.get("tags", {})
        name = tags.get("name", "").strip()
        if not is_community_name(name):
            continue
        c = el.get("center") or {}
        lat2 = el.get("lat") or c.get("lat")
        lng2 = el.get("lon") or c.get("lon")
        if lat2 is None or lng2 is None:
            continue
        district = tags.get("addr:district") or tags.get("addr:suburb") or tags.get("addr:street") or ""
        results.append({
            "name": name,
            "city": city_name,
            "province": info["province"],
            "district": district,
            "lat": round(lat2, 6),
            "lng": round(lng2, 6),
            "source": "OpenStreetMap",
            "osm_id": el.get("id"),
        })
    return results


def main():
    args = [a for a in sys.argv[1:]]
    if "--list" in args:
        city_map, _ = load_city_map()
        names = sorted(city_map.keys())
        print("共 %d 个城市，示例：" % len(names))
        print("、".join(names[:80]))
        return

    radius = 8.0
    if "--radius" in args:
        i = args.index("--radius")
        radius = float(args[i + 1])
        args = args[:i] + args[i + 2:]

    city_map, _ = load_city_map()
    targets = args or ["宜昌市"]

    all_results = []
    for cn in targets:
        all_results.extend(fetch_city(cn, city_map, radius))

    # 按 (城市, 名称) 去重
    seen = set()
    uniq = []
    for r in all_results:
        k = (r["city"], r["name"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(uniq, f, ensure_ascii=False, indent=2)

    by_city = {}
    for r in uniq:
        by_city.setdefault(r["city"], 0)
        by_city[r["city"]] += 1
    print("共获得真实小区 %d 个，已写入 %s" % (len(uniq), OUT_PATH))
    for cn, cnt in sorted(by_city.items(), key=lambda x: -x[1]):
        print("  %s: %d 个" % (cn, cnt))
    print("下一步：python build_db.py 会把这些真实小区合并进 wuye.db。")


if __name__ == "__main__":
    main()
