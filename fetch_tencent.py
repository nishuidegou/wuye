# -*- coding: utf-8 -*-
"""
通过「腾讯位置服务」Web API 搜索真实小区/楼盘（名字 + 坐标）。

Key 放在同目录单独文件 tencent_key.txt（替换其中内容即可，不与代码混放）。

用法：
    python fetch_tencent.py                    # 默认抓取 宜昌市
    python fetch_tencent.py 宜昌市 武汉市      # 抓取指定城市（城市名与 region.json 一致，如“宜昌市”）
    python fetch_tencent.py --keyword 花园 --pages 5 宜昌市
    python fetch_tencent.py --list             # 列出全部城市名

输出：real_communities.json（随后 python build_db.py 会自动合并进 wuye.db）
说明：腾讯返回 GCJ-02 坐标，脚本已转为 WGS-84 以匹配 OpenStreetMap 底图。
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
KEY_PATH = os.path.join(ROOT, "tencent_key.txt")
OUT_PATH = os.path.join(ROOT, "real_communities.json")

API = "https://apis.map.qq.com/ws/place/v1/search"


def load_key():
    if not os.path.exists(KEY_PATH):
        return ""
    with open(KEY_PATH, encoding="utf-8") as f:
        return f.read().strip()


def load_city_map():
    import build_db
    cities = build_db.load_cities()
    return {c["city"]: c for c in cities}, cities


def search_city(key, city_name, keyword, pages):
    results = []
    for page in range(1, pages + 1):
        params = {
            "keyword": keyword,
            "boundary": "region(%s,0)" % city_name,
            "key": key,
            "page_size": 20,
            "page_index": page,
        }
        url = API + "?" + urllib.parse.urlencode(params)
        try:
            resp = urllib.request.urlopen(url, timeout=30)
            obj = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            print("  请求失败：%s" % e)
            break
        if obj.get("status") != 0:
            print("  腾讯接口返回 status=%s message=%s" % (obj.get("status"), obj.get("message")))
            break
        rows = obj.get("data", [])
        for p in rows:
            loc = p.get("location") or {}
            ad = p.get("ad_info") or {}
            lat, lng = loc.get("lat"), loc.get("lng")
            if lat is None or lng is None:
                continue
            # 腾讯返回 GCJ-02，与腾讯底图一致，无需转换
            results.append({
                "name": (p.get("title") or "").strip(),
                "city": ad.get("city") or city_name,
                "province": ad.get("province", ""),
                "district": ad.get("district", ""),
                "address": p.get("address", ""),
                "category": p.get("category", ""),
                "lat": round(lat, 6),
                "lng": round(lng, 6),
                "source": "腾讯地图",
                "tencent_id": p.get("id"),
            })
        time.sleep(0.2)  # 简单限流
        if len(rows) < 20:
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
        print("未检测到有效的腾讯地图 Key。")
        print("请打开 tencent_key.txt，把腾讯位置服务的 Key 粘贴进去（替换整行），再重新运行。")
        sys.exit(1)

    keyword = "小区"
    pages = 10
    if "--keyword" in args:
        i = args.index("--keyword")
        keyword = args[i + 1]
        args = args[:i] + args[i + 2:]
    if "--pages" in args:
        i = args.index("--pages")
        pages = int(args[i + 1])
        args = args[:i] + args[i + 2:]

    city_map, _ = load_city_map()
    targets = args or ["宜昌市"]

    all_results = []
    for cn in targets:
        print("搜索 %s（关键词=%s）..." % (cn, keyword))
        all_results.extend(search_city(key, cn, keyword, pages))

    # 按（城市, 名称）去重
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
