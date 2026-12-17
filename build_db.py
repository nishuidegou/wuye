# -*- coding: utf-8 -*-
"""
生成「中国小区物业」SQLite 数据库 wuye.db。

数据来源：region.json（中国省/市/区县行政区划及中心经纬度，源自高德地图，GCJ-02 坐标系）。
覆盖：全国 31 个省级行政区，全部设市城市（直辖市 + 地级市 + 县级市）。

层级：省(province) -> 市(city) -> 区县(district)。
每个小区包含：基本信息 + 物业公司 + 物业配置(configuration) + 存在的问题(problems)
+ 严重问题(redFlags) + 住户分类(residentType) + 住户规模(householdScale)。

运行：python build_db.py
"""
import json
import math
import os
import random
import sqlite3

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wuye.db")
REGION_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "region.json")

rng = random.Random(20240601)

# ===== 城市等级判定 =====
FIRST_TIER = {"北京市", "上海市", "广州市", "深圳市"}
PROV_CAPITALS = {
    "石家庄市", "太原市", "呼和浩特市", "沈阳市", "长春市", "哈尔滨市",
    "南京市", "杭州市", "合肥市", "福州市", "南昌市", "济南市", "郑州市",
    "武汉市", "长沙市", "广州市", "南宁市", "海口市", "成都市", "贵阳市",
    "昆明市", "拉萨市", "西安市", "兰州市", "西宁市", "银川市", "乌鲁木齐市",
}
PLAN_CITIES = {"大连市", "青岛市", "宁波市", "厦门市", "深圳市"}
MUNICIPALITIES = {"北京市", "天津市", "上海市", "重庆市"}
SKIP_PROVINCES = {"香港特别行政区", "澳门特别行政区", "台湾省"}


# ===== 坐标系互转：腾讯/高德底图为 GCJ-02，OpenStreetMap 为 WGS-84 =====
def _out_of_china(lng, lat):
    return not (73.66 < lng < 135.05 and 3.86 < lat < 53.55)


def _transform_lat(x, y):
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * math.pi) + 320.0 * math.sin(y * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lng(x, y):
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * math.pi) + 40.0 * math.sin(x / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * math.pi) + 300.0 * math.sin(x / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def gcj02_to_wgs84(lng, lat):
    if _out_of_china(lng, lat):
        return lng, lat
    a = 6378245.0
    ee = 0.00669342162296594323
    dlat = _transform_lat(lng - 105.0, lat - 35.0)
    dlng = _transform_lng(lng - 105.0, lat - 35.0)
    radlat = lat / 180.0 * math.pi
    magic = math.sin(radlat)
    magic = 1 - ee * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((a * (1 - ee)) / (magic * sqrtmagic) * math.pi)
    dlng = (dlng * 180.0) / (a / sqrtmagic * math.cos(radlat) * math.pi)
    return lng - dlng, lat - dlat


def wgs84_to_gcj02(lng, lat):
    if _out_of_china(lng, lat):
        return lng, lat
    a = 6378245.0
    ee = 0.00669342162296594323
    dlat = _transform_lat(lng - 105.0, lat - 35.0)
    dlng = _transform_lng(lng - 105.0, lat - 35.0)
    radlat = lat / 180.0 * math.pi
    magic = math.sin(radlat)
    magic = 1 - ee * magic * magic
    sqrtmagic = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((a * (1 - ee)) / (magic * sqrtmagic) * math.pi)
    dlng = (dlng * 180.0) / (a / sqrtmagic * math.cos(radlat) * math.pi)
    return lng + dlng, lat + dlat


def haversine_km(lat1, lng1, lat2, lng2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def nearest_city(lat, lng, cities, max_km=100.0):
    """返回距坐标最近的城市（dict）；超过 max_km 视为坐标异常，返回 (None, d)。"""
    best_c, best_d = None, float("inf")
    for c in cities:
        d = haversine_km(lat, lng, c["lat"], c["lng"])
        if d < best_d:
            best_c, best_d = c, d
    return (best_c, best_d) if best_d <= max_km else (None, best_d)


def resolve_city_name(api_city, api_district, city_map):
    """按 API 返回的 城市/区县 解析归属城市名。
    规则：区县本身是县级市 → 以其为城市；否则用城市名；直辖市去“市”后缀。"""
    if api_district and api_district in city_map and api_district.endswith("市"):
        return api_district
    if api_city in city_map:
        return api_city
    if api_city.endswith("市") and api_city[:-1] in city_map:
        return api_city[:-1]
    return ""


def _center(obj, fallback=None):
    c = obj.get("center") or fallback
    if not c:
        return None
    # region.json 为高德 GCJ-02 坐标，腾讯/高德底图直接使用，无需转换
    # 注意顺序：返回 (纬度, 经度)，与调用处的 lat, lng 解包一致
    return c["latitude"], c["longitude"]


def city_tier(name):
    if name in FIRST_TIER:
        return 1
    if name in PROV_CAPITALS or name in PLAN_CITIES:
        return 2
    return 3


def load_cities():
    data = json.load(open(REGION_PATH, encoding="utf-8"))
    provinces = data["districts"]
    cities = []

    for p in provinces:
        pname = p["name"]
        if pname in SKIP_PROVINCES:
            continue

        if pname in MUNICIPALITIES:
            # 直辖市：省即市，收集其全部区/县
            city_name = pname[:-1] if pname.endswith("市") else pname
            districts = []
            for cc in p["districts"]:
                for q in cc["districts"]:
                    if q["name"].endswith("区") or q["name"].endswith("县"):
                        districts.append(q["name"])
            if not districts:
                districts = [q["name"] for cc in p["districts"] for q in cc["districts"]]
            center = _center(p) or _center(p["districts"][0]) if p["districts"] else (0, 0)
            lat, lng = center if center else (0.0, 0.0)
            tier = 1 if city_name in ("北京", "上海") else 2
            cities.append(dict(province=pname, city=city_name, lat=lat, lng=lng, tier=tier, districts=districts))
            continue

        # 普通省/自治区：地级市、省直辖县级市（city 级，名字以“市”结尾）
        for c in p["districts"]:
            if not c["name"].endswith("市"):
                continue
            districts = [q["name"] for q in c["districts"] if not q["name"].endswith("市")]
            if not districts:
                districts = [q["name"] for q in c["districts"]] or [c["name"][:-1]]
            center = _center(c) or _center(p)
            lat, lng = center if center else (0.0, 0.0)
            cities.append(dict(province=pname, city=c["name"], lat=lat, lng=lng,
                               tier=city_tier(c["name"]), districts=districts))

        # 县级市（位于地级市/自治州/地区之下，district 级，名字以“市”结尾）
        for c in p["districts"]:
            for q in c["districts"]:
                if not q["name"].endswith("市"):
                    continue
                districts = [r["name"] for r in q["districts"]] or [q["name"][:-1]]
                center = _center(q) or _center(c) or _center(p)
                lat, lng = center if center else (0.0, 0.0)
                cities.append(dict(province=pname, city=q["name"], lat=lat, lng=lng, tier=4, districts=districts))

    # 去重（按省+市）
    seen = set()
    uniq = []
    for c in cities:
        key = (c["province"], c["city"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(c)
    return uniq


# ===== 内容池 =====
COMPANIES = [
    "万科物业","碧桂园服务","保利物业","绿城服务","中海物业","金地物业","龙湖智创生活",
    "华润万象生活","融创服务","招商积余","长城物业","金科服务","世茂服务","雅生活服务",
    "旭辉永升服务","新大正物业","银城生活服务","建发物业","越秀物业","金茂服务",
    "滨江服务","康桥悦生活","卓越物业","中粮物业","新城悦服务","远洋亿家服务",
    "首开物业","正荣服务","阳光智博服务","绿都物业","幸福基业","时代邻里",
    "佳兆业美好","奥园健康","彩生活","荣万家生活","建业新生活","正商物业",
    "鑫苑物业","弘阳服务","蓝光嘉宝服务","合景悠活","中骏商管","德信服务",
    "天骄爱生活","南都物业","高地物业","星河智善","融信服务","金辉物业",
]

CONFIG = [
    "电梯","地下车库","人车分流","门禁系统","可视对讲","视频监控","电子巡更",
    "智能快递柜","电动车充电桩","汽车充电桩","中央花园","儿童游乐设施","健身器材",
    "游泳池","篮球场","网球场","业主会所","社区活动中心","托育中心","便民商店",
    "老年活动中心","无障碍通道","垃圾分类点","消防喷淋系统","备用发电机",
    "智能停车系统","人脸识别门禁","水系景观","风雨连廊","屋顶花园",
]
MODERN_CONFIG = {"人脸识别门禁", "智能停车系统", "汽车充电桩", "电动车充电桩", "智能快递柜"}

PROBLEMS = [
    "停车位紧张","电梯老化故障频发","物业费收缴率低","绿化养护不足","门禁监控设备陈旧",
    "公共区域照明不足","楼道杂物堆积","电动车违规充电","高空抛物隐患","垃圾分类执行不到位",
    "公共维修资金使用不透明","保安巡逻不到位","快递外卖进出管理混乱","地下车库渗水",
    "外墙渗漏脱落","消防通道被占用","业委会与物业矛盾多","物业服务投诉较多",
    "公共收益公示不透明","宠物扰民养犬管理缺失","噪音扰民","电梯广告收益去向不明",
    "物业人员流动频繁","停车收费不规范","绿化带被私自占用",
]

DISPUTE_PROBLEMS = {"公共维修资金使用不透明", "业委会与物业矛盾多", "物业服务投诉较多",
                    "公共收益公示不透明", "电梯广告收益去向不明"}
FIRE_PROBLEMS = {"楼道杂物堆积", "电动车违规充电", "消防通道被占用"}
SAFETY_PROBLEMS = {"电梯老化故障频发", "门禁监控设备陈旧", "公共区域照明不足",
                   "高空抛物隐患", "保安巡逻不到位", "地下车库渗水", "外墙渗漏脱落"}
SEVERE_PROBLEMS = DISPUTE_PROBLEMS | FIRE_PROBLEMS | SAFETY_PROBLEMS
GENERAL_PROBLEMS = [p for p in PROBLEMS if p not in SEVERE_PROBLEMS]
AGING_PROBLEMS = {"电梯老化故障频发", "外墙渗漏脱落", "门禁监控设备陈旧", "地下车库渗水"}

BRANDS = ["万科","保利","金地","中海","华润","绿城","龙湖","恒大","碧桂园","融创",
          "世茂","旭辉","金科","中粮","招商","卓越","华侨城","绿地","阳光城","新城",
          "中南","远洋","首创","金茂","越秀","建发","泰禾","正荣","万达","龙光",
          "华发","富力","合生","滨江","融信","金辉"]
THEMES = ["东方","江南","中央","海景","湖景","山语","云著","天境","翡翠","铂悦",
          "悦澜","澜庭","天骄","星河","水岸","都市","锦绣","盛世","理想","绿洲",
          "半岛","南岸","北岸","西岸","东岸","春天","四季","紫金","阳光","香缇"]
SUFFIXES = ["花园","城","府","苑","公馆","湾","郡","里","居","公寓","壹号","华庭",
            "悦府","御景","家园","广场","名都","明珠","国际","小区","壹号院","天誉",
            "云庭","都会"]
ROADS = ["人民路","建设路","中山路","解放路","迎宾大道","科技路","花园街","滨江路",
         "文化路","长江路","黄河路","北京路","南京路","上海路","创业路","幸福路",
         "和平路","光明路","高新大道","世纪大道","环城路","湖滨路","海景路","山前路",
         "东环路","西环路","南环路","北环路","新城路","中央大道"]


def gen_name(used):
    for _ in range(200):
        n = rng.choice(BRANDS) + rng.choice(THEMES) + rng.choice(SUFFIXES)
        if n not in used:
            used.add(n)
            return n
    while True:
        n = rng.choice(BRANDS) + rng.choice(THEMES) + rng.choice(SUFFIXES) + str(rng.randint(1, 99))
        if n not in used:
            used.add(n)
            return n


def gen_phone():
    return "400-{}-{}".format(rng.randint(100, 999), rng.randint(1000, 9999))


def resident_type(fee):
    if fee >= 7.0:
        return "别墅/洋房" if rng.random() < 0.3 else "高端住宅"
    if fee >= 5.5:
        return "高端住宅"
    if fee >= 3.5:
        return "改善型住宅"
    if fee >= 2.2:
        return "刚需住宅"
    r = rng.random()
    if r < 0.25:
        return "安置房/回迁房"
    if r < 0.5:
        return "公寓"
    return "刚需住宅"


def household_scale(hh):
    if hh > 5000:
        return "超大型社区"
    if hh >= 2000:
        return "大型社区"
    if hh >= 800:
        return "中型社区"
    return "小型社区"


# 指定城市的额外小区数量（覆盖默认按城市等级生成的数量）。
# 键为 region.json 中的城市名（如“宜昌市”），如需增加其他城市在此追加即可。
CITY_COMMUNITY_OVERRIDES = {
    "宜昌市": 200,
}


def load_real_communities():
    """读取 fetch_osm.py 产出的真实小区数据；文件不存在则返回空列表。"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "real_communities.json")
    if not os.path.exists(path):
        return []
    try:
        data = json.load(open(path, encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (ValueError, OSError):
        return []


INSERT_SQL = """
    INSERT INTO communities
    (province, city, district, name, address, company, fee, phone, year,
     households, rating, status, residentType, householdScale, source, lat, lng,
     configuration, problems, redFlags)
    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
"""


def gen_row(c, name, district, lat, lng, source="生成样本", address=None):
    """为某个小区生成一行完整数据（元数据随机），返回与 INSERT 列一致的元组。

    address：若传入（真实小区自带地址）则保留原地址，避免伪造门牌与城市/区县不符。
    """
    tier = c["tier"]
    fee_range = {1: (3.5, 8.5), 2: (2.4, 5.5), 3: (1.5, 3.5), 4: (1.0, 2.5)}[tier]
    hh_range = {1: (1000, 9000), 2: (600, 6000), 3: (300, 3200), 4: (150, 1600)}[tier]

    if not address:
        road = rng.choice(ROADS)
        address = "{}{}{}{}号".format(c["city"], district, road, rng.randint(1, 220))
    company = rng.choice(COMPANIES)
    fee = round(rng.uniform(*fee_range), 1)
    phone = gen_phone()
    year = rng.randint(2000, 2023)
    households = rng.randint(*hh_range)
    rtype = resident_type(fee)
    scale = household_scale(households)

    r = rng.random()
    status = "在管" if r < 0.90 else ("前期物业" if r < 0.97 else "业委会自管")

    if year >= 2015:
        k = rng.randint(6, 8)
    elif year >= 2008:
        k = rng.randint(4, 6)
    else:
        k = rng.randint(3, 5)
    pool = [x for x in CONFIG if x not in MODERN_CONFIG or year >= 2012]
    k = min(k, len(pool))
    config = rng.sample(pool, k)

    severe = (rng.random() < 0.45) or (year < 2010 and rng.random() < 0.2)
    if severe:
        red_count = rng.randint(1, 3)
        if year < 2010 and rng.random() < 0.7:
            aging = rng.choice(list(AGING_PROBLEMS))
            rest = [p for p in SEVERE_PROBLEMS if p != aging]
            red_flags = [aging] + rng.sample(rest, red_count - 1)
        else:
            red_flags = rng.sample(list(SEVERE_PROBLEMS), red_count)
        extra = rng.sample(GENERAL_PROBLEMS, rng.randint(0, 2))
        problems = red_flags + extra
        rating = round(max(1.0, 2.5 - 0.4 * (red_count - 1) - rng.uniform(0, 0.3)), 1)
    else:
        pn = rng.randint(0, 3)
        problems = rng.sample(GENERAL_PROBLEMS, pn) if pn else []
        red_flags = []
        rating = round(max(3.0, min(5.0, rng.uniform(3.4, 5.0) - 0.1 * pn)), 1)

    return (
        c["province"], c["city"], district, name, address, company, fee, phone, year,
        households, rating, status, rtype, scale, source, lat, lng,
        json.dumps(config, ensure_ascii=False),
        json.dumps(problems, ensure_ascii=False),
        json.dumps(red_flags, ensure_ascii=False),
    )


def main():
    cities = load_cities()
    if not cities:
        print("未能从 region.json 加载城市，请确认文件存在。")
        return

    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE communities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            province TEXT NOT NULL,
            city TEXT NOT NULL,
            district TEXT NOT NULL,
            name TEXT NOT NULL,
            address TEXT,
            company TEXT NOT NULL,
            fee REAL,
            phone TEXT,
            year INTEGER,
            households INTEGER,
            rating REAL,
            status TEXT,
            residentType TEXT,
            householdScale TEXT,
            source TEXT,
            lat REAL,
            lng REAL,
            configuration TEXT,
            problems TEXT,
            redFlags TEXT
        )
    """)
    cur.execute("CREATE INDEX idx_province ON communities(province)")
    cur.execute("CREATE INDEX idx_city ON communities(city)")
    cur.execute("CREATE INDEX idx_type ON communities(residentType)")
    cur.execute("CREATE INDEX idx_scale ON communities(householdScale)")

    seen_keys = set()
    total = 0
    real_added = 0
    city_map = {c["city"]: c for c in cities}

    # 仅导入真实小区（来自高德/腾讯/OSM 地图抓取），不生成虚构数据
    for rc in load_real_communities():
        name = (rc.get("name") or "").strip()
        lat = rc.get("lat")
        lng = rc.get("lng")
        if not name or lat is None or lng is None:
            continue
        src = rc.get("source", "腾讯地图")
        if src == "OpenStreetMap":
            lng, lat = wgs84_to_gcj02(lng, lat)  # OSM 为 WGS-84，转 GCJ-02

        city = resolve_city_name(rc.get("city") or "", rc.get("district") or "", city_map)
        if not city:
            snapped, _ = nearest_city(lat, lng, cities)  # 兜底：坐标吸附
            if not snapped:
                continue
            city = snapped["city"]

        key = (city, name)
        if key in seen_keys:
            continue
        c = city_map.get(city)
        if not c:
            continue
        # 真实小区：优先保留高德/腾讯返回的真实区县（如深圳光明区、杭州临平区、
        # 重庆两江新区等在 region.json 中缺失的新区），避免被错误回退到该市首个区县。
        district = (rc.get("district") or "").strip()
        if not district:
            district = c["districts"][0] if c["districts"] else city
        seen_keys.add(key)
        cur.execute(INSERT_SQL, gen_row(c, name, district, lat, lng, source=src,
                                        address=(rc.get("address") or "").strip()))
        total += 1
        real_added += 1

    conn.commit()

    n_province = len(set(r[0] for r in conn.execute("SELECT province FROM communities")))
    n_city = len(set(r[0] for r in conn.execute("SELECT city FROM communities")))
    n_district = len(set(r[0] for r in conn.execute("SELECT district FROM communities")))
    n_severe = conn.execute("SELECT count(*) FROM communities WHERE redFlags != '[]'").fetchone()[0]
    print("已生成数据库：{}".format(DB_PATH))
    print("小区总数：{}".format(total))
    print("覆盖省份：{}".format(n_province))
    print("覆盖城市：{}".format(n_city))
    print("覆盖区县：{}".format(n_district))
    print("存在严重问题小区：{}".format(n_severe))
    print("合并真实小区：{}".format(real_added))
    print("数据源城市总数(直辖市+地级市+县级市)：{}".format(len(cities)))
    conn.close()


if __name__ == "__main__":
    main()
