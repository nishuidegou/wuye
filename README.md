# 中国小区物业地图

左侧物业信息列表 + 右侧交互式地图，数据存储在 SQLite 中，由本地服务提供接口。

## 免责声明

- 本项目数据来源于网络公开信息（地图 POI 搜索结果等），仅供学习与展示使用。
- 小区名称、地址、坐标及物业相关字段可能存在缺失、错误或过时情况，**不保证真实性、准确性、完整性或时效性**。
- 物业公司、物业费、电话、评分、问题等信息为示例/整理信息，不构成任何事实认定或法律依据。
- 如需用于实际决策或对外发布，请以官方渠道及实地核实为准。

## 文件说明

| 文件 | 作用 |
| --- | --- |
| `region.json` | 中国省/市/区县行政区划及中心经纬度（公开数据，高德 GCJ-02） |
| `tencent_key.txt` | 腾讯位置服务 Web API Key（单独存放，替换内容即可） |
| `fetch_tencent.py` | 通过腾讯地图搜索真实小区（名字+坐标），产出 `real_communities.json` |
| `amap_js_key.txt` | 高德「Web端（JS API）」Key，用于网页底图（单独存放） |
| `amap_key.txt` | 高德「Web服务」Key，用于抓取小区数据（单独存放） |
| `fetch_amap.py` | 通过高德地图搜索真实小区（住宅区 POI，数据最全） |
| `fetch_osm.py` | （备用）通过 OpenStreetMap Overpass 搜索真实小区，无需 key |
| `build_db.py` | 读取 `region.json` 生成 SQLite 数据库 `wuye.db`，并自动合并 `real_communities.json` |
| `server.py` | 本地 Web 服务（仅用 Python 标准库），读取 SQLite 并提供 `/api/communities` 接口 |
| `wuye.db` | SQLite 数据库（小区、物业公司、配置、问题等字段） |
| `index.html` | 前端页面（腾讯地图 GL + 左侧列表） |

## 运行

```bash
# 1. 首次或需重新生成数据时（可选，wuye.db 已随附）
python build_db.py

# 2. 启动服务（默认端口 8765）
python server.py

# 3. 浏览器打开
#    http://127.0.0.1:8765
```

指定端口：`python server.py 9000`

> 高德一个 Key 只能选一种服务平台，因此需要两个 Key：
> - `amap_js_key.txt` → 创建时选「Web端（JS API）」，用于网页底图；
> - `amap_key.txt` → 创建时选「Web服务」，用于 `fetch_amap.py` 抓小区数据。
> 两个 Key 的域名白名单都需包含 `localhost` / `127.0.0.1`，填入后重启 `server.py` 即可。

### 可选：用腾讯地图搜索真实小区

1. 打开 `tencent_key.txt`，把腾讯位置服务的 Web API Key 粘贴进去（替换整行）。
2. 运行：

```bash
python fetch_tencent.py 宜昌市 武汉市         # 默认抓取宜昌市，可多城市
python fetch_tencent.py --keyword 花园 --pages 5 宜昌市
python fetch_tencent.py --list                # 列出全部城市名

# 重新生成数据库，build_db.py 会自动合并 real_communities.json
python build_db.py
```

> 无 key 时也可用 `python fetch_osm.py` 走 OpenStreetMap Overpass（免费、无需 key，但覆盖较少）。

### 可选：用高德地图搜索真实小区（数据最全）

1. 打开 `amap_key.txt`，粘贴高德开放平台的 Web 服务 Key（免费申请）。
2. 运行：

```bash
python fetch_amap.py 宜昌市 武汉市             # 默认抓取宜昌市，可多城市
python fetch_amap.py --types 120302 --pages 20 宜昌市   # 120302=住宅小区
python build_db.py                           # 自动合并
```

## 数据说明

- 当前内置 **9161 个真实小区**（高德地图 9141 + 腾讯地图 20），覆盖 **29 个省级行政区**、**66 座城市**、**315 个区县**。已删除虚构样本数据。
- **数据来源**：小区名称/地址/坐标来自地图 POI 搜索（`fetch_amap.py` / `fetch_tencent.py` / `fetch_osm.py`），写入 `real_communities.json` 后由 `build_db.py` 导入 `wuye.db`。
- **坐标校正**：运行 `python geocode_fix.py --all-real` 可通过高德地图搜索按名称+城市重新校正经纬度，并同步回写 `real_communities.json` 与 `wuye.db`（带缓存，支持断点续跑）。
- **归属纠偏**：按 API 返回的「省/市/区县」确定归属，县级市单独成市；原始地址与区县原样保留（含 region.json 未收录的新区，如光明区/两江新区/临平区等）。
- **物业字段说明**：物业公司/物业费/电话/建成年代/户数/评分/在管状态/配置/问题等为模型生成的示例属性（非权威物业档案），用于展示；如需真实物业档案需另行接入权威数据源。
- 坐标系：GCJ-02（高德/腾讯一致）；底图使用高德地图 JS API。

## 数据结构（wuye.db → communities 表）

| 字段 | 说明 |
| --- | --- |
| province / city / district | 省 / 市 / 区县（三级层级） |
| name / address | 小区名、地址 |
| company | 物业公司 |
| fee | 物业费（元/㎡·月） |
| phone | 物业电话 |
| year / households | 建成年份、户数 |
| rating / status | 评分（1-5）、在管状态 |
| residentType | 住户分类（高端/改善/刚需/安置/公寓/别墅） |
| householdScale | 住户规模（超大型/大型/中型/小型） |
| source | 信息来源（生成样本 / 腾讯地图 / 高德地图 / OpenStreetMap） |
| lat / lng | 经纬度（GCJ-02，腾讯/高德坐标系） |
| configuration | 物业配置（JSON 数组） |
| problems | 存在的问题（JSON 数组） |
| redFlags | 严重问题（业主/业委会纠纷、消防、安全，JSON 数组） |

## 技术栈

- 前端：原生 HTML/CSS/JS + 高德地图 JavaScript API 2.0（底图 / 标记 / 信息窗 / 点聚合）
- 后端：Python 标准库 `http.server` + `sqlite3`（无需安装第三方依赖）
- 坐标系：GCJ-02（腾讯/高德）
- 真实小区：腾讯位置服务 Web API（`fetch_tencent.py`）/ 高德 Web 服务 API（`fetch_amap.py`）
