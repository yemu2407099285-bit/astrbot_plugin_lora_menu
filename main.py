"""绘图终端 ⇄ AstrBot 桥

把本机那个 lora 管理器（127.0.0.1:5178，F:\\dsh-worlds\\default\\room\\lora-menu）
挂到聊天上，管理器本身一行不动。

    /lora 画风                        看有哪些画风预设
    /lora 现在                        看当前挂着哪几条 lora、权重多少
    /lora 用 画风4 沙滩上穿白裙的少女   按这个画风出图（两三分钟后图回聊天）
    /lora 勾 幽兰黛尔 0.7              调权重
    /lora 取消 幽兰黛尔                摘掉一条
    /lora 重起                        面板服务卡死时重拉一次

LLM 也能直接调 lora_draw / lora_presets / lora_selected 三个工具。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from quart import Response
from quart import request as quart_request

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image, Plain
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools, register
from astrbot.core.message.message_event_result import MessageChain

PLUGIN_NAME = "astrbot_plugin_lora_menu"
PLUGIN_DIR = Path(__file__).parent
# 插件自带的后端：跟着插件走，不再借 5178 那个桥
CORE_SCRIPT = PLUGIN_DIR / "_core" / "server.mjs"

DEFAULT_CONFIG = {
    # 这个端口是插件自己起的，外面那个 5178 关掉也不影响
    "base_url": "http://127.0.0.1:5179",
    # 留空 = 用插件自带的 _core/server.mjs；要指别处就填绝对路径
    "server_script": "",
    "node_path": "",
    "autostart": True,
    "workflow": "",
    "negative": "",
    "presets_file": "",
    "gen_timeout_s": 420,
    "poll_interval_s": 3,
    "max_images": 2,
    "default_steps": 0,
    "guide_in_system_prompt": True,
}

HELP = """绘图终端：
/lora 画风 —— 有哪些画风
/lora 现在 —— 当前挂着哪几条
/lora 用 <画风> <提示词> —— 出图，两三分钟后回你
/lora 勾 <名字> [权重] —— 改权重，默认 1.0
/lora 取消 <名字> —— 摘掉
/lora 重起 —— 面板服务卡住时重拉"""


class BridgeError(RuntimeError):
    pass


def _http(method: str, url: str, body: Any = None, timeout: float = 60) -> Any:
    data = None
    headers: dict[str, str] = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8", "replace"))


def _download(url: str, dest: Path, timeout: float = 120) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=timeout) as resp, open(dest, "wb") as f:
        shutil.copyfileobj(resp, f)
    return dest


def _raw(method: str, url: str, data: bytes | None = None, ctype: str = "", timeout: float = 60):
    """原样转发：返回 (状态码, Content-Type, 字节)。给面板当代理用，不解析 JSON。"""
    headers = {"Accept": "*/*"}
    if data is not None:
        headers["Content-Type"] = ctype or "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.headers.get("Content-Type", "application/octet-stream"), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, (e.headers.get("Content-Type") if e.headers else None) or "text/plain", e.read()



def _match_one(hay: str, needle: str) -> float:
    """粗匹配：完全等于 1.0，包含 0.6，否则 0。用来把用户嘴里的名字对到 lora 上。"""
    h = str(hay or "").lower()
    n = str(needle or "").lower().strip()
    if not n:
        return 0.0
    if h == n:
        return 1.0
    if n in h:
        return 0.6
    return 0.0


@register(PLUGIN_NAME, "xixi", "绘图终端：聊天里换画风、调权重、直接出图", "1.0.0")
class LoraMenuPlugin(Star):
    def __init__(self, context: Context, config: dict | None = None):
        super().__init__(context)
        raw = config if isinstance(config, dict) else {}
        self.cfg: dict[str, Any] = {**DEFAULT_CONFIG, **raw}
        self.base = str(self.cfg.get("base_url") or DEFAULT_CONFIG["base_url"]).rstrip("/")
        try:
            self.data_dir = Path(StarTools.get_data_dir(PLUGIN_NAME))
        except Exception:
            self.data_dir = Path("data") / PLUGIN_NAME
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._proc: asyncio.subprocess.Process | None = None
        self._tail: list[str] = []
        self._pump_task: asyncio.Task | None = None
        self._watch_tasks: set[asyncio.Task] = set()
        self._owned = False  # 5178 是我们起的吗？是才许杀

    # ---------- 生命周期 ----------

    async def initialize(self) -> None:
        for route, handler, methods, desc in (
            (f"{PLUGIN_NAME}/page", self._page, ["GET"], "绘图终端面板"),
            (f"{PLUGIN_NAME}/proxy", self._proxy, ["GET", "POST"], "面板 → 5178 转发"),
            (f"{PLUGIN_NAME}/img/<path:sub>", self._img, ["GET"], "面板图片转发"),
            (f"{PLUGIN_NAME}/media", self._media, ["GET"], "面板图片（base64，给页面桥）"),
        ):
            try:
                self.context.register_web_api(route, handler, methods, desc)
            except Exception as e:
                logger.warning(f"[{PLUGIN_NAME}] 注册 {route} 失败：{e}")
        try:
            await self.ensure_server()
        except Exception as e:
            logger.warning(f"[{PLUGIN_NAME}] 面板服务没起来：{e}（指令照发，出图会失败）")

    # ---------- 面板（views/lora-menu/index.html 和 5178 之间的一层皮） ----------

    async def _page(self):
        page = Path(__file__).parent / "views" / "lora-menu" / "index.html"
        if not page.exists():
            return Response("<h1>面板文件缺了：views/lora-menu/index.html</h1>", status=404)
        return Response(page.read_text(encoding="utf-8"), mimetype="text/html")

    async def _proxy(self):
        """面板 → 5178 的通用转发。

        GET  ：?p=/api/xxx
        POST ：body 里带 {"__target": "/api/xxx", "__payload": {...}}
               AstrBot 的页面桥不允许 endpoint 带 query，所以目标路径从 body 里走。
        """
        target = (quart_request.args.get("p") or "").strip()
        data = None
        ctype = quart_request.headers.get("Content-Type") or "application/json"
        if quart_request.method == "POST":
            raw_body = await quart_request.get_data()
            if not target and raw_body:
                box = None
                try:
                    box = json.loads(raw_body.decode("utf-8", "replace"))
                except Exception:
                    box = None
                if isinstance(box, dict) and isinstance(box.get("__target"), str):
                    target = box["__target"].strip()
                    payload = box.get("__payload", {})
                    if payload is None:
                        payload = {}
                    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    ctype = "application/json"
            else:
                data = raw_body
        if not target.startswith("/"):
            return Response(
                json.dumps({"ok": False, "error": "p 参数要是以 / 开头的路径"}, ensure_ascii=False),
                status=400, mimetype="application/json",
            )
        try:
            code, ct, raw = await asyncio.to_thread(
                _raw, quart_request.method, self.base + target, data, ctype
            )
        except Exception as e:
            return Response(
                json.dumps({"ok": False, "error": f"面板服务没回话：{e}"}, ensure_ascii=False),
                status=502, mimetype="application/json",
            )
        mime = (ct or "").split(";")[0].strip() or "application/json"
        return Response(raw, status=code, mimetype=mime)

    async def _media(self):
        """给页面桥用的图片口：?p=/thumb/<id>&b64=1 → JSON 里的 base64。

        视图 iframe 没有 allow-same-origin，<img src> 发不出带身份的请求，
        只能让宿主持身份取回来，再由前端拼成 data URI。
        """
        target = (quart_request.args.get("p") or "").strip()
        want_b64 = (quart_request.args.get("b64") or "").strip() in ("1", "true", "yes")
        if not target.startswith("/"):
            return Response(
                json.dumps({"ok": False, "error": "p 参数要是以 / 开头的路径"}, ensure_ascii=False),
                status=400, mimetype="application/json",
            )
        try:
            code, ct, raw = await asyncio.to_thread(_raw, "GET", self.base + target, None, "", 120)
        except Exception as e:
            return Response(
                json.dumps({"ok": False, "error": f"面板服务没回话：{e}"}, ensure_ascii=False),
                status=502, mimetype="application/json",
            )
        mime = (ct or "").split(";")[0].strip() or "application/octet-stream"
        if not want_b64:
            return Response(raw, status=code, mimetype=mime)
        import base64 as _b64
        return Response(
            json.dumps({
                "ok": code == 200,
                "status": code,
                "mime": mime,
                "len": len(raw),
                "b64": _b64.b64encode(raw).decode("ascii") if code == 200 else "",
            }, ensure_ascii=False),
            status=200, mimetype="application/json",
        )

    async def _img(self, sub: str):
        """图走这道门：/api/plug/<plug>/img/api/out?f=x → 5178 的 /api/out?f=x。

        同一个转发，只是给 <img src> 用的（它没法带 ?p= 编码后的转义，路径直接拼更省事）。
        """
        qs = quart_request.query_string.decode("utf-8", "replace")
        target = "/" + (sub or "")
        if qs:
            target += "?" + qs
        try:
            code, ct, raw = await asyncio.to_thread(_raw, "GET", self.base + target, None, "", 120)
        except Exception as e:
            return Response(f"面板服务没回话：{e}", status=502, mimetype="text/plain")
        mime = (ct or "").split(";")[0].strip() or "application/octet-stream"
        return Response(raw, status=code, mimetype=mime)

    async def terminate(self) -> None:
        for t in list(self._watch_tasks):
            t.cancel()
        if self._pump_task:
            self._pump_task.cancel()
        await self.kill_server()

    # ---------- 5178 ----------

    async def api(self, method: str, path: str, body: Any = None, timeout: float = 60) -> Any:
        return await asyncio.to_thread(_http, method, self.base + path, body, timeout)

    async def probe(self, timeout: float = 1.5) -> bool:
        try:
            await self.api("GET", "/api/presets", timeout=timeout)
            return True
        except Exception:
            return False

    def _node(self) -> str:
        cands = [
            str(self.cfg.get("node_path") or "").strip(),
            shutil.which("node") or "",
            r"F:\Node.js\node.exe",
            r"C:\Program Files\nodejs\node.exe",
            r"C:\Program Files (x86)\nodejs\node.exe",
        ]
        for c in cands:
            if c and Path(c).is_file():
                return c
        raise BridgeError("找不到 node.exe，请在插件配置里填 node_path")

    def _resolved_script(self) -> Path | None:
        """配置里填了就用配置的，没填就用插件自带那份。"""
        p = str(self.cfg.get("server_script") or "").strip()
        if p:
            q = Path(p)
            if q.is_file():
                return q
            logger.warning(f"[{PLUGIN_NAME}] 配置里的 server_script 不存在：{q}，改用插件自带的")
        return CORE_SCRIPT if CORE_SCRIPT.is_file() else None

    def _seed_data_dir(self) -> None:
        """把插件自带的 _core/data 播种到插件数据目录（只在那边还没有 items.json 时做一次）。"""
        src = CORE_SCRIPT.parent / "data"
        if (self.data_dir / "items.json").exists() or not src.is_dir():
            return
        try:
            for item in src.iterdir():
                dst = self.data_dir / item.name
                if dst.exists():
                    continue
                if item.is_dir():
                    shutil.copytree(item, dst)
                else:
                    shutil.copy2(item, dst)
            logger.info(f"[{PLUGIN_NAME}] data 播种到 {self.data_dir}")
        except OSError as e:
            logger.warning(f"[{PLUGIN_NAME}] 播种 data 失败：{e}")

    async def ensure_server(self) -> None:
        if await self.probe():
            self._owned = False
            logger.info(f"[{PLUGIN_NAME}] {self.base} 已经在跑了，直接用")
            return
        if not self.cfg.get("autostart", True):
            raise BridgeError(f"autostart 关着，并且 {self.base} 没在跑")
        script = self._resolved_script()
        if script is None:
            raise BridgeError(f"没找到 server.mjs：配置里没填，插件里也没有 {CORE_SCRIPT}")
        node = self._node()
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        env = dict(os.environ)
        _port = self.base.rsplit(":", 1)
        if len(_port) == 2 and _port[1].isdigit():
            env["LORA_MENU_PORT"] = _port[1]   # 让 node 那边跟 base_url 对齐
        # 数据放插件目录外面：覆盖安装是整目录替换，_core\data 留不住
        self._seed_data_dir()
        env["LORA_MENU_DATA"] = str(self.data_dir)
        self._proc = await asyncio.create_subprocess_exec(
            node,
            str(script),
            # cwd 必须在插件目录之外：Windows 不允许删除进程的当前工作目录，
            # 落在 _core 里会让面板“覆盖安装”时 remove_dir 直接 PermissionError(WinError 32)。
            # server.mjs 的所有路径都由它自己的文件位置(HERE)派生，不依赖 cwd。
            cwd=tempfile.gettempdir(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
            creationflags=flags,
        )
        self._owned = True
        self._pump_task = asyncio.create_task(self._pump())
        for _ in range(40):
            await asyncio.sleep(0.8)
            if self._proc.returncode is not None:
                tail = "\n".join(self._tail[-8:])
                raise BridgeError(f"node 退了（code {self._proc.returncode}）\n{tail}")
            if await self.probe():
                logger.info(f"[{PLUGIN_NAME}] {self.base} 起来了 pid={self._proc.pid}")
                return
        raise BridgeError("30 秒还没就绪，看上面 node 的输出")

    async def _pump(self) -> None:
        assert self._proc and self._proc.stdout
        try:
            while True:
                line = await self._proc.stdout.readline()
                if not line:
                    break
                s = line.decode("utf-8", "replace").rstrip()
                if not s:
                    continue
                self._tail.append(s)
                if len(self._tail) > 60:
                    del self._tail[:20]
                logger.debug(f"[{PLUGIN_NAME}/node] {s}")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.debug(f"[{PLUGIN_NAME}] 读 node 输出断了：{e}")

    async def kill_server(self) -> None:
        p = self._proc
        self._proc = None
        if not p or not self._owned or p.returncode is not None:
            return
        try:
            if os.name == "nt":
                await asyncio.create_subprocess_exec(
                    "taskkill", "/F", "/T", "/PID", str(p.pid),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
            else:
                p.terminate()
            await asyncio.wait_for(p.wait(), 10)
            logger.info(f"[{PLUGIN_NAME}] 面板服务已关")
        except Exception as e:
            logger.warning(f"[{PLUGIN_NAME}] 关面板服务没干净：{e}")

    async def restart_server(self) -> None:
        if await self.probe():
            if not self._owned:
                raise BridgeError("这个端口的服务是外面起的、不是插件起的，去那边重起吧")
        await self.kill_server()
        await asyncio.sleep(0.5)
        self._owned = False
        await self.ensure_server()

    # ---------- 数据 ----------

    async def presets(self) -> list[dict]:
        j = await self.api("GET", "/api/presets", timeout=15)
        return list((j or {}).get("presets") or [])

    async def pick_preset(self, name: str) -> dict | None:
        n = (name or "").strip()
        if not n:
            return None
        best, score = None, 0.0
        for p in await self.presets():
            s = max(_match_one(p.get("name"), n), _match_one(p.get("id"), n) * 0.9)
            if s > score:
                best, score = p, s
        return best if score > 0 else None

    def presets_file(self) -> Path:
        p = str(self.cfg.get("presets_file") or "").strip()
        if p:
            return Path(p)
        script = self._resolved_script()
        if script is not None:
            return script.parent / "data" / "presets.json"
        return CORE_SCRIPT.parent / "data" / "presets.json"

    def chain_for(self, preset: dict) -> list[dict]:
        """从 presets.json 直接取 chain。

        故意不走 op:apply —— 那个接口会顺手把 selected.json 覆盖成预设的链，
        聊一句出个图就把管理器里的勾选改了，太脏。
        """
        try:
            j = json.loads(self.presets_file().read_text(encoding="utf-8"))
            for item in j.get("presets") or []:
                if item.get("id") == preset.get("id") or item.get("name") == preset.get("name"):
                    return list(item.get("chain") or [])
        except Exception as e:
            logger.warning(f"[{PLUGIN_NAME}] 读 presets.json 失败 {self.presets_file()}：{e}")
        return []

    async def selected(self) -> list[dict]:
        j = await self.api("GET", "/api/selected", timeout=15)
        return list((j or {}).get("chain") or [])

    async def save_selected(self, chain: list[dict], note: str) -> None:
        j = await self.api("POST", "/api/selected", {"chain": chain, "note": note}, timeout=20)
        if not (j or {}).get("ok"):
            raise BridgeError(f"写 selected.json 失败：{j}")

    async def all_items(self) -> list[dict]:
        j = await self.api("GET", "/api/items", timeout=30)
        items = list((j or {}).get("items") or []) + list((j or {}).get("accel") or [])
        return items

    async def find_lora(self, name: str) -> dict | None:
        best, score = None, 0.0
        for it in await self.all_items():
            for field in ("name", "loader", "display", "file"):
                s = _match_one(it.get(field), name)
                if s > score:
                    best, score = it, s
        return best if score > 0 else None

    # ---------- 出图 ----------

    async def submit_gen(
        self,
        prompt: str,
        chain: list[dict] | None = None,
        steps: int = 0,
        width: int = 0,
        height: int = 0,
    ) -> str:
        chain = list(chain if chain is not None else await self.selected())
        loras = [
            {"loader": c.get("loader") or c.get("name"), "weight": float(c.get("weight") or 1.0)}
            for c in chain
            if (c.get("loader") or c.get("name"))
        ]
        params: dict[str, Any] = {}
        wf = str(self.cfg.get("workflow") or "").strip()
        if wf:
            params["workflow"] = wf
        # 只有显式给了值才写进去 —— 服务端对 w/h 是「显式才覆盖」，写 0 反而会把尺寸弄坏
        if width and width > 0:
            params["w"] = int(width)
        if height and height > 0:
            params["h"] = int(height)
        eff_steps = int(steps or self.cfg.get("default_steps") or 0)
        body: dict[str, Any] = {
            "pos": prompt or "",
            "params": params,
            "loras": loras,
            "stepsForce": bool(eff_steps > 0),
        }
        # neg 故意不传：留空会让服务端把你管理器里存的负向词一起丢掉，
        # 不传它才会 fallback 到 forge.json 里的 negative。
        neg = str(self.cfg.get("negative") or "").strip()
        if neg:
            body["neg"] = neg
        if eff_steps > 0:
            body["params"]["steps"] = eff_steps
        j = await self.api("POST", "/api/gen", body, timeout=90)
        if not (j or {}).get("ok"):
            raise BridgeError(f"提交失败：{j}")
        pid = str(j.get("pid") or "")
        if not pid:
            raise BridgeError(f"没拿到 pid：{j}")
        logger.info(f"[{PLUGIN_NAME}] 提交 pid={pid} loras={len(loras)} prompt={prompt[:40]}")
        return pid

    async def gen_status(self, pid: str) -> dict:
        j = await self.api("GET", f"/api/gen?pid={urllib.parse.quote(pid)}", timeout=20)
        return dict(j or {})

    def watch(self, pid: str, umo: str, label: str = "") -> None:
        t = asyncio.create_task(self._watch(pid, umo, label))
        self._watch_tasks.add(t)
        t.add_done_callback(self._watch_tasks.discard)

    async def _watch(self, pid: str, umo: str, label: str) -> None:
        deadline = time.time() + float(self.cfg.get("gen_timeout_s") or 420)
        interval = max(1.0, float(self.cfg.get("poll_interval_s") or 3))
        last = ""
        while time.time() < deadline:
            await asyncio.sleep(interval)
            try:
                st = await self.gen_status(pid)
            except Exception as e:
                last = str(e)
                continue
            state = st.get("state")
            if state == "done":
                await self._deliver(umo, st)
                return
            if state == "error":
                msg = st.get("msg") or st.get("error") or last or "服务端没说是啥"
                await self.say(umo, f"出图失败：{msg}")
                return
        await self.say(umo, "等太久了，先不等了（服务那边可能还在跑，去管理器看一眼）")

    async def _deliver(self, umo: str, st: dict) -> None:
        imgs = list(st.get("images") or [])
        if not imgs:
            await self.say(umo, "跑完了但没回图，可能是工作流没接保存节点")
            return
        cap = max(1, int(self.cfg.get("max_images") or 2))
        out_dir = self.data_dir / "out"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        sent = 0
        for i, im in enumerate(imgs[:cap]):
            name = Path(str(im.get("filename") or f"img{i}.png")).name
            url = str(im.get("url") or "")
            if url.startswith("/"):
                url = self.base + url
            if not url:
                continue
            dest = out_dir / f"{stamp}-{name}"
            try:
                await asyncio.to_thread(_download, url, dest)
            except Exception as e:
                logger.warning(f"[{PLUGIN_NAME}] 下图失败 {url}: {e}")
                continue
            chain = MessageChain()
            chain.chain.append(Image.fromFileSystem(str(dest)))
            if await self.send(umo, chain):
                sent += 1
        if not sent:
            await self.say(umo, f"图出好了但没发出去，文件在这：{out_dir}")

    # ---------- 发消息 ----------

    async def send(self, umo: str, chain: MessageChain) -> bool:
        try:
            await self.context.send_message(umo, chain)
            return True
        except TypeError:
            try:
                await self.context.send_message(umo, chain, True)  # 个别版本多一个参数
                return True
            except Exception as e:
                logger.warning(f"[{PLUGIN_NAME}] 发消息失败(2)：{e}")
                return False
        except Exception as e:
            logger.warning(f"[{PLUGIN_NAME}] 发消息失败：{e}")
            return False

    async def say(self, umo: str, text: str) -> bool:
        chain = MessageChain()
        chain.chain.append(Plain(text))
        return await self.send(umo, chain)

    # ---------- 指令 ----------

    @filter.command("lora")
    async def cmd_lora(self, event: AstrMessageEvent):
        raw = (event.message_str or "").strip()
        parts = raw.split()
        if parts and parts[0].lstrip("/").lower() in ("lora", "lorem"):
            parts = parts[1:]
        sub = parts[0] if parts else ""
        rest = parts[1:]
        umo = event.unified_msg_origin

        try:
            if sub in ("", "help", "帮助", "?"):
                yield event.plain_result(HELP)
                return

            if sub in ("画风", "预设", "presets", "preset"):
                ps = await self.presets()
                if not ps:
                    yield event.plain_result("一个画风都没有（去管理器建一个）")
                    return
                lines = [f"· {p.get('name')}（{p.get('count')} 条，id {p.get('id')}）" for p in ps]
                yield event.plain_result("画风：\n" + "\n".join(lines))
                return

            if sub in ("现在", "状态", "selected", "当前"):
                chain = await self.selected()
                if not chain:
                    yield event.plain_result("现在一条 lora 都没挂")
                    return
                lines = [f"· {c.get('loader')} @ {c.get('weight')}" for c in chain]
                yield event.plain_result(f"当前 {len(chain)} 条：\n" + "\n".join(lines))
                return

            if sub in ("重起", "重启", "restart"):
                await self.restart_server()
                yield event.plain_result("面板服务拉起来了")
                return

            if sub in ("勾", "设", "权重", "set"):
                if not rest:
                    yield event.plain_result("要勾哪条？/lora 勾 <名字> [权重]")
                    return
                item = await self.find_lora(rest[0])
                if not item:
                    yield event.plain_result(f"没找到 lora：{rest[0]}")
                    return
                loader = item.get("loader") or item.get("name")
                weight = 1.0
                for tok in rest[1:]:
                    try:
                        weight = float(tok)
                        break
                    except ValueError:
                        continue
                chain = await self.selected()
                for c in chain:
                    if (c.get("loader") or c.get("name")) == loader:
                        c["weight"] = weight
                        break
                else:
                    chain.append({"loader": loader, "weight": weight})
                await self.save_selected(chain, f"聊天里改的：{loader}={weight}")
                yield event.plain_result(f"{loader} → {weight}，现在 {len(chain)} 条")
                return

            if sub in ("取消", "去掉", "删", "unset"):
                if not rest:
                    yield event.plain_result("要取消哪条？/lora 取消 <名字>")
                    return
                item = await self.find_lora(rest[0])
                loader = (item or {}).get("loader") or rest[0]
                chain = await self.selected()
                kept = [c for c in chain if (c.get("loader") or c.get("name")) != loader]
                if len(kept) == len(chain):
                    yield event.plain_result(f"本来就没挂：{loader}")
                    return
                await self.save_selected(kept, f"聊天里摘了：{loader}")
                yield event.plain_result(f"摘掉 {loader}，剩 {len(kept)} 条")
                return

            if sub in ("用", "出图", "画", "draw", "gen"):
                if not rest:
                    yield event.plain_result("怎么写：/lora 用 画风4 沙滩上穿白裙的少女")
                    return
                chain = None
                preset = await self.pick_preset(rest[0])
                prompt_words = rest
                if preset:
                    chain = self.chain_for(preset)
                    if not chain:
                        yield event.plain_result(
                            f"画风「{preset.get('name')}」读不出链子，看一眼 presets_file 配的对不对"
                        )
                        return
                    prompt_words = rest[1:]
                    tag = f"画风「{preset.get('name')}」{len(chain)} 条"
                else:
                    tag = "当前挂的 lora"
                prompt = " ".join(prompt_words).strip()
                if not prompt:
                    yield event.plain_result("提示词呢？/lora 用 画风4 沙滩上的少女")
                    return
                pid = await self.submit_gen(prompt, chain)
                self.watch(pid, umo, prompt[:30])
                yield event.plain_result(f"提交了（{tag}），出完直接把图发你")
                return

            yield event.plain_result(HELP)
        except BridgeError as e:
            yield event.plain_result(f"桥不通：{e}")
        except Exception as e:
            logger.exception(f"[{PLUGIN_NAME}] /lora 出错")
            yield event.plain_result(f"出错了：{e}")

    # ---------- 工作流代号 ----------

    FLOWS = {
        "m1": "MOSS全家桶.json",
        "m2": "MOSS-Image-文生图-12步-Turbo.json",
    }

    async def _switch_flow(self, event: AstrMessageEvent, code: str):
        if not event.is_admin():
            return
        name = self.FLOWS.get(code)
        if not name:
            return
        try:
            j = await self.api(
                "POST",
                "/api/gen/settings",
                {"params": {"workflow": name}},
                timeout=30,
            )
            if not (j or {}).get("ok"):
                raise BridgeError(f"写工作流失败：{j}")
            logger.info(f"[{PLUGIN_NAME}] 切到 {code} = {name}")
            yield event.plain_result("切换成功")
        except Exception as e:
            logger.warning(f"[{PLUGIN_NAME}] 切 {code} 失败：{e}")
            yield event.plain_result(f"切不过去：{e}")

    @filter.command("m1")
    async def cmd_m1(self, event: AstrMessageEvent):
        async for r in self._switch_flow(event, "m1"):
            yield r

    @filter.command("m2")
    async def cmd_m2(self, event: AstrMessageEvent):
        async for r in self._switch_flow(event, "m2"):
            yield r

    # ---------- LLM 工具 ----------

    @filter.llm_tool(name="lora_presets")
    async def tool_presets(self, event: AstrMessageEvent):
        """列出本机 lora 管理器里已保存的画风预设（名字、条数、id）。想知道能按哪些画风出图时先调这个。

        Args:
        """
        try:
            ps = await self.presets()
            if not ps:
                return "一个画风都没有。"
            return json.dumps(ps, ensure_ascii=False)
        except Exception as e:
            return f"读不到画风列表：{e}"

    @filter.llm_tool(name="lora_selected")
    async def tool_selected(self, event: AstrMessageEvent):
        """看当前 lora 管理器里挂着哪几条 lora、权重多少。

        Args:
        """
        try:
            chain = await self.selected()
            return json.dumps(chain, ensure_ascii=False)
        except Exception as e:
            return f"读不到当前选择：{e}"

    @filter.llm_tool(name="lora_draw")
    async def tool_draw(self, event: AstrMessageEvent, prompt: str, preset: str = "", steps: int = 0):
        """按本机 lora 管理器出图，图会稍后直接发到聊天里（要两三分钟）。用户说画一张/出图/生成图片时用。

        Args:
            prompt(string): 画面描述
            preset(string): 画风预设名，比如"画风4"；留空用当前挂着的 lora
            steps(int): 强制步数，0 = 用工作流自带
        """
        try:
            chain = None
            tag = "当前 lora"
            if preset:
                p = await self.pick_preset(preset)
                if p:
                    chain = self.chain_for(p)
                    if not chain:
                        return f"画风「{p.get('name')}」读不出链子，presets.json 里没这条。"
                    tag = f"画风「{p.get('name')}」"
                else:
                    return f"没有叫「{preset}」的画风，先调 lora_presets 看有哪些。"
            pid = await self.submit_gen(prompt, chain, steps=steps)
            self.watch(pid, event.unified_msg_origin, prompt[:30])
            return f"提交了（{tag}），出完图直接发到聊天里。"
        except Exception as e:
            return f"出图失败：{e}"

    # ---------- 提示注入 ----------

    @filter.on_llm_request(priority=90)
    async def inject_guide(self, event: AstrMessageEvent, req: ProviderRequest):
        if not self.cfg.get("guide_in_system_prompt", True):
            return
        guide = (
            "\n\n【出图】本机接着一个 lora 管理器，用户要画图时调 lora_draw(prompt, preset, steps)；"
            "不知道有哪些画风就先调 lora_presets，要改权重让用户用 /lora 勾 指令。"
            "出图要两三分钟，别承诺秒回。"
        )
        req.system_prompt = (req.system_prompt or "") + guide
