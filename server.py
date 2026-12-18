# -*- coding: utf-8 -*-
"""
小区物业地图本地服务：从 SQLite 读取数据，向前端提供 JSON 接口。
仅依赖 Python 标准库（http.server + sqlite3），无需安装第三方包。
运行：python server.py   （默认端口 8765，可用 python server.py 9000 指定端口）
访问：http://127.0.0.1:8765
"""
import json
import os
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(ROOT, "wuye.db")
INDEX_PATH = os.path.join(ROOT, "index.html")
KEY_PATH = os.path.join(ROOT, "tencent_key.txt")
AMAP_KEY_PATH = os.path.join(ROOT, "amap_js_key.txt")  # 高德「Web端(JS API)」Key，用于底图
AMAP_SEC_PATH = os.path.join(ROOT, "amap_js_security.txt")  # 高德 JS API 安全密钥(jscode)，可选


def _load_key(path):
    """读取地图 Key；缺失或仍是占位符时返回空串。"""
    if not os.path.exists(path):
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            k = f.read().strip()
    except OSError:
        return ""
    if not k or "PASTE" in k.upper() or "粘贴" in k or "你的" in k:
        return ""
    return k


def load_tencent_key():
    return _load_key(KEY_PATH)


def load_amap_key():
    return _load_key(AMAP_KEY_PATH)


def load_amap_security():
    return _load_key(AMAP_SEC_PATH)


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def load_communities():
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, province, city, district, name, address, company, fee, phone, year, "
        "households, rating, status, residentType, householdScale, source, lat, lng, configuration, problems, redFlags "
        "FROM communities ORDER BY id"
    ).fetchall()
    conn.close()
    result = []
    for r in rows:
        d = dict(r)
        d["configuration"] = _parse_list(d["configuration"])
        d["problems"] = _parse_list(d["problems"])
        d["redFlags"] = _parse_list(d["redFlags"])
        result.append(d)
    return result


def _parse_list(raw):
    if not raw:
        return []
    try:
        v = json.loads(raw)
        return v if isinstance(v, list) else [v]
    except (ValueError, TypeError):
        return [x.strip() for x in str(raw).split(";") if x.strip()]


def update_fee(community_id, fee):
    conn = get_conn()
    cur = conn.execute("UPDATE communities SET fee = ? WHERE id = ?", (fee, community_id))
    conn.commit()
    changed = cur.rowcount
    conn.close()
    return changed > 0


class Handler(BaseHTTPRequestHandler):
    server_version = "WuyeMap/1.0"

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        try:
            if path == "/api/communities":
                self._json(load_communities())
            elif path == "/api/config":
                self._json({"amapKey": load_amap_key(), "amapSecurityJsCode": load_amap_security(), "tencentKey": load_tencent_key()})
            elif path in ("/", "/index.html"):
                self._file(INDEX_PATH, "text/html; charset=utf-8")
            else:
                self.send_error(404, "Not Found")
        except BrokenPipeError:
            pass

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            parts = [p for p in path.split("/") if p]
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "communities" and parts[3] == "fee":
                try:
                    cid = int(parts[2])
                except ValueError:
                    self._json({"ok": False, "error": "invalid id"}, status=400)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8") or "{}")
                except (ValueError, UnicodeDecodeError):
                    self._json({"ok": False, "error": "invalid json"}, status=400)
                    return
                fee = payload.get("fee")
                try:
                    fee = round(float(fee), 2)
                except (TypeError, ValueError):
                    self._json({"ok": False, "error": "invalid fee"}, status=400)
                    return
                if fee < 0 or fee > 9999:
                    self._json({"ok": False, "error": "fee out of range"}, status=400)
                    return
                if not update_fee(cid, fee):
                    self._json({"ok": False, "error": "not found"}, status=404)
                    return
                self._json({"ok": True, "id": cid, "fee": fee})
            else:
                self.send_error(404, "Not Found")
        except BrokenPipeError:
            pass

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, filepath, ctype):
        with open(filepath, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        # 简洁日志
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    if not os.path.exists(DB_PATH):
        print("未找到 %s，请先运行：python build_db.py" % DB_PATH)
        sys.exit(1)

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print("小区物业地图服务已启动")
    print("请用浏览器打开：http://127.0.0.1:%d" % port)
    print("数据接口：http://127.0.0.1:%d/api/communities" % port)
    print("按 Ctrl+C 停止服务")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务已停止")
        server.server_close()


if __name__ == "__main__":
    main()
