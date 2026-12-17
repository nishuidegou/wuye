# -*- coding: utf-8 -*-
"""
通过「高德地图」Web 服务 API 搜索真实小区/楼盘（住宅区 POI）。
高德 POI 的“住宅区”数据最全，是补充小区的主要渠道。

Key 放在同目录单独文件 amap_key.txt（替换内容即可）。

用法：
    python fetch_amap.py                     # 默认抓取 宜昌市
    python fetch_amap.py 宜昌市 武汉市       # 抓取指定城市
    python fetch_amap.py --types 120302 --pages 10 宜昌市   # 120302=住宅小区, 120300=住宅区
    python fetch_amap.py --list              # 列出全部城市名

输出：real_communities.json（随后 python build_db.py 自动合并，来源标记“高德地图”）
说明：高德返回 GCJ-02 坐标，与腾讯底图一致，无需转换。
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
KEY_PATH = os.path.join(ROOT, "amap_key.txt")
OUT_PATH = os.path.join(ROOT, "real_communities.json")

API = "https://restapi.amap.com/v3/place/text"


def load_key():
    if not os.path.exists(KEY_PATH):
        return ""
    with open(KEY_PATH, encoding="utf-8") as f:
        return f.read().strip()


def load_city_map():
    import build_db
    cities = build_db.load_cities()
    return {c["city"]: c for c in cities}, cities


def search_city(key, city_name, types, pages):
    # 高德 city 参数用短名（去掉“市”后缀）
    city_short = city_name[:-1] if city_name.endswith("市") else city_name
    results = []
    for page in range(1, pages + 1):
        params = {
            "key": key,
            "types": types,
            "city": city_short,
            "offset": 25,
            "page": page,
            "extensions": "base",
        }
        url = API + "?" + urllib.parse.urlencode(params)
        try:
            resp = urllib.request.urlopen(url, timeout=30)
            obj = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            print("  请求失败：%s" % e)
            break
        if obj.get("status") != "1":
            print("  高德接口返回 status=%s info=%s infocode=%s" %
                  (obj.get("status"), obj.get("info"), obj.get("infocode")))
            break
        pois = obj.get("pois", [])
        for p in pois:
            loc = (p.get("location") or "").split(",")
            if len(loc) != 2:
                continue
            try:
                lng, lat = float(loc[0]), float(loc[1])
            except ValueError:
                continue
            results.append({
                "name": (p.get("name") or "").strip(),
                "city": p.get("cityname") or city_name,
                "province": p.get("pname", ""),
                "district": p.get("adname", ""),
                "address": p.get("address", ""),
                "category": p.get("type", ""),
                "lat": round(lat, 6),
                "lng": round(lng, 6),
                "source": "高德地图",
                "amap_id": p.get("id"),
            })
        time.sleep(0.15)
        if len(pois) < 25:
            break
    return results


def main():
    args = sys.argv[1:]

    if "--list" in args:
        city_map, _ = load_city_map()
        names = sorted(city_map.keys())
        print("共 %d 个城市，示例：" % len(names))
        print("、".join(names[:80]))
        return

    key = load_key()
    if not key or "PASTE" in key.upper() or "粘贴" in key or "你的" in key:
        print("未检测到有效的高德地图 Key。")
        print("请打开 amap_key.txt，把高德开放平台的 Key 粘贴进去（替换整行），再重新运行。")
        sys.exit(1)

    types = "120300"  # 住宅区（含住宅小区/别墅/宿舍等）
    pages = 20
    if "--types" in args:
        i = args.index("--types")
        types = args[i + 1]
        args = args[:i] + args[i + 2:]
    if "--pages" in args:
        i = args.index("--pages")
        pages = int(args[i + 1])
        args = args[:i] + args[i + 2:]

    city_map, _ = load_city_map()
    targets = args or ["宜昌市"]

    all_results = []
    for cn in targets:
        print("搜索 %s（types=%s）..." % (cn, types))
        all_results.extend(search_city(key, cn, types, pages))

    seen = set()
    uniq = []
    for r in all_results:
        k = (r["city"], r["name"])
        if not r["name"] or k in seen:
            continue
        seen.add(k)
        uniq.append(r)

    # 与已有 real_communities.json 合并（按 城市+名称 去重）
    existing = []
    if os.path.exists(OUT_PATH):
        try:
            existing = json.load(open(OUT_PATH, encoding="utf-8"))
            if not isinstance(existing, list):
                existing = []
        except (ValueError, OSError):
            existing = []
    merged = []
    seen = set()
    for r in existing + uniq:
        k = (r.get("city"), r.get("name"))
        if not r.get("name") or k in seen:
            continue
        seen.add(k)
        merged.append(r)

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)

    by_city = {}
    for r in merged:
        by_city[r["city"]] = by_city.get(r["city"], 0) + 1
    print("本次新增 %d 个，文件共 %d 个真实小区，已写入 %s" % (len(uniq), len(merged), OUT_PATH))
    for cn, cnt in sorted(by_city.items(), key=lambda x: -x[1]):
        print("  %s: %d 个" % (cn, cnt))
    print("下一步：python build_db.py 会把这些真实小区合并进 wuye.db。")


if __name__ == "__main__":
    main()
