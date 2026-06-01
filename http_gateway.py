#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S7-1500 HTTP 网关
==================
作为 LabVIEW 与 S7-1500 模拟服务器之间的桥梁。
LabVIEW 通过 HTTP 请求读写 PLC 数据，无需安装任何 S7 协议库。

运行方式:
  1. 先启动 s7_monitor.py（或 s7_server.py）
  2. 再运行本脚本: python http_gateway.py
  3. LabVIEW 访问 http://笔记本A_IP:8080

API:
  GET  /api/read?db=1&offset=0&size=32&dtype=raw    -> 返回原始字节 (hex)
  GET  /api/read?db=1&offset=2&dtype=real           -> 返回单个 REAL 值
  GET  /api/read?db=1&offset=6&dtype=real           -> 返回单个 REAL 值
  GET  /api/read?db=1&offset=26&dtype=int           -> 返回单个 INT 值
  GET  /api/read?db=1&offset=28&dtype=dint          -> 返回单个 DINT 值
  GET  /api/read?db=1&offset=0&bit=0&dtype=bool     -> 返回单个 Bool 值

  POST /api/write   JSON Body:
    {"db": 1, "offset": 2, "dtype": "real", "value": 35.5}
    {"db": 1, "offset": 0, "bit": 0, "dtype": "bool", "value": true}
    {"db": 1, "offset": 26, "dtype": "int", "value": 1500}
    {"db": 1, "offset": 28, "dtype": "dint", "value": 9999}

  GET  /api/db1   -> 直接返回 DB1 所有关键字段的 JSON
"""

import struct
import json
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

import snap7
from snap7.client import Client

# 连接本地 S7 服务器
PLC_IP = "127.0.0.1"
PLC_RACK = 0
PLC_SLOT = 0
PORT = 8080


def get_client():
    """创建并连接到本地 S7 服务器的客户端"""
    client = Client()
    client.connect(PLC_IP, PLC_RACK, PLC_SLOT)
    return client


def read_value(client, db, offset, dtype, bit=None):
    """读取指定类型的数据"""
    if dtype == "bool":
        data = client.db_read(db, offset, 1)
        return bool(data[0] & (1 << bit))
    elif dtype == "int":
        data = client.db_read(db, offset, 2)
        return struct.unpack_from(">h", data, 0)[0]
    elif dtype == "dint":
        data = client.db_read(db, offset, 4)
        return struct.unpack_from(">i", data, 0)[0]
    elif dtype == "real":
        data = client.db_read(db, offset, 4)
        return struct.unpack_from(">f", data, 0)[0]
    elif dtype == "raw":
        size = bit or 32  # bit 参数复用为 size
        return client.db_read(db, offset, size).hex()
    else:
        raise ValueError(f"未知数据类型: {dtype}")


def write_value(client, db, offset, dtype, value, bit=None):
    """写入指定类型的数据"""
    if dtype == "bool":
        data = client.db_read(db, offset, 1)
        if value:
            data[0] |= (1 << bit)
        else:
            data[0] &= ~(1 << bit)
        client.db_write(db, offset, data)
    elif dtype == "int":
        buf = struct.pack(">h", int(value))
        client.db_write(db, offset, buf)
    elif dtype == "dint":
        buf = struct.pack(">i", int(value))
        client.db_write(db, offset, buf)
    elif dtype == "real":
        buf = struct.pack(">f", float(value))
        client.db_write(db, offset, buf)
    else:
        raise ValueError(f"未知数据类型: {dtype}")


class APIHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # 关闭默认日志打印

    def _send_json(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _send_error(self, msg, status=400):
        self._send_json({"success": False, "error": msg}, status)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)

        # 提取参数（取第一个值）
        def p(name, default=None):
            v = params.get(name, [default])
            return v[0] if v[0] is not None else default

        try:
            client = get_client()

            if path == "/api/read":
                db = int(p("db", 1))
                offset = int(p("offset", 0))
                dtype = p("dtype", "raw").lower()
                bit = int(p("bit", 0)) if p("bit") else None

                value = read_value(client, db, offset, dtype, bit)
                self._send_json({
                    "success": True,
                    "db": db, "offset": offset, "dtype": dtype, "value": value
                })

            elif path == "/api/db1":
                # 直接返回 DB1 关键字段解析后的 JSON
                db1 = client.db_read(1, 0, 32)
                self._send_json({
                    "success": True,
                    "data": {
                        "DBX0.0_运行标志": bool(db1[0] & 0x01),
                        "DBX0.1_自动模式": bool(db1[0] & 0x02),
                        "DBX0.2_故障标志": bool(db1[0] & 0x04),
                        "DBD2_温度设定值": struct.unpack_from(">f", db1, 2)[0],
                        "DBD6_温度实际值": struct.unpack_from(">f", db1, 6)[0],
                        "DBD10_压力设定值": struct.unpack_from(">f", db1, 10)[0],
                        "DBD14_压力实际值": struct.unpack_from(">f", db1, 14)[0],
                        "DBD18_流量瞬时值": struct.unpack_from(">f", db1, 18)[0],
                        "DBD22_累积流量": struct.unpack_from(">i", db1, 22)[0],
                        "DBW26_电机转速": struct.unpack_from(">h", db1, 26)[0],
                        "DBD28_产品计数": struct.unpack_from(">i", db1, 28)[0],
                    }
                })

            elif path == "/":
                self._send_json({
                    "msg": "S7-1500 HTTP 网关运行中",
                    "apis": [
                        "GET /api/read?db=1&offset=2&dtype=real",
                        "GET /api/read?db=1&offset=0&bit=0&dtype=bool",
                        "POST /api/write (JSON body)",
                        "GET /api/db1"
                    ]
                })

            else:
                self._send_error("未知接口", 404)

            client.disconnect()
            client.destroy()

        except Exception as e:
            self._send_error(str(e), 500)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path != "/api/write":
            self._send_error("未知接口", 404)
            return

        try:
            content_len = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_len).decode("utf-8")
            req = json.loads(body)

            db = int(req.get("db", 1))
            offset = int(req["offset"])
            dtype = req["dtype"].lower()
            value = req["value"]
            bit = req.get("bit")

            client = get_client()
            write_value(client, db, offset, dtype, value, bit)
            client.disconnect()
            client.destroy()

            self._send_json({
                "success": True,
                "msg": f"已写入 DB{db} 偏移 {offset} = {value}"
            })

        except Exception as e:
            self._send_error(str(e), 500)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()


def main():
    server = HTTPServer(("0.0.0.0", PORT), APIHandler)
    print(f"=" * 60)
    print(" S7-1500 HTTP 网关已启动")
    print(f"=" * 60)
    print(f"监听地址: http://0.0.0.0:{PORT}")
    print(f"S7 后端 : {PLC_IP}:102 (本地模拟服务器)")
    print()
    print("LabVIEW 调用示例:")
    print(f"  GET  http://172.24.58.240:{PORT}/api/db1")
    print(f"  GET  http://172.24.58.240:{PORT}/api/read?db=1&offset=2&dtype=real")
    print(f"  POST http://172.24.58.240:{PORT}/api/write")
    print("=" * 60)
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n网关已停止")


if __name__ == '__main__':
    main()
