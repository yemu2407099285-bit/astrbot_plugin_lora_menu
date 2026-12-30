# -*- coding: utf-8 -*-
"""
本地回环专用 构图工坊 HTTP 桥（仅绑定 127.0.0.1:5189，绝不直接暴露公网）。
供 server.mjs（在口令鉴权 + 显式开启 LORA_MENU_ENABLE_STUDIO_MODULES=1 时）转发 /api/prompt-craft/*。
"""
import asyncio
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

PLUGIN_DIR = Path(__file__).resolve().parent.parent
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))

import prompt_craft_hub as hub  # noqa: E402
import anima_wardrobe_bridge as aw_bridge  # noqa: E402

HOST = "127.0.0.1"
PORT = int(os.environ.get("PROMPT_CRAFT_BRIDGE_PORT") or "5189")
MAX_BODY = 48 * 1024 * 1024


class BridgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _send(self, code: int, content_type: str, body: bytes):
        self.send_response(code)
        self.send_header("Content-Type", content_type or "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _handle(self, method: str):
        # 5189 只供本机代理调用。拒绝未读正文时一并关闭连接。
        keep_alive = not self.close_connection
        self.close_connection = True
        host = self.headers.get("Host", "").lower()
        port = self.server.server_port
        if (host not in {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
                or self.headers.get("Origin", "http://" + host) != "http://" + host
                or self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")):
            self._send(403, "application/json", b'{"ok":false,"error":"forbidden"}')
            return
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) > 1:
            self._send(400, "application/json", b'{"ok":false,"error":"bad length"}')
            return
        parsed = urlsplit(self.path)
        if parsed.path == "/health":
            self._send(200, "application/json; charset=utf-8", b'{"ok":true,"name":"prompt-craft-bridge"}')
            return
        if not parsed.path.startswith(("/api/prompt-craft/", "/api/anima-wardrobe/")):
            self._send(404, "application/json; charset=utf-8", b'{"ok":false,"error":"not found"}')
            return
        raw_body = b""
        if method in ("POST", "PUT", "PATCH"):
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._send(400, "application/json; charset=utf-8", b'{"ok":false,"error":"bad length"}')
                return
            if length < 0 or length > MAX_BODY:
                self._send(413, "application/json; charset=utf-8", b'{"ok":false,"error":"body too large"}')
                return
            raw_body = self.rfile.read(length) if length > 0 else b""
            if len(raw_body) != length:
                self._send(400, "application/json", b'{"ok":false,"error":"incomplete body"}')
                return
        if keep_alive and (method == "POST" or not self.headers.get("Content-Length")):
            self.close_connection = False
        try:
            if parsed.path.startswith("/api/anima-wardrobe/"):
                bridge = aw_bridge.get_bridge()
                code, ct, resp = bridge.handle_request(method, self.path, raw_body)
            else:
                code, ct, resp = asyncio.run(hub.handle_proxy_request(method, self.path, raw_body, context=None))
            self._send(code, ct, resp)
        except Exception as exc:
            err = json.dumps({"ok": False, "error": f"构图工坊桥异常：{exc}"}, ensure_ascii=False).encode("utf-8")
            self._send(500, "application/json; charset=utf-8", err)

    def do_GET(self):
        self._handle("GET")

    def do_HEAD(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")


if __name__ == "__main__":
    srv = ThreadingHTTPServer((HOST, PORT), BridgeHandler)
    print(f"[prompt-craft-bridge] listening on http://{HOST}:{PORT}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
