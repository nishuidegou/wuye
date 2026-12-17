# -*- coding: utf-8 -*-
"""
通过高德地图地点搜索（POI）校正小区经纬度，并写回 wuye.db。

用法：
    python geocode_fix.py                   # 仅修正“坐标与所属城市明显不符”的记录
    python geocode_fix.py --all-real        # 校正全部真实小区（高德/腾讯/OSM 来源），耗时较长
    python geocode_fix.py --all             # 校正全部记录（含生成样本，可能匹配不到）
    python geocode_fix.py --limit 500       # 最多处理 500 条
    python geocode_fix.py --dry-run         # 只显示将要修改的内容，不写库

说明：
- 使用 amap_key.txt（Web服务 Key）调用高德 place/text 搜索。
- 仅当搜索结果与小区“同名（或高度相似）且同城/同区”时才采纳，避免误改。
- 结果缓存到 geocode_cache.json，重复运行可断点续跑。
"""
import json
import math
import os
import sqlite3
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(ROOT, "wuye.db")
KEY_PATH = os.path.join(ROOT, "amap_key.txt")
CACHE_PATH = os.path.join(ROOT, "geocode_cache.json")
API = "https://restapi.amap.com/v3/place/text"
GEOCODE_API = "https://restapi.amap.com/v3/geocode/geo"


def load_key():
    if not os.path.exists(KEY_PATH):
        return ""
    return open(KEY_PATH, encoding="utf-8").read().strip()


def load_cache():
    if not os.path.exists(CACHE_PATH):
        return {}
    try:
        d = json.load(open(CACHE_PATH, encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_cache(cache):
    tmp = CACHE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    os.replace(tmp, CACHE_PATH)


def norm(s):
    return (s or "").strip().replace("·", "").replace(" ", "")


def haversine_km(lat1, lng1, lat2, lng2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def search_poi(key, name, city):
    params = {
        "key": key,
        "keywords": name,
        "city": city,
        "citylimit": "true",
        "offset": 10,
        "page": 1,
        "extensions": "base",
    }
    url = API + "?" + urllib.parse.urlencode(params)
    resp = urllib.request.urlopen(url, timeout=20)
    obj = json.loads(resp.read().decode("utf-8"))
    if obj.get("status") != "1":
        return {"_error": obj.get("info"), "_infocode": obj.get("infocode")}
    return {"pois": obj.get("pois", [])}


def geocode_address(key, address, city):
    params = {"key": key, "address": address, "city": city}
    url = GEOCODE_API + "?" + urllib.parse.urlencode(params)
    resp = urllib.request.urlopen(url, timeout=20)
    obj = json.loads(resp.read().decode("utf-8"))
    if obj.get("status") != "1":
        return {"_error": obj.get("info")}
    geocodes = obj.get("geocodes") or []
    if not geocodes:
        return {"geocodes": []}
    g = geocodes[0]
    loc = (g.get("location") or "").split(",")
    if len(loc) != 2:
        return {"geocodes": []}
    try:
        lng, lat = float(loc[0]), float(loc[1])
    except ValueError:
        return {"geocodes": []}
    return {"lat": lat, "lng": lng, "level": g.get("level"), "formatted": g.get("formatted_address")}


def pick_best(name, city, district, pois):
    nname = norm(name)
    best = None
    best_score = -1
    for p in pois:
        pname = (p.get("name") or "").strip()
        np = norm(pname)
        loc = (p.get("location") or "").split(",")
        if len(loc) != 2:
            continue
        try:
            lng, lat = float(loc[0]), float(loc[1])
        except ValueError:
            continue
        score = 0
        if np == nname:
            score += 100
        elif nname and (nname in np or np in nname):
            score += 60
        else:
            continue  # 名称不匹配的不采纳
        pcity = p.get("cityname") or ""
        padname = p.get("adname") or ""
        if city and (city == pcity or city.rstrip("市") == pcity.rstrip("市")):
            score += 20
        if district and district == padname:
            score += 20
        # 住宅小区/楼盘类优先
        ptype = p.get("type") or ""
        if "住宅" in ptype or "小区" in ptype or "楼" in ptype:
            score += 10
        if score > best_score:
            best_score = score
            best = {"lat": lat, "lng": lng, "pname": pname, "pcity": pcity, "padname": padname, "ptype": ptype, "score": score}
    return best


def city_mismatch(lat, lng, city, cities):
    # returns (mismatch, nearest_city, dist_km)
    best_c, best_d = None, float("inf")
    for c in cities:
        d = haversine_km(lat, lng, c["lat"], c["lng"])
        if d < best_d:
            best_c, best_d = c, d
    if not best_c:
        return False, None, None
    # mismatch if nearest city differs and is meaningfully closer, or very far from own center
    own = next((c for c in cities if c["city"] == city), None)
    own_d = haversine_km(lat, lng, own["lat"], own["lng"]) if own else None
    mismatch = best_c["city"] != city and (own_d is None or own_d > 30)
    return mismatch, best_c["city"], best_d


def main():
    args = sys.argv[1:]
    dry_run = "--dry-run" in args
    all_real = "--all-real" in args
    all_rows = "--all" in args
    limit = None
    if "--limit" in args:
        limit = int(args[args.index("--limit") + 1])
    offset = 0
    if "--offset" in args:
        offset = int(args[args.index("--offset") + 1])

    key = load_key()
    if not key or "PASTE" in key.upper() or "粘贴" in key:
        print("未检测到有效的高德 Web 服务 Key（amap_key.txt）。")
        sys.exit(1)
    if not os.path.exists(DB_PATH):
        print("未找到 wuye.db，请先运行 python build_db.py")
        sys.exit(1)

    # load city centers for mismatch detection
    import build_db
    cities = build_db.load_cities()

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT id, province, city, district, name, address, lat, lng, source FROM communities ORDER BY id"
    ).fetchall()

    targets = []
    for r in rows:
        r = dict(r)
        if all_rows:
            targets.append(r)
        elif all_real:
            if r["source"] != "生成样本":
                targets.append(r)
        else:
            # default: only obviously mismatched coords
            mismatch, _, _ = city_mismatch(r["lat"], r["lng"], r["city"], cities)
            if mismatch:
                targets.append(r)

    if offset:
        targets = targets[offset:]
    if limit:
        targets = targets[:limit]

    print("候选记录：%d 条（dry_run=%s）" % (len(targets), dry_run))
    cache = load_cache()
    updated = 0
    skipped = 0
    not_found = 0
    errors = 0

    for i, r in enumerate(targets, 1):
        ck = f"{r['city']}|{r['district']}|{r['name']}"
        if ck in cache:
            res = cache[ck]
        else:
            try:
                res = search_poi(key, r["name"], r["city"])
            except Exception as e:
                errors += 1
                print("  [ERR] %s %s: %s" % (r["city"], r["name"], e))
                time.sleep(0.3)
                continue
            cache[ck] = res
            # periodic save
            if i % 20 == 0:
                save_cache(cache)
            time.sleep(0.25)

        if res.get("_error"):
            errors += 1
            if errors <= 5:
                print("  [API] %s %s: %s" % (r["city"], r["name"], res.get("_error")))
            continue

        pois = res.get("pois", [])
        best = pick_best(r["name"], r["city"], r["district"], pois)
        if not best:
            # 对生成样本/未命中POI：回退到地址地理编码（按地址取坐标）
            addr = (r.get("address") or "").strip()
            if addr:
                gck = f"G|{r['city']}|{addr}"
                if gck in cache:
                    g = cache[gck]
                else:
                    try:
                        g = geocode_address(key, addr, r["city"])
                    except Exception:
                        g = {}
                    cache[gck] = g
                if g.get("lat") is not None:
                    best = {"lat": g["lat"], "lng": g["lng"], "pname": g.get("formatted",""), "padname": r.get("district",""), "score": 50}
            if not best:
                not_found += 1
                continue

        # only update if actually different enough (>50m) to avoid churn
        dist = haversine_km(r["lat"], r["lng"], best["lat"], best["lng"])
        if dist < 0.05:
            skipped += 1
            continue

        # safety: don't move a point absurdly far (>50km) unless current was mismatched
        mismatch, _, _ = city_mismatch(r["lat"], r["lng"], r["city"], cities)
        if dist > 50 and not mismatch:
            skipped += 1
            continue

        print("  [FIX] %s/%s %s: (%.6f,%.6f) -> (%.6f,%.6f)  Δ=%.2fkm  <- %s(%s)" % (
            r["city"], r["district"], r["name"], r["lat"], r["lng"],
            best["lat"], best["lng"], dist, best["pname"], best["padname"]))
        if not dry_run:
            conn.execute("UPDATE communities SET lat=?, lng=? WHERE id=?", (best["lat"], best["lng"], r["id"]))
        updated += 1

        if i % 50 == 0:
            if not dry_run:
                conn.commit()
            print("  ...进度 %d/%d, 已更新 %d" % (i, len(targets), updated))

    if not dry_run:
        conn.commit()
        # 将校正后的坐标回写 real_communities.json（真实小区来源的真源）
        rc_path = os.path.join(ROOT, "real_communities.json")
        if os.path.exists(rc_path):
            try:
                rc = json.load(open(rc_path, encoding="utf-8"))
                if isinstance(rc, list):
                    dbrows = conn.execute("SELECT city,district,name,lat,lng,source FROM communities WHERE source!='生成样本'").fetchall()
                    lut = {}
                    for city,district,name,lat,lng,source in dbrows:
                        lut[(city,name)] = (lat,lng,district)
                    changed = 0
                    for item in rc:
                        k=(item.get('city'), item.get('name'))
                        if k in lut:
                            lat,lng,district = lut[k]
                            if item.get('lat')!=lat or item.get('lng')!=lng:
                                item['lat']=lat; item['lng']=lng; changed+=1
                            if not item.get('district') and district:
                                item['district']=district
                    if changed:
                        with open(rc_path,'w',encoding='utf-8') as f:
                            json.dump(rc, f, ensure_ascii=False, indent=2)
                        print("已同步更新 real_communities.json：%d 条坐标" % changed)
            except Exception as e:
                print("回写 real_communities.json 失败：%s" % e)
    save_cache(cache)
    conn.close()
    print("完成：候选 %d，更新 %d，未匹配 %d，跳过 %d，错误 %d" % (len(targets), updated, not_found, skipped, errors))
    if dry_run:
        print("（dry-run 未写入数据库）")


if __name__ == "__main__":
    main()
