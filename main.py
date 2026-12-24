"""绘图终端 ⇄ AstrBot 桥

将内置 LoRA 管理器与绘图终端面板（LoRA / 资料库 / 漫画工作台 / 构图工坊 / 图库 / LoRA轮盘）接入 AstrBot。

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
import importlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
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

from . import genre_studio_tools as _genre_tools

PLUGIN_NAME = "astrbot_plugin_lora_menu"
try:
    from . import prompt_craft_hub as _pc_hub
    _pc_hub = importlib.reload(_pc_hub)
except Exception:
    import prompt_craft_hub as _pc_hub
    _pc_hub = importlib.reload(_pc_hub)
_PC_HUB_MTIME = 0.0
try:
    _PC_HUB_MTIME = Path(_pc_hub.__file__).stat().st_mtime
except Exception:
    pass


import threading
import math
import uuid
import functools
import importlib.util
_hub_lock = threading.RLock()

def _get_pc_hub():
    with _hub_lock:
        return _reload_hub()

def _reload_hub():
    global _pc_hub, _PC_HUB_MTIME
    try:
        source = Path(_pc_hub.__file__)
        cur_mt = source.stat().st_mtime
        if cur_mt != _PC_HUB_MTIME:
            spec = importlib.util.spec_from_file_location(_pc_hub.__name__,source)
            candidate = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(candidate)
            candidate._write_lock = _pc_hub._write_lock
            _pc_hub, _PC_HUB_MTIME = candidate, cur_mt
    except Exception:
        logger.exception("构图工坊热重载失败，继续使用上个版本")
    return _pc_hub
PLUGIN_DIR = Path(__file__).parent
# 插件自带的后端：跟着插件走，不再借 5178 那个桥
CORE_SCRIPT = PLUGIN_DIR / "_core" / "server.mjs"
OWNER_QQ = os.getenv("LORA_MENU_OWNER_QQ", "").strip()


def _load_cloudstudio_profiles() -> dict[str, dict[str, Any]]:
    """可选从环境变量 LORA_MENU_CLOUDSTUDIO_PROFILES（JSON 文件路径）加载自定义 CloudStudio 实例。"""
    raw_path = os.getenv("LORA_MENU_CLOUDSTUDIO_PROFILES", "").strip()
    if not raw_path:
        return {}
    try:
        doc = json.loads(Path(raw_path).read_text(encoding="utf-8"))
        out: dict[str, dict[str, Any]] = {}
        if isinstance(doc, dict):
            for cid, prof in doc.items():
                if not isinstance(prof, dict):
                    continue
                item = dict(prof)
                if "cookie_file" in item:
                    item["cookie_file"] = Path(str(item["cookie_file"]))
                out[str(cid)] = item
        return out
    except Exception:
        return {}


CLOUDSTUDIO_PROFILES: dict[str, dict[str, Any]] = _load_cloudstudio_profiles()
ACTIVE_CLOUD_FILE = Path(
    os.getenv("LORA_MENU_ACTIVE_CLOUD_FILE")
    or str(Path(tempfile.gettempdir()) / f"{PLUGIN_NAME}_active_cloud.txt")
)
_env_proxy = os.getenv("LORA_MENU_CLOUD_PROXY_SCRIPT", "").strip()
CLOUD_PROXY_SCRIPT = Path(_env_proxy) if _env_proxy else None
_env_colab_py = os.getenv("LORA_MENU_COLAB_PYTHON", "").strip()
COLAB_PYTHON = Path(_env_colab_py) if _env_colab_py else None
_env_colab_script = os.getenv("LORA_MENU_COLAB_SCRIPT", "").strip()
COLAB_SCRIPT = Path(_env_colab_script) if _env_colab_script else None


def _env_path(key: str) -> Path | None:
    v = os.getenv(key, "").strip()
    return Path(v) if v else None


LOCAL_COMFY_PY = _env_path("LORA_MENU_LOCAL_COMFY_PY")
LOCAL_COMFY_MAIN = _env_path("LORA_MENU_LOCAL_COMFY_MAIN")
LOCAL_COMFY_DIR = _env_path("LORA_MENU_LOCAL_COMFY_DIR")
LOCAL_COMFY_LOG = Path(
    os.getenv("LORA_MENU_LOCAL_COMFY_LOG")
    or str(Path(tempfile.gettempdir()) / f"{PLUGIN_NAME}_comfy_local.log")
)
LOCAL_COMFY_ARGS = ["--preview-method", "auto", "--use-sage-attention", "--cuda-malloc"]


def _resolve_local_comfy(comfy_root_hint: str = "") -> tuple[Path | None, Path | None, Path | None]:
    c_main = LOCAL_COMFY_MAIN
    c_dir = LOCAL_COMFY_DIR
    c_py = LOCAL_COMFY_PY
    if not c_main and comfy_root_hint:
        root_p = Path(comfy_root_hint)
        cand_main = root_p / "main.py"
        if cand_main.is_file():
            c_main = cand_main
            c_dir = c_dir or root_p
    if not c_py and c_dir:
        for cand_py in (
            c_dir.parent / "python" / "python.exe",
            c_dir.parent / "python_embeded" / "python.exe",
            c_dir / ".venv" / "Scripts" / "python.exe",
        ):
            if cand_py.is_file():
                c_py = cand_py
                break
    return c_py, c_main, c_dir


def _is_local_comfy_up(timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8188/system_stats", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _is_local_comfy_process_running() -> bool:
    if os.name != "nt":
        return False
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*ComfyUI*main.py*' } | Select-Object -First 1 -ExpandProperty ProcessId",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=flags,
        )
        return bool((proc.stdout or "").strip())
    except Exception:
        return False


def _ensure_local_comfy(wait_s: int = 90, comfy_root_hint: str = "") -> tuple[bool, str]:
    """Ensure local 127.0.0.1:8188 ComfyUI is reachable; start it detached if stopped."""
    if _is_local_comfy_up():
        return True, "本机 ComfyUI (8188) 在线 ✅"
    c_py, c_main, c_dir = _resolve_local_comfy(comfy_root_hint)
    if not c_py or not c_main or not c_py.is_file() or not c_main.is_file():
        return False, "本机 ComfyUI (8188) 未启动；如使用自动拉起请先确认 ComfyUI 已运行或在配置中填写 comfy_root"

    spawned: subprocess.Popen | None = None
    if not _is_local_comfy_process_running():
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        try:
            LOCAL_COMFY_LOG.parent.mkdir(parents=True, exist_ok=True)
            with open(LOCAL_COMFY_LOG, "ab") as fh:
                fh.write(f"\n===== lora_menu 自动拉起本机 ComfyUI {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode("utf-8"))
                fh.flush()
                spawned = subprocess.Popen(
                    [str(c_py), str(c_main), *LOCAL_COMFY_ARGS],
                    cwd=str(c_dir or c_main.parent),
                    stdin=subprocess.DEVNULL,
                    stdout=fh,
                    stderr=subprocess.STDOUT,
                    close_fds=True,
                    creationflags=flags,
                )
        except Exception as exc:
            return False, f"拉起本机 ComfyUI 失败：{exc}"

    t0 = time.time()
    while time.time() - t0 < wait_s:
        if _is_local_comfy_up(timeout=2.0):
            return True, f"本机 ComfyUI (8188) 已自动启动并就绪（{int(time.time() - t0)}s）✅"
        if spawned is not None and spawned.poll() is not None:
            return False, f"本机 ComfyUI 启动后提前退出（code={spawned.returncode}），日志：{LOCAL_COMFY_LOG}"
        time.sleep(2.0)
    return False, f"本机 ComfyUI 已在后台启动，等待 {wait_s}s 暂未就绪（日志：{LOCAL_COMFY_LOG}）"


def _colab_call(cmd: str, timeout: int = 320) -> dict[str, Any]:
    """Invoke colab_cloud.py in colab-monitor's venv and parse its JSON response."""
    if not COLAB_PYTHON or not COLAB_SCRIPT or not COLAB_PYTHON.exists() or not COLAB_SCRIPT.exists():
        return {"ok": False, "msg": "未配置 Colab 云端脚本（可选环境变量 LORA_MENU_COLAB_PYTHON / LORA_MENU_COLAB_SCRIPT）"}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [str(COLAB_PYTHON), str(COLAB_SCRIPT), cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=flags,
        )
        lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        if lines:
            return json.loads(lines[-1])
        return {"ok": False, "msg": (proc.stderr or f"exit={proc.returncode}")[-300:]}
    except Exception as exc:
        return {"ok": False, "msg": f"Colab 调用异常：{exc}"}


def _cloud_name(cid: str) -> str:
    if cid == "4":
        return "云端4 (Colab L4)"
    return CLOUDSTUDIO_PROFILES.get(cid, {}).get("name", f"云端{cid}")


def _ensure_cloud_proxy(cloud_url: str | None = None) -> None:
    """Ensure local 18188 cloud proxy is running detached (no Antigravity needed) and optionally set target."""
    listening = False
    try:
        with socket.create_connection(("127.0.0.1", 18188), timeout=1.0):
            listening = True
    except OSError:
        listening = False

    if not listening and CLOUD_PROXY_SCRIPT and CLOUD_PROXY_SCRIPT.exists():
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        try:
            subprocess.Popen(
                [sys.executable, str(CLOUD_PROXY_SCRIPT)],
                cwd=str(CLOUD_PROXY_SCRIPT.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=flags,
            )
            for _ in range(20):
                time.sleep(0.15)
                try:
                    with socket.create_connection(("127.0.0.1", 18188), timeout=0.5):
                        listening = True
                        break
                except OSError:
                    pass
        except Exception as exc:
            logger.warning(f"[{PLUGIN_NAME}] 启动 18188 云端代理失败：{exc}")

    if not listening:
        raise BridgeError("云端代理未启动")
    if cloud_url:
        result = _http("POST", "http://127.0.0.1:18188/_set_cloud_url", {"url": cloud_url}, 5)
        if isinstance(result,dict) and result.get("ok") is False:
            raise BridgeError("代理拒绝切换目标")

def _get_active_cloud_id() -> str:
    try:
        cid = ACTIVE_CLOUD_FILE.read_text(encoding="utf-8").strip()
        if cid in CLOUDSTUDIO_PROFILES or cid == "4":
            return cid
    except Exception:
        pass
    return "2"


def _set_active_cloud_id(cid: str) -> None:
    tmp = ACTIVE_CLOUD_FILE.with_suffix('.'+uuid.uuid4().hex+'.tmp')
    try:
        tmp.write_text(cid,encoding='utf-8')
        os.replace(tmp,ACTIVE_CLOUD_FILE)
    finally:
        tmp.unlink(missing_ok=True)

def _cloudstudio_headers(prof: dict[str, Any]) -> tuple[dict[str, str] | None, str | None]:
    """Parse saved Cookie or cURL headers for a Cloud Studio profile."""
    cookie_file: Path = prof["cookie_file"]
    app_id: str = prof["app_id"]
    label: str = prof["name"]
    if not cookie_file.exists():
        return None, f"{label} 未配置 {cookie_file.name}"
    raw = cookie_file.read_text(encoding="utf-8", errors="ignore").strip()
    if not raw or raw.startswith("#"):
        return None, f"{label} 的 {cookie_file.name} 为空"

    import re as _re
    headers = {
        "Content-Type": "application/json",
        "Origin": "https://cloudstudio.net",
        "Referer": f"https://cloudstudio.net/a/{app_id}/edit",
        "X-Requested-With": "XMLHttpRequest",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    }
    if raw.lstrip().startswith("curl "):
        for m in _re.finditer(r"-H\s+(['\"])(.*?)\1", raw, _re.S):
            hdr = m.group(2)
            if ":" in hdr:
                k, v = hdr.split(":", 1)
                kl = k.strip().lower()
                if kl in ("cookie", "x-csrf-token", "x-xsrf-token", "csrf-token", "authorization"):
                    headers[k.strip()] = v.strip()
        for m in _re.finditer(r"(?:-b|--cookie)\s+(['\"])(.*?)\1", raw, _re.S):
            headers["Cookie"] = m.group(2).strip()
    else:
        cookie = raw[7:].strip() if raw.lower().startswith("cookie:") else raw
        headers["Cookie"] = cookie
    return headers, None


def _cloudstudio_quota_all() -> str:
    """Query remaining compute hours and daily check-in status for all configured Cloud Studio accounts."""
    lines: list[str] = []
    for cid in sorted(CLOUDSTUDIO_PROFILES.keys()):
        prof = CLOUDSTUDIO_PROFILES[cid]
        label = prof["name"]
        headers, err = _cloudstudio_headers(prof)
        if err or not headers:
            lines.append(f"· {label}：{err}")
            continue
        try:
            req1 = urllib.request.Request("https://cloudstudio.net/api/billing/resource/_summary", headers=headers)
            with urllib.request.urlopen(req1, timeout=15) as r1:
                d1 = json.loads(r1.read().decode("utf-8", "ignore"))
            if d1.get("code") != 0:
                lines.append(f"· {label}：查询失败（code={d1.get('code')}: {d1.get('msg')}）")
                continue
            pkg = (d1.get("data") or {}).get("package") or {}
            rem = (pkg.get("remaining") or 0) / 100000000
            tot = (pkg.get("total") or 0) / 100000000

            req2 = urllib.request.Request("https://cloudstudio.net/api/billing/activityTask/SIGN_IN_2025Q3?lastRecord=true", headers=headers)
            with urllib.request.urlopen(req2, timeout=15) as r2:
                d2 = json.loads(r2.read().decode("utf-8", "ignore"))
            recs = ((d2.get("data") or {}).get("records") or [])
            sign_st = recs[0].get("status") if recs else "未签到"
            sign_txt = "今日已签到" if sign_st == "REWARDED" else f"未完成({sign_st})"
            lines.append(f"· {label}：剩余 {rem:.2f} / {tot:.0f} 机时（{sign_txt}）")
        except Exception as exc:
            lines.append(f"· {label}：查询异常（{exc}）")
    cq = _colab_call("quota", timeout=20)
    if cq.get("ok"):
        lines.append(f"· 云端4 (Colab L4)：剩余 {cq['balance']:.2f} CU（当前速率 {cq['rate']:.2f}/hr，运行中 {cq['active']}）")
    else:
        lines.append(f"· 云端4 (Colab L4)：{cq.get('msg', '查询失败')}")
    return "云端机时与签到状态：\n" + "\n".join(lines)


def _cloudstudio_checkin_all() -> str:
    """Claim daily check-in (+2 hours) for all configured Cloud Studio accounts."""
    lines: list[str] = []
    for cid in sorted(CLOUDSTUDIO_PROFILES.keys()):
        prof = CLOUDSTUDIO_PROFILES[cid]
        label = prof["name"]
        headers, err = _cloudstudio_headers(prof)
        if err or not headers:
            lines.append(f"· {label}：{err}")
            continue
        req_headers = dict(headers)
        req_headers["Referer"] = "https://cloudstudio.net/user-center"
        req_headers.pop("Content-Type", None)
        try:
            req = urllib.request.Request(
                "https://cloudstudio.net/api/billing/activityTask/SIGN_IN_2025Q3/_reward",
                data=b"",
                method="POST",
                headers=req_headers,
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                doc = json.loads(resp.read().decode("utf-8", "ignore") or "{}")
            code = doc.get("code")
            if code == 0:
                d1 = json.loads(urllib.request.urlopen(urllib.request.Request("https://cloudstudio.net/api/billing/resource/_summary", headers=headers), timeout=15).read().decode())
                pkg = (d1.get("data") or {}).get("package") or {}
                rem = (pkg.get("remaining") or 0) / 100000000
                lines.append(f"· {label}：签到成功 +2 机时 ✅（当前剩余 {rem:.2f} 机时）")
            else:
                lines.append(f"· {label}：{doc.get('msg') or f'code={code}'}")
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                lines.append(f"· {label}：鉴权失效（{exc.code}），请更新 {prof['cookie_file'].name}")
            else:
                lines.append(f"· {label}：请求失败（HTTP {exc.code}）")
        except Exception as exc:
            lines.append(f"· {label}：异常（{exc}）")
    return "云端一键签到结果：\n" + "\n".join(lines)


def _cloudstudio_status_all(current_target: str = "") -> str:
    """Query startup status and ComfyUI 8188 availability for all configured Cloud Studio instances."""
    cid_active = _get_active_cloud_id()
    mode = f"云端（当前指向 {_cloud_name(cid_active)}）" if "18188" in str(current_target) else "本机（127.0.0.1:8188）"
    lines: list[str] = [f"当前通道：{mode}"]
    for cid in sorted(CLOUDSTUDIO_PROFILES.keys()):
        prof = CLOUDSTUDIO_PROFILES[cid]
        label = prof["name"]
        headers, err = _cloudstudio_headers(prof)
        if err or not headers:
            lines.append(f"· {label}：{err}")
            continue
        try:
            url = f"https://cloudstudio.net/api/workspace/v2/{prof['space_key']}"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as resp:
                doc = json.loads(resp.read().decode("utf-8", "ignore") or "{}")
            if doc.get("code") not in (0, None):
                lines.append(f"· {label}：查询失败（{doc.get('msg') or doc.get('code')}）")
                continue
            ws_status = (((doc.get("data") or {}).get("status") or {}).get("status")) or "Unknown"
            if ws_status == "Running":
                comfy_txt = "8188 未启动"
                try:
                    c_req = urllib.request.Request(f"{prof['comfy_url']}/system_stats")
                    with urllib.request.urlopen(c_req, timeout=5) as c_resp:
                        if c_resp.status == 200:
                            c_doc = json.loads(c_resp.read().decode("utf-8", "ignore") or "{}")
                            devs = c_doc.get("devices") or []
                            if devs:
                                d0 = devs[0]
                                gname = str(d0.get("name") or "GPU").split(":")[0].strip()
                                v_free = (d0.get("vram_free") or 0) / (1024 ** 3)
                                v_tot = (d0.get("vram_total") or 0) / (1024 ** 3)
                                comfy_txt = f"8188 在线（{gname}，显存 {v_free:.1f}/{v_tot:.1f}GB）"
                            else:
                                comfy_txt = "8188 在线"
                except Exception:
                    pass
                mark = "🟢" if "在线" in comfy_txt else "🟡"
                lines.append(f"· {label}：{mark} 运行中 | {comfy_txt}")
            elif ws_status == "Stopped":
                lines.append(f"· {label}：⚫ 已关机")
            else:
                lines.append(f"· {label}：⚪ {ws_status}")
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                lines.append(f"· {label}：鉴权失效（{exc.code}），请更新 {prof['cookie_file'].name}")
            else:
                lines.append(f"· {label}：查询失败（HTTP {exc.code}）")
        except Exception as exc:
            lines.append(f"· {label}：查询异常（{exc}）")
    cst = _colab_call("status", timeout=20)
    if cst.get("ok"):
        if cst.get("running"):
            c_txt = "8188 在线" if cst.get("comfy_ready") else "8188 未就绪"
            mark = "🟢" if cst.get("comfy_ready") else "🟡"
            lines.append(f"· 云端4 (Colab L4)：{mark} 运行中 | {c_txt}")
        else:
            lines.append("· 云端4 (Colab L4)：⚫ 已关机")
    else:
        lines.append(f"· 云端4 (Colab L4)：{cst.get('msg', '查询失败')}")
    return "\n".join(lines)


def _cloudstudio_stop_all() -> str:
    """Stop all configured Cloud Studio workspaces and Colab L4."""
    lines: list[str] = []
    for cid in sorted(CLOUDSTUDIO_PROFILES.keys()):
        lines.append(f"· {CLOUDSTUDIO_PROFILES[cid]['name']}：{_cloudstudio_power(False, cid)}")
    cres = _colab_call("stop", timeout=60)
    lines.append(f"· 云端4 (Colab L4)：{cres.get('msg', '已停止')}")
    return "云端一键全停结果：\n" + "\n".join(lines)


def _cloudstudio_power(start: bool, profile_id: str | None = None) -> str:
    """Start or stop a specific Cloud Studio GPU workspace using its saved session cookie/cURL."""
    cid = profile_id if profile_id in CLOUDSTUDIO_PROFILES else _get_active_cloud_id()
    prof = CLOUDSTUDIO_PROFILES.get(cid)
    if not prof:
        return "未配置 CloudStudio 云端实例"
    cookie_file: Path = prof["cookie_file"]
    app_id: str = prof["app_id"]
    space_key: str = prof["space_key"]
    label: str = prof["name"]

    headers, err = _cloudstudio_headers(prof)
    if err or not headers:
        return f"（{err}，请先粘贴 cURL/Cookie）"

    action = "enableAutoStart" if start else "stopAndDisableAutoStart"
    url = f"https://cloudstudio.net/api/liteapps/{app_id}/{action}"
    req = urllib.request.Request(url, data=b"{}", method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            status = resp.status
            body = resp.read().decode("utf-8", errors="ignore")
        if status == 200:
            try:
                doc = json.loads(body)
                if not isinstance(doc,dict) or doc.get("code") != 0:
                    return f"{label} 启停失败：响应无效"
            except Exception:
                return f'{label} 启停失败：响应不是 JSON'
            if not start:
                return f"{label} GPU A10 已自动停止（停止扣费）"
            # enableAutoStart alone does not wake a stopped container; trigger the code-server WS handshake
            try:
                import base64 as _b64
                import socket as _sock
                import ssl as _ssl
                req_tok = urllib.request.Request(
                    f"https://cloudstudio.net/api/workspace/{space_key}/sessions",
                    headers=headers,
                )
                with urllib.request.urlopen(req_tok, timeout=10) as r_tok:
                    tok = ((json.loads(r_tok.read().decode("utf-8", "ignore")) or {}).get("data") or {}).get("token") or ""
                if tok:
                    ws_host = prof["comfy_url"].replace("https://", "").replace("http://", "").split("/")[0].replace("--8188.", "--code.")
                    ctx = _ssl.create_default_context()
                    with _sock.create_connection((ws_host, 443), timeout=10) as raw_s:
                        with ctx.wrap_socket(raw_s, server_hostname=ws_host) as ss:
                            ws_key = _b64.b64encode(os.urandom(16)).decode()
                            ws_req = (
                                f"GET /ws/v1/code-server?token={tok} HTTP/1.1\r\n"
                                f"Host: {ws_host}\r\n"
                                f"Upgrade: websocket\r\n"
                                f"Connection: Upgrade\r\n"
                                f"Sec-WebSocket-Key: {ws_key}\r\n"
                                f"Sec-WebSocket-Version: 13\r\n"
                                f"Origin: https://cloudstudio.net\r\n\r\n"
                            )
                            ss.sendall(ws_req.encode())
                            ss.recv(512)
            except Exception as wake_exc:
                return f"{label} 已允许自启，但唤醒连接异常（{wake_exc}）"
            return f"{label} GPU A10 已唤醒开机（约需 15–25 秒 8188 就绪）"
        return f"{label} 启停返回状态 {status}: {body[:120]}"
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return f"{label} 鉴权失效（401/403），请更新 {cookie_file.name}"
        return f"{label} 启停请求失败（HTTP {exc.code}）"
    except Exception as exc:
        return f"{label} 启停请求异常：{exc}"

DEFAULT_CONFIG = {
    # 这个端口是插件自己起的，外面那个 5178 关掉也不影响
    "base_url": "http://127.0.0.1:5179",
    "owner_qq": "",
    "comfy_url": "http://127.0.0.1:8188",
    # 留空 = 用插件自带的 _core/server.mjs；要指别处就填绝对路径
    "server_script": "",
    "node_path": "",
    "comfy_root": "",
    "loras_dir": "",
    "gallery_dir": "",
    "preset_gallery_dir": "",
    "ffmpeg_path": "",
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

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

_local_open = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect()).open

def _limited(resp):
    data = resp.read(64 * 1024**2 + 1)
    if len(data) > 64 * 1024**2:
        raise BridgeError("响应过大")
    return data

def _allowed_target(target, media=False):
    raw = urllib.parse.unquote(target.partition("?")[0])
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return False
    if not raw.startswith("/") or "\\" in raw or any(x in ("", ".", "..") for x in raw.split("/")[1:]):
        return False
    if re.fullmatch(r"/(?:api/)?(?:thumb|preset-thumb)/.+|/api/(?:out|gallery/(?:file|thumb)(?:/.*)?|tags/card-img/.+|prompt-craft/mat-img|roulette/img/.+)", raw):
        return True
    return not media and bool(re.fullmatch(r"/api/(?:items|manga|auto-zh|prompts?|prompt-selected|selected|presets|removed?|scan|dedup|cats|item-cat|tags|costumes|poses|studio|loras-meta|forge|skill|comfy-target|workflows?|gen|gallery|prompt-craft|roulette|models|comfy)(?:/.*)?",raw))

def _weight(value):
    w = float(1 if value is None else value)
    if not math.isfinite(w):
        raise BridgeError("无效权重")
    return max(-2.,min(2.,w))

def _limit_draw(fn):
    @functools.wraps(fn)
    async def submit(self,*args,**kwargs):
        if len(self._watch_tasks) + self._submitting >= 4:
            raise BridgeError("已有四个任务，请稍后再试")
        self._submitting += 1
        try:
            return await fn(self,*args,**kwargs)
        finally:
            self._submitting -= 1
    return submit

def _http(method: str, url: str, body: Any = None, timeout: float = 60) -> Any:
    data = None
    headers: dict[str, str] = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _local_open(req, timeout=timeout) as resp:
            raw = _limited(resp)
    except urllib.error.HTTPError as exc:
        err_raw = b""
        try:
            err_raw = exc.read()
        except Exception:
            pass
        err_msg = ""
        if err_raw:
            err_txt = err_raw.decode("utf-8", "replace")
            try:
                doc = json.loads(err_txt)
                if isinstance(doc, dict):
                    err_msg = str(doc.get("error") or doc.get("msg") or "")
                    detail = doc.get("detail")
                    d_msg = str(detail.get("message") or "") if isinstance(detail, dict) else str(detail or "")
                    if not err_msg and d_msg:
                        err_msg = d_msg
                    elif d_msg and d_msg not in err_msg:
                        err_msg = f"{err_msg}（{d_msg}）" if err_msg else d_msg
            except Exception:
                err_msg = err_txt[:300]
        raise BridgeError(err_msg or f"HTTP {exc.code}: {exc.reason}") from exc
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8", "replace"))


def _download(url: str, dest: Path, timeout: float = 120) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with _local_open(url, timeout=timeout) as resp, open(dest, "wb") as f:
        f.write(_limited(resp))
    return dest


def _shrink(src: Path, limit: int = 900 * 1024) -> Path:
    """发送前把大图压成 jpg。原图动辄 2MB+，走 OneBot highway 上传容易断，
    压到 1MB 以下能明显减少 upload transport failed。失败就原样返回。"""
    try:
        if src.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            return src
        if src.stat().st_size <= limit:
            return src
        from PIL import Image as _PILImage

        dst = src.with_suffix(".send.jpg")
        with _PILImage.open(src) as im:
            im.convert("RGB").save(dst, "JPEG", quality=88, optimize=True)
        if dst.exists() and dst.stat().st_size < src.stat().st_size:
            logger.info(f"[{PLUGIN_NAME}] 发送前压缩 {src.name} {src.stat().st_size // 1024}KB -> {dst.stat().st_size // 1024}KB")
            return dst
        return src
    except Exception as e:
        logger.warning(f"[{PLUGIN_NAME}] 压缩失败，按原图发: {e}")
        return src


def _raw(method: str, url: str, data: bytes | None = None, ctype: str = "", timeout: float = 60):
    """原样转发：返回 (状态码, Content-Type, 字节)。给面板当代理用，不解析 JSON。"""
    headers = {"Accept": "*/*"}
    if data is not None:
        headers["Content-Type"] = ctype or "application/json"
    url = urllib.parse.quote(url, safe="%:/?&=+,@!$'()*;~")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _local_open(req, timeout=timeout) as resp:
            return resp.status, resp.headers.get("Content-Type", "application/octet-stream"), _limited(resp)
    except urllib.error.HTTPError as e:
        return e.code, (e.headers.get("Content-Type") if e.headers else None) or "text/plain", _limited(e)

def _match_one(hay: str, needle: str) -> float:
    """粗匹配：完全等于 1.0，包含 0.6，去空格/下划线/短横线后包含 0.55，否则 0。"""
    h = str(hay or "").lower()
    n = str(needle or "").lower().strip()
    if not n:
        return 0.0
    if h == n:
        return 1.0
    if n in h:
        return 0.6
    hn = re.sub(r"[\s_\-]+", "", h)
    nn = re.sub(r"[\s_\-]+", "", n)
    if nn and nn in hn:
        return 0.55
    return 0.0


@register(PLUGIN_NAME, "xixi", "绘图终端：聊天里换画风、调权重、直接出图", "1.0.0")
class LoraMenuPlugin(Star):
    def __init__(self, context: Context, config: dict | None = None):
        super().__init__(context)
        raw = config if isinstance(config, dict) else {}
        self.cfg: dict[str, Any] = {**DEFAULT_CONFIG, **raw}
        self.base = str(self.cfg.get("base_url") or DEFAULT_CONFIG["base_url"]).rstrip("/")
        self.comfy_url = str(self.cfg.get("comfy_url") or DEFAULT_CONFIG["comfy_url"]).rstrip("/")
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
        self._server_lock = asyncio.Lock()
        self._cloud_lock = asyncio.Lock()
        self._submitting = 0
        self._roul_port = int(os.environ.get("LORA_ROULETTE_PORT") or 3010)
        self._roul_base = f"http://127.0.0.1:{self._roul_port}"
        self._roul_proc: asyncio.subprocess.Process | None = None
        self._roul_owned = False
        self._roul_lock = asyncio.Lock()

    def _owner_qq(self) -> str:
        return str(self.cfg.get("owner_qq") or OWNER_QQ or "").strip()

    def _is_owner(self, event: AstrMessageEvent) -> bool:
        if event.is_admin():
            return True
        oq = self._owner_qq()
        return bool(oq and str(event.get_sender_id()) == oq)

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
        return Response(
            await asyncio.to_thread(page.read_text, encoding="utf-8"),
            mimetype="text/html",
            headers={"Cache-Control": "no-store, no-cache, must-revalidate", "Pragma": "no-cache"},
        )

    def _roulette_dir(self) -> Path:
        return Path(__file__).resolve().parent / "_core" / "roulette"

    def _roulette_data_dir(self) -> Path:
        return self.data_dir / "roulette"

    def _seed_roulette_data(self) -> None:
        src_data = self._roulette_dir() / "data"
        dst_root = self._roulette_data_dir()
        dst_data = dst_root / "data"
        dst_img = dst_root / "images"
        dst_data.mkdir(parents=True, exist_ok=True)
        dst_img.mkdir(parents=True, exist_ok=True)
        for fn in ("defaults.json", "instances.json"):
            s = src_data / fn
            d = dst_data / fn
            if s.is_file() and not d.is_file():
                d.write_bytes(s.read_bytes())

    async def _roulette_probe(self) -> bool:
        try:
            r = await asyncio.to_thread(_http, "GET", f"{self._roul_base}/api/instances", None, 2.0)
            return isinstance(r, dict) and isinstance(r.get("instances"), list) and "active" in r
        except Exception:
            return False

    async def _ensure_roulette_server(self) -> None:
        async with self._roul_lock:
            if await self._roulette_probe():
                return
            if self._roul_owned and self._roul_proc and self._roul_proc.returncode is None:
                raise BridgeError("轮盘进程仍在运行，暂未响应")
            rdir = self._roulette_dir()
            script = rdir / "server.mjs"
            if not script.is_file():
                raise BridgeError(f"未找到 LoRA 轮盘服务：{script}")
            await asyncio.to_thread(self._seed_roulette_data)
            node = self._node()
            flags = 0x08000000 if os.name == "nt" else 0
            env = dict(os.environ)
            env["PORT"] = str(self._roul_port)
            env["HOST"] = "127.0.0.1"
            env["COMFY"] = self.comfy_url
            env.setdefault("LORA_MENU_BASE", self.base)
            env["ROULETTE_DATA_DIR"] = str(self._roulette_data_dir() / "data")
            env["ROULETTE_IMG_DIR"] = str(self._roulette_data_dir() / "images")
            self._roul_proc = await asyncio.create_subprocess_exec(
                node,
                str(script),
                cwd=tempfile.gettempdir(),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                env=env,
                creationflags=flags,
            )
            self._roul_owned = True
            try:
                for _ in range(32):
                    if self._roul_proc.returncode is not None:
                        raise BridgeError(f"LoRA 轮盘启动失败（退出码 {self._roul_proc.returncode}）")
                    if await self._roulette_probe():
                        logger.info(f"[{PLUGIN_NAME}] LoRA 轮盘已启动 {self._roul_base} pid={self._roul_proc.pid}")
                        return
                    await asyncio.sleep(0.25)
                raise BridgeError(f"LoRA 轮盘启动超时，请检查 Node.js 与端口 {self._roul_port}")
            except BaseException:
                await self._stop_owned_roulette()
                raise

    async def _kill_roulette(self) -> None:
        async with self._roul_lock:
            await self._stop_owned_roulette()

    async def _stop_owned_roulette(self) -> None:
        p = self._roul_proc
        if not p or not self._roul_owned:
            return
        try:
            if p.returncode is None:
                p.terminate()
                try:
                    await asyncio.wait_for(p.wait(), timeout=4.0)
                except asyncio.TimeoutError:
                    p.kill()
                    await asyncio.wait_for(p.wait(), timeout=4.0)
        except Exception as exc:
            logger.warning(f"[{PLUGIN_NAME}] 轮盘关闭失败：{exc}")
        finally:
            if p.returncode is not None:
                self._roul_proc = None
                self._roul_owned = False

    def _build_roulette_html(self) -> str:
        import base64 as _b64
        pub = self._roulette_dir() / "public"
        css = (pub / "style.css").read_text(encoding="utf-8")
        app_js = (pub / "app.js").read_text(encoding="utf-8")
        def _mod_uri(name: str) -> str:
            raw = (pub / "vendor" / name).read_bytes()
            return "data:text/javascript;base64," + _b64.b64encode(raw).decode("ascii")
        imp = json.dumps({
            "imports": {
                "preact": _mod_uri("preact.module.js"),
                "preact/hooks": _mod_uri("hooks.module.js"),
                "htm": _mod_uri("htm.module.js"),
            }
        })
        app_safe = app_js.replace("</script", "<\\/script")
        css_safe = css.replace("</style", "<\\/style")
        bridge = r"""<script>
(function(){
  var frameId = Math.random().toString(36).slice(2) + '_';
  var seq = 0, pend = new Map(), imgPend = new Map(), imgCache = new Map();
  window.addEventListener('message', function(ev){
    if (ev.source !== window.parent) return;
    var d = ev.data;
    if (!d || typeof d !== 'object') return;
    if (d.__roul_res && pend.has(d.id)) {
      var cb = pend.get(d.id); pend.delete(d.id); cb(d);
    } else if (d.__roul_img_res && imgPend.has(d.id)) {
      var icb = imgPend.get(d.id); imgPend.delete(d.id); icb(d);
    } else if (d.type === 'amane-theme') {
      if (document.body) document.body.classList.toggle('amane-night', !!d.night);
    }
  });
  var origFetch = window.fetch ? window.fetch.bind(window) : null;
  window.fetch = function(input, init){
    var url = typeof input === 'string' ? input : ((input && input.url) || '');
    if (!url.startsWith('/api/')) return origFetch ? origFetch(input, init) : Promise.reject(new Error('blocked'));
    var method = ((init && init.method) || (input && input.method) || 'GET').toUpperCase();
    var body = null;
    if (init && init.body != null) {
      if (typeof init.body === 'string') {
        try { body = JSON.parse(init.body); } catch { body = init.body; }
      } else { body = init.body; }
    }
    var id = 'rr_' + frameId + (++seq);
    var mapped = '/api/roulette/' + url.slice(5);
    return new Promise(function(resolve, reject){
      var tm = setTimeout(function(){ pend.delete(id); reject(new Error('请求超时')); }, 120000);
      pend.set(id, function(msg){
        clearTimeout(tm);
        var txt = typeof msg.raw === 'string' ? msg.raw : JSON.stringify(msg.data == null ? {} : msg.data);
        var ok = msg.status ? (msg.status >= 200 && msg.status < 300) : (msg.ok !== false);
        resolve({
          ok: ok,
          status: msg.status || (ok ? 200 : 500),
          headers: { get: function(k){ return /^content-type$/i.test(k) ? 'application/json; charset=utf-8' : null; } },
          json: function(){ try { return Promise.resolve(JSON.parse(txt)); } catch(e) { return Promise.resolve({}); } },
          text: function(){ return Promise.resolve(txt); }
        });
      });
      window.parent.postMessage({ __roul_req: 1, id: id, method: method, path: mapped, body: body }, '*');
    });
  };
  function rewriteImg(el){
    if (!el || el.tagName !== 'IMG') return;
    var src = el.getAttribute('src') || '';
    if (!src.startsWith('/images/')) return;
    el.setAttribute('data-roul-src', src);
    el.removeAttribute('src');
    if (imgCache.has(src)) { el.setAttribute('src', imgCache.get(src)); return; }
    var id = 'ri_' + frameId + (++seq);
    imgPend.set(id, function(msg){
      if (msg && msg.dataUrl) {
        if (imgCache.size > 240) imgCache.delete(imgCache.keys().next().value);
        imgCache.set(src, msg.dataUrl);
        if (el.getAttribute('data-roul-src') === src) el.setAttribute('src', msg.dataUrl);
      }
    });
    window.parent.postMessage({ __roul_img: 1, id: id, path: '/api/roulette/img' + src }, '*');
  }
  var mo = new MutationObserver(function(muts){
    for (var i = 0; i < muts.length; i++) {
      var m = muts[i];
      if (m.type === 'attributes' && m.attributeName === 'src') rewriteImg(m.target);
      else if (m.addedNodes) {
        for (var j = 0; j < m.addedNodes.length; j++) {
          var n = m.addedNodes[j];
          if (n.nodeType !== 1) continue;
          if (n.tagName === 'IMG') rewriteImg(n);
          else if (n.querySelectorAll) { n.querySelectorAll('img[src^="/images/"]').forEach(rewriteImg); }
        }
      }
    }
  });
  document.addEventListener('DOMContentLoaded', function(){
    document.querySelectorAll('img[src^="/images/"]').forEach(rewriteImg);
    mo.observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ['src'] });
  });
})();
</script>"""
        return (
            "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\" />"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />"
            "<title>LoRA Roulette</title>"
            f"<style>{css_safe}</style>"
            f"{bridge}"
            f"<script type=\"importmap\">{imp}</script>"
            "</head><body><div id=\"app\"></div>"
            f"<script type=\"module\">{app_safe}</script>"
            "</body></html>"
        )

    async def _proxy(self):
        """面板 → 5178 的通用转发。

        GET  ：?p=/api/xxx
        POST ：body 里带 {"__target": "/api/xxx", "__payload": {...}}
               AstrBot 的页面桥不允许 endpoint 带 query，所以目标路径从 body 里走。
        """
        target = (quart_request.args.get("p") or "").strip()
        req_method = quart_request.method
        data = None
        ctype = quart_request.headers.get("Content-Type") or "application/json"
        if quart_request.method == "POST":
            if (quart_request.content_length or 0) > 48*1024**2:
                return Response(status=413)
            incoming = bytearray()
            async for chunk in quart_request.body:
                if len(incoming) + len(chunk) > 48*1024**2:
                    return Response(status=413)
                incoming.extend(chunk)
            raw_body = bytes(incoming)
            if len(raw_body)>48*1024**2:
                return Response(status=413)
            if not target and raw_body:
                box = None
                try:
                    box = json.loads(raw_body.decode("utf-8", "replace"))
                except Exception:
                    box = None
                if isinstance(box, dict) and isinstance(box.get("__target"), str):
                    target = box["__target"].strip()
                    m_ovr = str(box.get("__method") or "").strip().upper()
                    if m_ovr in ("GET", "POST", "DELETE", "PUT", "PATCH"):
                        req_method = m_ovr
                    payload = box.get("__payload", {})
                    if payload is None:
                        payload = {}
                    if isinstance(payload, dict) and isinstance(payload.get("__roul_method"), str):
                        rm = payload.pop("__roul_method").strip().upper()
                        if rm in ("GET", "POST", "DELETE", "PUT", "PATCH"):
                            req_method = rm
                    data = None if req_method in ("GET", "DELETE") else json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    ctype = "application/json"
            else:
                data = raw_body
        if quart_request.method == 'POST' and req_method == 'POST' and data is None:
            data = raw_body
        if not _allowed_target(target):
            return Response(
                json.dumps({"ok": False, "error": "p 参数要是以 / 开头的路径"}, ensure_ascii=False),
                status=400, mimetype="application/json",
            )
        if target.startswith("/api/roulette/"):
            try:
                sub_path = urllib.parse.urlsplit(target).path
                if sub_path == "/api/roulette/html":
                    await self._ensure_roulette_server()
                    html_doc = await asyncio.to_thread(self._build_roulette_html)
                    return Response(
                        json.dumps({"ok": True, "html": html_doc}, ensure_ascii=False),
                        status=200, mimetype="application/json",
                    )
                await self._ensure_roulette_server()
                fwd_target = "/api/" + target[len("/api/roulette/"):]
                code, ct, raw = await asyncio.to_thread(
                    _raw, req_method, self._roul_base + fwd_target, data, ctype, 120
                )
                mime = (ct or "").split(";")[0].strip() or "application/json"
                return Response(raw, status=code, mimetype=mime)
            except Exception as e:
                return Response(
                    json.dumps({"ok": False, "error": f"LoRA 轮盘接口错误：{e}"}, ensure_ascii=False),
                    status=502, mimetype="application/json",
                )
        if target.startswith("/api/prompt-craft/"):
            try:
                _pc_path = urllib.parse.urlsplit(target).path
                if _pc_path in ("/api/prompt-craft/cloud-status", "/api/prompt-craft/cloud-switch"):
                    code, ct, raw = await self._handle_pc_cloud(
                        quart_request.method, target, data
                    )
                    return Response(raw, status=code, content_type=ct)
                hub = await asyncio.to_thread(_get_pc_hub)
                code, ct, raw = await hub.handle_proxy_request(
                    quart_request.method, target, data, context=self.context
                )
                return Response(raw, status=code, content_type=ct)
            except Exception as e:
                return Response(
                    json.dumps({"ok": False, "error": f"构图工坊接口错误：{e}"}, ensure_ascii=False),
                    status=500, mimetype="application/json",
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
        if not _allowed_target(target, True):
            return Response(
                json.dumps({"ok": False, "error": "p 参数要是以 / 开头的路径"}, ensure_ascii=False),
                status=400, mimetype="application/json",
            )

        if target.startswith("/api/prompt-craft/mat-img"):
            try:
                hub = await asyncio.to_thread(_get_pc_hub)
                code, ct, raw = await hub.handle_proxy_request("GET", target, None, context=self.context)
            except Exception as e:
                return Response(
                    json.dumps({"ok": False, "error": f"素材图读取失败：{e}"}, ensure_ascii=False),
                    status=500, mimetype="application/json",
                )
        elif target.startswith("/api/roulette/img/"):
            try:
                await self._ensure_roulette_server()
                fwd = "/" + target[len("/api/roulette/img/"):]
                code, ct, raw = await asyncio.to_thread(_raw, "GET", self._roul_base + fwd, None, "", 120)
            except Exception as e:
                return Response(
                    json.dumps({"ok": False, "error": f"轮盘图片读取失败：{e}"}, ensure_ascii=False),
                    status=502, mimetype="application/json",
                )
        else:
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
        target = "/" + urllib.parse.quote(sub or "",safe="/")
        if qs:
            target += "?" + qs
        if not _allowed_target(target, True):
            return Response(status=403)
        if target.startswith("/api/prompt-craft/mat-img"):
            try:
                hub = await asyncio.to_thread(_get_pc_hub)
                code, ct, raw = await hub.handle_proxy_request("GET", target, None, context=self.context)
                return Response(raw, status=code, content_type=ct, headers={"Cache-Control": "public, max-age=86400"})
            except Exception as e:
                return Response(f"素材图读取失败：{e}", status=500, mimetype="text/plain")
        if target.startswith("/api/roulette/img/"):
            try:
                await self._ensure_roulette_server()
                fwd = "/" + target[len("/api/roulette/img/"):]
                code, ct, raw = await asyncio.to_thread(_raw, "GET", self._roul_base + fwd, None, "", 120)
                mime = (ct or "").split(";")[0].strip() or "application/octet-stream"
                return Response(raw, status=code, mimetype=mime, headers={"Cache-Control": "public, max-age=86400"})
            except Exception as e:
                return Response(f"轮盘图片读取失败：{e}", status=502, mimetype="text/plain")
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
        await self._kill_roulette()

    # ---------- 5178 ----------

    async def api(self, method: str, path: str, body: Any = None, timeout: float = 60) -> Any:
        try:
            return await asyncio.to_thread(_http, method, self.base + path, body, timeout)
        except BridgeError:
            raise
        except Exception:
            # 5179 没响应：可能进程被外部清掉了，拉一次再试
            if method.upper() != 'GET':
                raise
            if getattr(self, "_reviving", False):
                raise
            self._reviving = True
            try:
                logger.warning(f"[{PLUGIN_NAME}] {self.base} 连不上，尝试重新拉起面板服务")
                await self.ensure_server()
            finally:
                self._reviving = False
            return await asyncio.to_thread(_http, method, self.base + path, body, timeout)

    async def probe(self, timeout: float = 1.5) -> bool:
        try:
            await asyncio.to_thread(_http,"GET",self.base+"/api/presets",None,timeout)
            return True
        except Exception:
            return False

    def _node(self) -> str:
        cands = [
            str(self.cfg.get("node_path") or "").strip(),
            shutil.which("node") or "",
            str(Path.home() / ".astrbot_launcher" / "components" / "nodejs" / "node.exe"),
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
        async with self._server_lock:
            await self._start_server()

    async def _restore_proxy(self):
        cid = _get_active_cloud_id()
        if cid == "4":
            status = await asyncio.to_thread(_colab_call,"status",30)
            if not status.get("ok") or not status.get("url"):
                logger.warning("云端4 未返回在线地址，请手动启动")
                return
            url = status["url"]
        else:
            url = CLOUDSTUDIO_PROFILES[cid]["comfy_url"]
        await asyncio.to_thread(_ensure_cloud_proxy,url)

    async def _start_server(self):
        if await self.probe():
            self._owned = bool(self._owned and self._proc and self._proc.returncode is None)
            try:
                cur_r = await asyncio.to_thread(_http, "GET", f"{self.base}/api/comfy-target", None, 3)
                if cur_r.get("comfy"):
                    self.comfy_url = str(cur_r["comfy"]).rstrip("/")
            except Exception:
                pass
            if "18188" in self.comfy_url:
                await self._restore_proxy()
            logger.info(f"[{PLUGIN_NAME}] {self.base} 已经在跑了，直接用 (ComfyUI={self.comfy_url})")
            return
        if self._owned and self._proc and self._proc.returncode is None:
            raise BridgeError('面板进程仍在运行，暂未响应')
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
        await asyncio.to_thread(self._seed_data_dir)
        if "18188" in self.comfy_url:
            await self._restore_proxy()
        env["LORA_MENU_DATA"] = str(self.data_dir)
        env["LORA_MENU_COMFY"] = self.comfy_url
        comfy_root = str(self.cfg.get("comfy_root") or "").strip()
        loras_dir = str(self.cfg.get("loras_dir") or "").strip()
        gallery_dir = str(self.cfg.get("gallery_dir") or "").strip()
        preset_gal = str(self.cfg.get("preset_gallery_dir") or "").strip()
        ffmpeg_path = str(self.cfg.get("ffmpeg_path") or "").strip()
        if comfy_root:
            env["LORA_MENU_COMFY_ROOT"] = comfy_root
            if not loras_dir:
                auto_lora = Path(comfy_root) / "models" / "loras"
                if auto_lora.is_dir():
                    loras_dir = str(auto_lora)
        if loras_dir:
            env["LORA_MENU_LORAS"] = loras_dir
        if gallery_dir:
            env["LORA_MENU_GALLERY_DIR"] = gallery_dir
        if preset_gal:
            env["LORA_MENU_GALLERY"] = preset_gal
        if ffmpeg_path:
            env["LORA_MENU_FFMPEG"] = ffmpeg_path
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
        await self.kill_server()
        await self._kill_roulette()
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

        if not p or not self._owned or p.returncode is not None:
            return
        try:
            if os.name == "nt":
                killer = await asyncio.create_subprocess_exec(
                    "taskkill", "/F", "/T", "/PID", str(p.pid),
                    creationflags=0x08000000,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(killer.wait(), 10)
            else:
                p.terminate()
            await asyncio.wait_for(p.wait(), 10)
            logger.info(f"[{PLUGIN_NAME}] 面板服务已关")
        except Exception as e:
            logger.warning(f"[{PLUGIN_NAME}] 关面板服务没干净：{e}")
        finally:
            if p.returncode is not None:
                self._proc = None
                self._owned = False
                if self._pump_task:
                    self._pump_task.cancel()
                    await asyncio.gather(self._pump_task,return_exceptions=True)
                    self._pump_task = None
                self._tail.clear()

    async def restart_server(self) -> None:
        if self._server_lock.locked():
            raise BridgeError("面板启动中")
        if await self.probe():
            if not self._owned:
                raise BridgeError("这个端口的服务是外面起的、不是插件起的，去那边重起吧")
        await self.kill_server()
        await self._kill_roulette()
        await asyncio.sleep(0.5)
        if self._owned and self._proc and self._proc.returncode is None:
            raise BridgeError('旧面板进程仍在运行')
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
        """优先用 /api/presets 返回的实时 chain，其次回退读 presets.json。"""
        live = preset.get("chain")
        if isinstance(live, list):
            return list(live)
        for cand in (self.data_dir / "presets.json", self.presets_file()):
            try:
                if not cand.exists():
                    continue
                j = json.loads(cand.read_text(encoding="utf-8"))
                for item in j.get("presets") or []:
                    if item.get("id") == preset.get("id") or item.get("name") == preset.get("name"):
                        return list(item.get("chain") or [])
            except Exception as e:
                logger.warning(f"[{PLUGIN_NAME}] 读 presets.json 失败 {cand}：{e}")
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
            for idx, field in enumerate(("stem", "file", "name", "display", "loader", "desc")):
                s = _match_one(it.get(field), name)
                if s <= 0:
                    continue
                # 优先精确匹配文件名/stem，desc 仅作为兜底
                weight_mul = 0.5 if field == "desc" else (1.0 - idx * 0.03)
                eff = s * weight_mul
                if eff > score:
                    best, score = it, eff
        return best if score > 0 else None

    @staticmethod
    def _parse_loras_spec(spec: str, known=()) -> list[tuple[str, float]]:
        """解析 LoRA 规格串（支持 JSON 数组或 '名字:权重' / '名字 权重' 多条分隔）。"""
        s = (spec or "").strip()
        if not s:
            return []
        if s.startswith("["):
            arr = json.loads(s)
            if not isinstance(arr, list):
                raise ValueError("JSON 必须是数组")
            out = []
            for row in arr:
                if isinstance(row, dict):
                    nm = str(row.get("loader") or row.get("name") or row.get("file") or "").strip()
                    w = _weight(row.get("weight", 1.0))
                elif isinstance(row, str):
                    nm, w = row.strip(), 1.0
                else:
                    continue
                if nm:
                    out.append((nm, max(-2.0, min(2.0, w))))
            return out
        out = []
        for raw_part in re.split(r"[\n,，、;；]+", s):
            part = raw_part.strip()
            if not part:
                continue
            m = re.match(r"^(.+?)\s*[:：=@\s]\s*([+-]?\d+(?:\.\d+)?)\s*$", part)
            if m and part.casefold() not in known:
                nm, w = m.group(1).strip(), float(m.group(2))
            else:
                nm, w = part, 1.0
            if nm:
                out.append((nm, max(-2.0, min(2.0, w))))
        return out

    # ---------- 出图 ----------

    @_limit_draw
    async def submit_gen(
        self,
        prompt: str,
        chain: list[dict] | None = None,
        steps: int = 0,
        width: int = 0,
        height: int = 0,
        workflow: str = "",
    ) -> str:
        chain = list(chain if chain is not None else await self.selected())
        loras = [
            {"loader": c.get("loader") or c.get("name"), "weight": _weight(c.get("weight"))}
            for c in chain
            if (c.get("loader") or c.get("name"))
        ]
        params: dict[str, Any] = {}
        wf = str(workflow or self.cfg.get("workflow") or "").strip()
        if wf:
            params["workflow"] = wf
            params.update(base="",kind="")
            for code, base in self.FLOW_BASE.items():
                if wf == self.FLOWS.get(code):
                    params.update(base=base,kind="unet")
        # 只有显式给了值才写进去 —— 服务端对 w/h 是「显式才覆盖」，写 0 反而会把尺寸弄坏
        if width and width > 0:
            params["w"] = int(width)
        if height and height > 0:
            params["h"] = int(height)
        eff_steps = int(steps or self.cfg.get("default_steps") or 0)
        if not 0 <= eff_steps <= 150 or max(width or 0,height or 0)>4096:
            raise BridgeError('步数或尺寸超限')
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
            if state == "unknown":
                last = str(st.get("msg") or last or "还没进历史，可能在排队")
                continue
            if state == "done":
                try:
                    await self._deliver(umo, st)
                except Exception as exc:
                    await self.say(umo, f"回图失败：{exc}")
                return
            if state == "error":
                msg = st.get("error") or st.get("msg") or last or "服务端没说是啥"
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
            if not url.startswith("/api/out?") or not _allowed_target(url,True):
                continue
            url = self.base + url
            dest = out_dir / f"{stamp}-{uuid.uuid4().hex[:10]}{Path(name).suffix if Path(name).suffix.lower() in ('.png','.jpg','.jpeg','.webp') else '.png'}" 

            try:
                await asyncio.to_thread(_download, url, dest)
            except Exception as e:
                logger.warning(f"[{PLUGIN_NAME}] 下图失败 {url}: {e}")
                continue
            send_path = await asyncio.to_thread(_shrink, dest)
            chain = MessageChain()
            chain.chain.append(Image.fromFileSystem(str(send_path)))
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

    @filter.command("c", alias={"lora"})
    async def cmd_lora(self, event: AstrMessageEvent):
        raw = (event.message_str or "").strip()
        parts = raw.split()
        if parts and parts[0].lstrip("/").lower() in ("lora", "lorem", "c"):
            parts = parts[1:]
        sub = parts[0] if parts else ""
        rest = parts[1:]
        umo = event.unified_msg_origin

        if sub in ("实例","实列","服务器","instances","目标","comfy","勾","设","权重","set","取消","去掉","删","unset") and not self._is_owner(event):
            yield event.plain_result("仅主人或管理员可用")
            return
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

            if sub in ("现在", "selected", "当前"):
                chain = await self.selected()
                if not chain:
                    yield event.plain_result("现在一条 lora 都没挂")
                    return
                lines = [f"· {c.get('loader')} @ {c.get('weight')}" for c in chain]
                yield event.plain_result(f"当前 {len(chain)} 条：\n" + "\n".join(lines))
                return

            if sub in ("重起", "重启", "restart"):
                if not self._is_owner(event):
                    yield event.plain_result("仅主人可使用该指令。")
                    return
                await self.restart_server()
                yield event.plain_result(f"面板服务拉起来了（当前 ComfyUI：{self.comfy_url}）")
                return

            if sub in ("切colab", "colab", "切云端", "切云端1", "切云端2", "切云端3", "切云端4"):
                if not self._is_owner(event):
                    yield event.plain_result("仅主人可使用切换/启停云端指令。")
                    return
                if sub == "切云端1" or (sub == "切云端" and rest and rest[0] == "1"):
                    cid = "1"
                elif sub == "切云端2" or (sub == "切云端" and rest and rest[0] == "2"):
                    cid = "2"
                elif sub == "切云端3" or (sub == "切云端" and rest and rest[0] == "3"):
                    cid = "3"
                elif sub in ("切云端4", "切colab", "colab") or (sub == "切云端" and rest and rest[0] == "4"):
                    cid = "4"
                else:
                    if rest:
                        raise BridgeError('云端编号无效')
                    cid = _get_active_cloud_id()

                if cid == "4":
                    yield event.plain_result("正在启动 云端4 (Colab L4) 并挂载 Drive 模型与 ComfyUI，首次启动约需 1～2 分钟，请稍候…")
                _, msg = await self._switch_cloud_or_local(cid)
                yield event.plain_result(msg)
                return

            if sub in ("启动云端", "启动云端1", "启动云端2", "启动云端3", "启动云端4"):
                if not self._is_owner(event):
                    yield event.plain_result("仅主人可使用切换/启停云端指令。")
                    return
                if sub in ("启动云端1", "启动云端2", "启动云端3", "启动云端4"):
                    cid = sub[-1]
                elif rest and (rest[0] in CLOUDSTUDIO_PROFILES or rest[0] == "4"):
                    cid = rest[0]
                elif rest and rest[0] in ("全部", "所有", "all"):
                    msgs = []
                    for k in sorted(CLOUDSTUDIO_PROFILES.keys()):
                        msgs.append(f"· {CLOUDSTUDIO_PROFILES[k]['name']}：{await asyncio.to_thread(_cloudstudio_power, True, k)}")
                    cres = await asyncio.to_thread(_colab_call, "start", 540)
                    msgs.append(f"· 云端4 (Colab L4)：{cres.get('msg', '')}")
                    yield event.plain_result("云端启动结果：\n" + "\n".join(msgs))
                    return
                else:
                    if rest:
                        raise BridgeError('云端编号无效')
                    cid = _get_active_cloud_id()
                if cid == "4":
                    yield event.plain_result("正在启动 云端4 (Colab L4)，请稍候…")
                    async with self._cloud_lock:
                        cres = await asyncio.to_thread(_colab_call, "start", 540)
                        if cres.get("ok") and cres.get("url"):
                            await asyncio.to_thread(_ensure_cloud_proxy, cres["url"])
                            _set_active_cloud_id(cid)
                            yield event.plain_result(f"云端4 (Colab L4)：{cres.get('msg', '')}\n公网地址：{cres['url']}\n本地代理：http://127.0.0.1:18188")
                        else:
                            yield event.plain_result(f"云端4 (Colab L4)：{cres.get('msg', '')}")
                    return
                if self._cloud_lock.locked():
                    raise BridgeError("正在切换云端")
                cs_msg = await asyncio.to_thread(_cloudstudio_power, True, cid)
                yield event.plain_result(cs_msg)
                return

            if sub in ("全停", "停所有", "停全部", "全部停止", "stopall"):
                if not self._is_owner(event):
                    yield event.plain_result("仅主人可使用切换/启停云端指令。")
                    return
                yield event.plain_result("正在停止全部云端并同步切回本机 8188（如本机未开将自动拉起）…")
                async with self._cloud_lock:
                    cs_msg = await asyncio.to_thread(_cloudstudio_stop_all)
                    local_summary = await self._finalize_local_switch()

                yield event.plain_result(f"{cs_msg}\n\n{local_summary}")
                return

            if sub in ("切本机", "本机", "local"):
                if not self._is_owner(event):
                    yield event.plain_result("仅主人可使用切换/启停云端指令。")
                    return
                yield event.plain_result("正在停止当前云端并切回本机 8188（如本机未开将自动拉起）…")
                _, msg = await self._switch_cloud_or_local("local")
                yield event.plain_result(msg)
                return

            if sub in ("机时", "算力", "余额", "quota"):
                if not self._is_owner(event):
                    yield event.plain_result("仅主人可查询云端机时。")
                    return
                res_txt = await asyncio.to_thread(_cloudstudio_quota_all)
                yield event.plain_result(res_txt)
                return

            if sub in ("签到", "打卡", "领机时", "signin", "checkin"):
                if not self._is_owner(event):
                    yield event.plain_result("仅主人可执行云端签到。")
                    return
                res_txt = await asyncio.to_thread(_cloudstudio_checkin_all)
                yield event.plain_result(res_txt)
                return

            if sub in ("状态", "云端状态", "status", "st"):
                if not self._is_owner(event):
                    yield event.plain_result("仅主人可查看云端服务器状态。")
                    return
                r = await self.api("GET","/api/comfy-target",timeout=5)
                cur = r.get("comfy", self.comfy_url)
                res_txt = await asyncio.to_thread(_cloudstudio_status_all, cur)
                yield event.plain_result(res_txt)
                return

            if sub in ("实例", "实列", "服务器", "instances"):
                r = await self.api("GET","/api/comfy-target",timeout=5)
                cur = r.get("comfy", self.comfy_url)
                cid = _get_active_cloud_id()
                mode = f"云端（当前指向 {_cloud_name(cid)}）" if "18188" in str(cur) else "本机（127.0.0.1:8188）"
                msg = (
                    f"当前通道：{mode}\n"
                    f"当前地址：{cur}\n\n"
                    "可用实例与切换指令（仅主人）：\n"
                    "· /c 状态 — 一键查看云端 1/2/3/4 开机与 8188 状态\n"
                    "· /c 切云端1 / 2 / 3 / 4 — 启动对应云端并切到云端跑图（/c 切colab 直切云端4）\n"
                    "· /c 切本机 — 切回本地8188并自动停掉当前云端\n"
                    "· /c 启动云端 [1/2/3/4] — 单独启动指定（或当前）云端\n"
                    "· /c 全停 — 一键关停所有云端（1/2/3/4）\n"
                    "· /c 机时 — 查看所有云端账号剩余机时/CU与签到状态\n"
                    "· /c 签到 — 一键给所有云端账号每日签到领 +2 机时\n"
                    "· /c 目标 — 查看当前 ComfyUI 地址\n"
                    "· /c 实例 — 查看本列表"
                )
                yield event.plain_result(msg)
                return

            if sub in ("目标", "comfy"):
                r = await self.api("GET","/api/comfy-target",timeout=5)
                yield event.plain_result(f"当前 ComfyUI：{r.get('comfy', self.comfy_url)}")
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
                        weight = _weight(tok)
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
                preset = next((p for p in await self.presets() if rest[0].casefold() in (str(p.get('name')).casefold(),str(p.get('id')).casefold())),None)
                prompt_words = rest
                if preset:
                    chain = await asyncio.to_thread(self.chain_for, preset)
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
        "m3": "__manga__",   # 漫画工作台：不走 /api/gen，改调 manga.mjs render
        "m4": "MOSS-Image-miaomiaoHarem-32步.json",   # miaomiaoHarem 底模，32 步
    }

    # 这几条流各自要覆盖的底模；没写就沿用 forge.json 里原来的 base
    FLOW_BASE = {
        "m2": "moss_image_sft_int8_convrot.safetensors",
        "m4": "Moss_image\\Moss-动漫miaomiaoHaremMOSS_baseV10_int8.safetensors",
    }

    MARK_FILE = Path(os.getenv("LORA_MENU_MARK_FILE") or str(Path(tempfile.gettempdir()) / f"{PLUGIN_NAME}_current_flow.json"))

    def _mark_flow(self, code: str) -> None:
        try:
            self.MARK_FILE.parent.mkdir(parents=True, exist_ok=True)
            _pc_hub._atomic(self.MARK_FILE,json.dumps({"flow":code,"at":time.strftime("%Y-%m-%d %H:%M:%S")},ensure_ascii=False))

        except Exception as e:
            logger.warning(f"[{PLUGIN_NAME}] 写当前流标记失败：{e}")

    async def _switch_flow(self, event: AstrMessageEvent, code: str):
        if not event.is_admin():
            return
        name = self.FLOWS.get(code)
        if not name:
            return
        # m3 = 漫画工作台：没有 ComfyUI 工作流可写，只落标记
        if name.startswith("__"):
            await asyncio.to_thread(self._mark_flow, code)
            logger.info(f"[{PLUGIN_NAME}] 切到 {code}")
            yield event.plain_result("切换成功")
            return
        try:
            params = {"base":"","kind":"","workflow": name}
            base = self.FLOW_BASE.get(code)
            if base:
                params["base"] = base
                params["kind"] = "unet"
            j = await self.api(
                "POST",
                "/api/gen/settings",
                {"params": params},
                timeout=30,
            )
            if not (j or {}).get("ok"):
                raise BridgeError(f"写工作流失败：{j}")
            await asyncio.to_thread(self._mark_flow, code)
            logger.info(f"[{PLUGIN_NAME}] 切到 {code} = {name}")
            yield event.plain_result("切换成功")
        except Exception as e:
            logger.warning(f"[{PLUGIN_NAME}] 切 {code} 失败：{e}")
            yield event.plain_result(f"切不过去：{e}")

    async def _ensure_local_workflow_compatible(self) -> str:
        """If active workflow is cloud-only/cloud-tuned, switch it back to a compatible local workflow."""
        try:
            info = await self.workflows_info()
        except Exception:
            return ""
        cur = str(info.get("current") or "").strip()
        if not (not cur or cur == "moss.json" or cur.endswith("-云端.json")):
            return ""
        cloud_to_local = {
            "MOSS全家桶-云端.json": self.FLOWS["m1"],
            "MOSS-Image-文生图-12步-Turbo-云端.json": self.FLOWS["m2"],
            "moss.json": self.FLOWS["m1"],
        }
        desired = cloud_to_local.get(cur, self.FLOWS["m1"])
        local_names = {
            str(f.get("name") or "")
            for f in (info.get("files") or [])
            if not f.get("remote")
        }
        if desired not in local_names and self.FLOWS["m1"] in local_names:
            desired = self.FLOWS["m1"]
        if desired not in local_names and local_names:
            desired = sorted(local_names)[0]
        if desired and desired in local_names:
            await self.set_workflow(desired)
            return f"工作流已自动切回本机兼容版：{desired}"
        return ""

    async def _finalize_local_switch(self) -> str:
        """Point 5179 at local 8188, ensure local workflow compatibility, and auto-start 8188 if down."""
        target = "http://127.0.0.1:8188"
        notes: list[str] = []
        try:
            r = await self.api("POST", "/api/comfy-target", {"url": target}, timeout=10)
            self.comfy_url = str((r or {}).get("comfy") or target).rstrip("/")
            notes.append(f"已切回本机 ComfyUI 通道：{self.comfy_url}")
        except Exception as exc:
            raise BridgeError(f"切换本机通道失败：{exc}") from exc

        wf_note = await self._ensure_local_workflow_compatible()
        if wf_note:
            notes.append(wf_note)
        _, local_msg = await asyncio.to_thread(_ensure_local_comfy, 90)
        notes.append(local_msg)
        return "\n".join(notes)

    async def _switch_cloud_or_local(self, target_id: str) -> tuple[bool, str]:
        async with self._cloud_lock:
            return await self._switch_locked(target_id)

    async def _switch_locked(self,target_id):
        """Switch ComfyUI target between local 8188 and cloud 1/2/3/4 via 18188 proxy."""
        tid = str(target_id or "").strip().lower()
        if tid in ("local", "本机", "本地"):
            cid = _get_active_cloud_id()
            if cid == "4":
                cres = await asyncio.to_thread(_colab_call, "stop", 60)
                cs_msg = cres.get("msg", "已停止 Colab")
            else:
                cs_msg = await asyncio.to_thread(_cloudstudio_power, False, cid)
            local_summary = await self._finalize_local_switch()
            if (cid=='4' and not cres.get('ok')) or (cid!='4' and '已自动停止' not in cs_msg):
                return False, f'{local_summary}，未确认云端停止：{cs_msg}'
            return True, f"{local_summary}\n{cs_msg}"

        if tid not in (*CLOUDSTUDIO_PROFILES,'4'):
            return False,'云端编号无效'
        cid = tid
        previous = _get_active_cloud_id() if '18188' in self.comfy_url else None
        if cid == "4":
            cres = await asyncio.to_thread(_colab_call, "start", 540)
            if not cres.get("ok") or not cres.get("url"):
                return False, f"切到 云端4 (Colab L4) 失败：{cres.get('msg', '未知错误')}"
            await asyncio.to_thread(_ensure_cloud_proxy, cres["url"])
            target = "http://127.0.0.1:18188"
            r = await self.api("POST", "/api/comfy-target", {"url": target}, timeout=10)
            self.comfy_url = r.get("comfy", target)
            _set_active_cloud_id(cid)
            if previous and previous != cid:
                return True, f"已切到云端{cid}。云端{previous}仍可能计费，请确认是否停机。"
            return True, f"已切到 云端4 (Colab L4) ✅\n{cres.get('msg', '')}"

        prof = CLOUDSTUDIO_PROFILES[cid]
        cs_msg = await asyncio.to_thread(_cloudstudio_power, True, cid)
        if "已唤醒开机" not in cs_msg:
            return False, cs_msg
        await asyncio.to_thread(_ensure_cloud_proxy, prof["comfy_url"])
        target = "http://127.0.0.1:18188"
        r = await self.api("POST", "/api/comfy-target", {"url": target}, timeout=10)
        self.comfy_url = r.get("comfy", target)
        _set_active_cloud_id(cid)
        if previous and previous != cid:
            return True, f"已切到云端{cid}。云端{previous}仍可能计费，请确认是否停机。"

        return True, f"已切到 {prof['name']}"

    async def _handle_pc_cloud(self, method: str, target: str, raw_body: bytes | None) -> tuple[int, str, bytes]:
        """Handle St. Wing Studio UI cloud/local status query and switching."""
        def _json(data: Any, status: int = 200) -> tuple[int, str, bytes]:
            return status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode("utf-8")

        path = urllib.parse.urlsplit(target).path
        options = [
            {"id": "local", "name": "💻 本机 (127.0.0.1:8188)"},
            *[
                {"id": cid, "name": f"☁ {CLOUDSTUDIO_PROFILES[cid]['name']}"}
                for cid in sorted(CLOUDSTUDIO_PROFILES.keys())
            ],
            {"id": "4", "name": "🚀 云端4 (Colab L4)"},
        ]
        if method == "GET" and path == "/api/prompt-craft/cloud-status":
            async with self._cloud_lock:
                try:
                    r = await asyncio.to_thread(_http, "GET", f"{self.base}/api/comfy-target", None, 3)
                    cur_comfy = str(r.get("comfy") or "").rstrip("/")
                    if not cur_comfy:
                        raise ValueError("未返回目标")
                    self.comfy_url = cur_comfy
                except Exception:
                    return _json({"ok":False,"error":"无法确认当前算力目标"},502)
            low = cur_comfy.lower()
            is_cloud = ("18188" in low) or ("cloudstudio" in low) or ("colab" in low)
            active_id = _get_active_cloud_id()
            current = active_id if is_cloud else "local"
            current_name = _cloud_name(active_id) if is_cloud else "本机 (8188)"
            return _json({
                "ok": True,
                "current": current,
                "current_name": current_name,
                "comfy": cur_comfy,
                "is_cloud": is_cloud,
                "options": options,
            })

        if method == "POST" and path == "/api/prompt-craft/cloud-switch":
            try:
                b = json.loads((raw_body or b"{}").decode("utf-8", "replace"))
            except Exception:
                b = {}
            if not isinstance(b,dict):
                return _json({"ok":False,"error":"需要 JSON 对象"},400)
            tid = str((b or {}).get("target") or "").strip().lower()
            valid = {"local", "4", *CLOUDSTUDIO_PROFILES.keys()}
            if tid not in valid:
                return _json({"ok": False, "error": f"无效算力目标：{tid}"}, 400)
            if self._cloud_lock.locked():
                return _json({"ok":False,"error":"正在切换算力，请稍后再试"},409)
            async with self._cloud_lock:
                try:
                    r = await asyncio.to_thread(_http, "GET", f"{self.base}/api/comfy-target", None, 3)
                    cur = str(r.get("comfy") or "").rstrip("/")
                    if not cur:
                        raise ValueError("未返回目标")
                    self.comfy_url = cur
                    if tid == "local" and self.comfy_url in ("http://127.0.0.1:8188","http://localhost:8188"):
                        ok, msg = True, await self._finalize_local_switch()
                    else:
                        ok, msg = await self._switch_locked(tid)
                except Exception as exc:
                    return _json({"ok":False,"error":f"切换未确认：{exc}"},502)
                is_cloud = "18188" in self.comfy_url or "cloudstudio" in self.comfy_url or "colab" in self.comfy_url
                current = _get_active_cloud_id() if is_cloud else "local"
                current_name = _cloud_name(current) if is_cloud else "本机 (8188)"
            return _json({
                "ok": ok,
                "current": current,
                "current_name": current_name,
                "is_cloud": is_cloud,
                "comfy": self.comfy_url,
                "message": msg,
                "error": "" if ok else msg,
                "options": options,
            }, 200 if ok else 502)

        return _json({"ok": False, "error": f"未知云端接口：{method} {path}"}, 404)

    async def workflows_info(self) -> dict[str, Any]:
        """Fetch current active workflow and remote+local workflow list from 5179."""
        j = await self.api("GET", "/api/workflows", timeout=20)
        return dict(j or {})

    async def pick_workflow(self, query: str) -> dict[str, Any] | None:
        """Resolve a workflow entry by 1-based index, flow code (m1/m2/m4), step tag (24步), or fuzzy name."""
        q = (query or "").strip()
        if not q:
            return None
        info = await self.workflows_info()
        files = list(info.get("files") or [])
        if not files:
            return None
        ql = q.lower()
        if ql in self.FLOWS and not self.FLOWS[ql].startswith("__"):
            alias_name = self.FLOWS[ql]
            for f in files:
                if f.get("name") == alias_name:
                    return f
        if re.fullmatch(r"\d+", q):
            idx = int(q) - 1
            if 0 <= idx < len(files):
                return files[idx]
            return None
        best, score = None, 0.0
        for it in files:
            nm = str(it.get("name") or "")
            stem = nm[:-5] if nm.lower().endswith(".json") else nm
            s = max(_match_one(nm, q), _match_one(stem, q))
            st_num = int(it.get("steps") or 0)
            if st_num > 0:
                s = max(s, _match_one(f"{st_num}步", q) * 0.95)
            if s <= 0:
                continue
            if it.get("remote"):
                s += 0.05
            if s > score:
                best, score = it, s
        return best if score > 0 else None

    async def set_workflow(self, wf_name: str) -> dict[str, Any]:
        """Persist selected workflow (and matching UNET base when applicable) into 5179 forge.json."""
        params: dict[str, Any] = {"base":"","kind":"","workflow": wf_name}
        nl = wf_name.lower()
        if wf_name == self.FLOWS.get("m4"):
            params["base"] = self.FLOW_BASE["m4"]
            params["kind"] = "unet"
        elif "moss" in nl:
            params["base"] = self.FLOW_BASE["m2"]
            params["kind"] = "unet"
        j = await self.api("POST", "/api/gen/settings", {"params": params}, timeout=30)
        if not (j or {}).get("ok"):
            raise BridgeError(f"写工作流失败：{j}")
        await asyncio.to_thread(self._mark_flow, wf_name)
        return dict(j)

    def _current_channel_label(self, info: dict[str, Any] | None = None) -> str:
        comfy = str((info or {}).get("comfy") or self.comfy_url or "")
        if "18188" in comfy or ((info or {}).get("isRemote") is True):
            return _cloud_name(_get_active_cloud_id())
        return "本机 (127.0.0.1:8188)"

    def _format_workflows_reply(self, info: dict[str, Any], prefix: str = "") -> str:
        ch = self._current_channel_label(info)
        cur = str(info.get("current") or "（未设置）")
        files = list(info.get("files") or [])
        lines = []
        if prefix:
            lines.append(prefix)
        lines.append(f"当前通道：{ch}")
        lines.append(f"当前工作流：{cur}")
        if not files:
            lines.append("\n当前通道和本机目录都没有找到可用工作流。")
        else:
            lines.append("\n可选工作流：")
            for idx, it in enumerate(files, 1):
                nm = str(it.get("name") or "")
                src = "云端" if it.get("remote") else "本机"
                st_num = int(it.get("steps") or 0)
                st_txt = f" · {st_num}步" if st_num > 0 else ""
                cur_mark = "（当前）" if nm == cur else ""
                lines.append(f"{idx}. [{src}{st_txt}] {nm}{cur_mark}")
        lines.append("\n用法：")
        lines.append("· /y <序号或名字> — 切当前通道工作流（如 /y 3、/y 24步、/y 全家桶）")
        lines.append("· /y 云端1~4 [工作流] — 切到对应云端并可同步切工作流（如 /y 云端1 24步）")
        lines.append("· /y 本机 [工作流] — 切回本机 8188（并可同步切工作流）")
        return "\n".join(lines)

    @staticmethod
    def _parse_y_target(tokens: list[str]) -> tuple[str | None, list[str]]:
        """Extract optional cloud/local target selector from leading /y tokens."""
        if not tokens:
            return None, []
        first = tokens[0].strip().lower()
        rest = tokens[1:]
        m = re.fullmatch(r"(?:切)?云端([1-4])", first)
        if m:
            return m.group(1), rest
        if first in ("云端", "切云端") and rest and re.fullmatch(r"[1-4]", rest[0].strip()):
            return rest[0].strip(), rest[1:]
        if first in ("colab", "切colab"):
            return "4", rest
        if first in ("本机", "切本机", "local", "本地"):
            return "local", rest
        if first.startswith(('云端','切云端')):
            raise BridgeError('请指定云端 1 至 4')
        return None, tokens

    @filter.command("m1")
    async def cmd_m1(self, event: AstrMessageEvent):
        async for r in self._switch_flow(event, "m1"):
            yield r

    @filter.command("m2")
    async def cmd_m2(self, event: AstrMessageEvent):
        async for r in self._switch_flow(event, "m2"):
            yield r

    @filter.command("m3")
    async def cmd_m3(self, event: AstrMessageEvent):
        async for r in self._switch_flow(event, "m3"):
            yield r

    @filter.command("m4")
    async def cmd_m4(self, event: AstrMessageEvent):
        async for r in self._switch_flow(event, "m4"):
            yield r

    @filter.command("y")
    async def cmd_y(self, event: AstrMessageEvent):
        """万能工作流/云端切换指令：支持查看并按序号/名字/步数切当前云端或本机的工作流。"""
        if str(event.get_sender_id()) != OWNER_QQ and not event.is_admin():
            yield event.plain_result("仅主人/管理员可切换工作流。")
            return
        raw = (event.message_str or "").strip()
        parts = raw.split()
        if parts and parts[0].lstrip("/").lower() == "y":
            parts = parts[1:]
        try:
            if not parts or parts[0].lower() in ("list", "列表", "ls", "help", "帮助", "?"):
                info = await self.workflows_info()
                yield event.plain_result(self._format_workflows_reply(info))
                return

            cloud_target, wf_tokens = self._parse_y_target(parts)
            prefix_msg = ""
            if cloud_target:
                if not self._is_owner(event):
                    yield event.plain_result("仅主人可使用切换云端指令。")
                    return
                if cloud_target == "4":
                    yield event.plain_result("正在启动 云端4 (Colab L4) 并挂载 Drive 模型与 ComfyUI，首次启动约需 1～2 分钟，请稍候…")
                ok, c_msg = await self._switch_cloud_or_local(cloud_target)
                if not ok:
                    yield event.plain_result(c_msg)
                    return
                prefix_msg = c_msg
                if not wf_tokens:
                    info = await self.workflows_info()
                    yield event.plain_result(self._format_workflows_reply(info, prefix=prefix_msg))
                    return

            query = " ".join(wf_tokens).strip()
            picked = await self.pick_workflow(query)
            if not picked:
                info = await self.workflows_info()
                yield event.plain_result(
                    self._format_workflows_reply(info, prefix=(prefix_msg + "\n" if prefix_msg else "") + f"没找到匹配「{query}」的工作流。")
                )
                return

            wf_name = str(picked["name"])
            await self.set_workflow(wf_name)
            st_num = int(picked.get("steps") or 0)
            st_txt = f"（{st_num}步）" if st_num > 0 else ""
            src = "云端" if picked.get("remote") else "本机"
            ch = _cloud_name(_get_active_cloud_id()) if (picked.get("remote") or "18188" in self.comfy_url) else "本机"
            msg = f"已切到 [{ch}/{src}] {wf_name}{st_txt}"
            if prefix_msg:
                msg = f"{prefix_msg}\n{msg}"
            yield event.plain_result(msg)
        except Exception as e:
            logger.warning(f"[{PLUGIN_NAME}] /y 失败：{e}")
            yield event.plain_result(f"切换失败：{e}")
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

    @filter.llm_tool(name="lora_search")
    async def tool_search_loras(self, event: AstrMessageEvent, query: str = "", cat: str = ""):
        """搜索本机 lora 管理器里的全部 LoRA（含加速器），返回准确的 loader 路径、文件名、分类与说明。保存预设前不知道准确名字时先调这个。

        Args:
            query(string): 搜索关键词（文件名/英文片段/中文说明均可），留空列出全部分类统计
            cat(string): 可选，按分类过滤（如 风格·moss、加速器）
        """
        try:
            items = await self.all_items()
            q = (query or "").strip().lower()
            c_filter = (cat or "").strip().lower()
            if not q and not c_filter:
                cats: dict[str, int] = {}
                for it in items:
                    c = str(it.get("cat") or "未分类")
                    cats[c] = cats.get(c, 0) + 1
                return json.dumps({"total": len(items), "categories": cats}, ensure_ascii=False)
            hits = []
            for it in items:
                c_val = str(it.get("cat") or "")
                if c_filter and c_filter not in c_val.lower():
                    continue
                hay = " ".join(
                    str(it.get(k) or "") for k in ("stem", "file", "loader", "cat", "desc")
                ).lower()
                if q and q not in hay:
                    continue
                hits.append({
                    "stem": it.get("stem") or it.get("name") or "",
                    "loader": it.get("loader") or "",
                    "cat": c_val,
                    "desc": str(it.get("desc") or "")[:80],
                })
                if len(hits) >= 25:
                    break
            return json.dumps(hits, ensure_ascii=False)
        except Exception as e:
            return f"搜索 LoRA 失败：{e}"

    @filter.llm_tool(name="lora_save_preset")
    async def tool_save_preset(
        self,
        event: AstrMessageEvent,
        name: str,
        loras: str = "",
        desc: str = "",
    ):
        """把一组 LoRA 和权重保存（或更新）为本机 lora 管理器的画风预设（如"画风12"）。仅主人/管理员可用。

        Args:
            name(string): 要保存的预设名，比如"画风12"
            loras(string): 可选，LoRA 列表。支持 JSON 数组（如 [{"name":"nai5其一","weight":0.8}]）或逗号分隔串（如 "nai5其一 0.8, 鬼针草 0.6"）；留空则直接把当前管理器已勾选的 LoRA 存成该预设
            desc(string): 可选，预设说明
        """
        if str(event.get_sender_id()) != OWNER_QQ and not event.is_admin():
            return "仅主人/管理员可保存画风预设。"
        preset_name = (name or "").strip()
        if not preset_name:
            return "预设名不能为空。"
        try:
            if (loras or "").strip():
                known = {str(it.get(k) or '').casefold() for it in await self.all_items() for k in ('name','stem','file','loader','display')}
                specs = self._parse_loras_spec(loras, known)
                if not specs:
                    return "没解析出任何 LoRA 条目。"
                chain = []
                missing = []
                for raw_name, w in specs:
                    it = await self.find_lora(raw_name)
                    loader = (it or {}).get("loader") or ""
                    if not loader:
                        missing.append(raw_name)
                    else:
                        chain.append({"loader": loader, "weight": round(w, 3)})
                if missing:
                    return (
                        "以下 LoRA 没匹配到，请先调用 lora_search 查准文件名或 loader 后再保存："
                        + ", ".join(missing)
                    )
            else:
                chain = await self.selected()
                if not chain:
                    return "当前管理器一条 LoRA 都没勾选，也没传 loras 参数，无法保存空预设。"

            payload: dict[str, Any] = {"op": "save", "name": preset_name, "chain": chain}
            if (desc or "").strip():
                payload["desc"] = desc.strip()
            res = await self.api("POST", "/api/presets", payload, timeout=20)
            if not (res or {}).get("ok"):
                return f"保存失败：{res}"
            action = "已更新" if res.get("replaced") else "已新建"
            detail = ", ".join(f"{Path(c.get('loader') or c.get('name') or '').name}({_weight(c.get('weight'))})" for c in chain)
            return f"{action}预设「{res.get('name', preset_name)}」（共 {len(chain)} 条）：{detail}"
        except Exception as e:
            return f"保存预设失败：{e}"

    @filter.llm_tool(name="lora_workflows")
    async def tool_workflows(self, event: AstrMessageEvent):
        """查看当前通道（本机或云端1~4）正在使用的工作流，以及所有可选工作流列表（含步数与来源）。

        Args:
        """
        try:
            info = await self.workflows_info()
            return json.dumps({
                "channel": self._current_channel_label(info),
                "current": info.get("current") or "",
                "files": info.get("files") or [],
            }, ensure_ascii=False)
        except Exception as e:
            return f"读不到工作流列表：{e}"

    @filter.llm_tool(name="lora_switch_workflow")
    async def tool_switch_workflow(self, event: AstrMessageEvent, workflow: str = "", cloud: str = ""):
        """切换当前通道或默认出图工作流（也可在聊天里用 /y 指令）。仅主人/管理员可用。

        Args:
            workflow(string): 工作流文件名、序号或关键词（如 "MOSS-Image-文生图-12步-Turbo-云端.json"、"24步"、"全家桶"），留空则仅切换云端并列出可用工作流
            cloud(string): 可选，先切换目标实例（"1"/"2"/"3"/"4" 或 "云端1"~"云端4" 或 "本机"）
        """
        if str(event.get_sender_id()) != OWNER_QQ and not event.is_admin():
            return "仅主人/管理员可切换工作流。"
        try:
            msgs: list[str] = []
            c_arg = (cloud or "").strip()
            if c_arg:
                if not self._is_owner(event):
                    return "仅主人可切换云端。"
                c_target, trailing = self._parse_y_target((c_arg if not c_arg.isdigit() else f"云端{c_arg}").split())
                if not c_target or trailing:
                    return f"不认识的云端目标：{c_arg}"
                ok, c_msg = await self._switch_cloud_or_local(c_target)
                if not ok:
                    return c_msg
                msgs.append(c_msg)
            w_arg = (workflow or "").strip()
            if w_arg:
                picked = await self.pick_workflow(w_arg)
                if not picked:
                    info = await self.workflows_info()
                    names = [f.get("name") for f in (info.get("files") or [])]
                    return f"没找到匹配「{w_arg}」的工作流，当前可选：{', '.join(map(str, names))}"
                wf_name = str(picked["name"])
                await self.set_workflow(wf_name)
                st_num = int(picked.get("steps") or 0)
                st_txt = f"（{st_num}步）" if st_num > 0 else ""
                msgs.append(f"已切到工作流：{wf_name}{st_txt}")
            elif msgs:
                info = await self.workflows_info()
                msgs.append(self._format_workflows_reply(info))
            else:
                return "请至少指定 workflow 或 cloud。"
            return "\n".join(msgs)
        except Exception as e:
            return f"切换工作流失败：{e}"

    @filter.llm_tool(name="lora_draw")
    async def tool_draw(
        self,
        event: AstrMessageEvent,
        prompt: str,
        preset: str = "",
        steps: int = 0,
        workflow: str = "",
    ):
        """按本机 lora 管理器出图，图会稍后直接发到聊天里（要两三分钟）。用户说画一张/出图/生成图片时用。

        Args:
            prompt(string): 画面描述
            preset(string): 画风预设名，比如"画风4"；留空用当前挂着的 lora
            steps(int): 强制步数，0 = 用工作流自带
            workflow(string): 可选，指定本次出图使用的工作流（文件名/关键词如 "24步"、"MOSS全家桶-云端"）；留空用当前默认工作流
        """
        try:
            chain = None
            tag = "当前 lora"
            if preset:
                p = await self.pick_preset(preset)
                if p:
                    chain = await asyncio.to_thread(self.chain_for, p)
                    if not chain:
                        return f"画风「{p.get('name')}」读不出链子，presets.json 里没这条。"
                    tag = f"画风「{p.get('name')}」"
                else:
                    return f"没有叫「{preset}」的画风，先调 lora_presets 看有哪些。"
            wf_exact = ""
            if (workflow or "").strip():
                picked = await self.pick_workflow(workflow.strip())
                if not picked:
                    info = await self.workflows_info()
                    names = [str(f.get("name") or "") for f in (info.get("files") or [])]
                    return f"没有叫「{workflow}」的工作流，可用：{', '.join(names)}"
                wf_exact = str(picked["name"])
                tag += f" · 工作流「{wf_exact}」"
            pid = await self.submit_gen(prompt, chain, steps=steps, workflow=wf_exact)
            self.watch(pid, event.unified_msg_origin, prompt[:30])
            return f"提交了（{tag}），出完图直接发到聊天里。"
        except Exception as e:
            return f"出图失败：{e}"

    @filter.llm_tool(name="genre_list")
    async def tool_genre_list(self, event: AstrMessageEvent, card_id: str = ""):
        """查看「构图工坊 -> 测图 & 题材沉淀」里已保存的个人题材卡（genres.md，如 G-01、G-02…）。

        Args:
            card_id(string): 可选，指定题材卡编号或标题关键词（如 "G-02"），留空列出全部题材卡摘要
        """
        try:
            hub = await asyncio.to_thread(_get_pc_hub)
            return await _genre_tools.run_genre_list(hub, card_id=card_id, event=event)
        except Exception as e:
            return f"读取题材卡失败：{e}"

    @filter.llm_tool(name="genre_probe_and_save")
    async def tool_genre_probe_and_save(
        self,
        event: AstrMessageEvent,
        save: bool = True,
        target_id: str = "",
        title: str = "",
        allow_duplicate: bool = False,
        image_ref: str = "",
    ):
        """对当前消息/引用中的图片运行网页端同款「probe.py 数值体检 + AI 深度视觉拆解」，并按需存为个人题材卡写入 genres.md（G-02、G-03…）。仅主人/管理员可写入或覆盖；普通群员可传 save=false 做只读测图。

        Args:
            save(bool): 是否把完整解析结果保存写入 genres.md（默认 true）
            target_id(string): 可选，覆盖更新指定自建卡编号（如 "G-02"）；留空自动新建 G-XX
            title(string): 可选，自定义题材名称；留空使用 AI 拆解出的标题
            allow_duplicate(bool): 若与现有题材卡高度相似，是否仍强制另存新卡（默认 false，先提示重复由用户决定）
            image_ref(string): 可选，指定图片路径或链接；留空自动读取本轮或引用消息里的图片
        """
        try:
            can_write = str(event.get_sender_id()) == OWNER_QQ or bool(event.is_admin())
            hub = await asyncio.to_thread(_get_pc_hub)
            return await _genre_tools.run_genre_probe_and_save(
                hub,
                self.context,
                event,
                save=bool(save),
                target_id=target_id,
                title=title,
                allow_duplicate=bool(allow_duplicate),
                image_ref=image_ref,
                can_write=can_write,
            )
        except Exception as e:
            return f"测图/题材解析失败：{e}"

    @filter.llm_tool(name="genre_diff_fix")
    async def tool_genre_diff_fix(
        self,
        event: AstrMessageEvent,
        target_id: str = "",
        user_hint: str = "",
        save: bool = True,
        orig_ref: str = "",
        gen_ref: str = "",
    ):
        """对应「原图 vs 生成图 · 自动修正骨架」：对比两张图（图1=原图，图2=生成图，支持引用原图再发生成图），诊断差距并修正题材卡骨架，指定 target_id 且 save=true 时直接写回 genres.md。

        Args:
            target_id(string): 可选，要修正的目标题材卡编号或关键词（如 "G-02"）；留空仅输出对比诊断与修正后英文骨架
            user_hint(string): 可选，补充吐槽（如 "光影太柔 / 构图拉远 / 眼神没看花 / 多出路人"）
            save(bool): 对比修正后若指定了 target_id，是否直接覆盖写入 genres.md（默认 true，仅主人/管理员可写入）
            orig_ref(string): 可选，原图路径或链接；留空自动取第一张图（若消息有引用图则优先取引用图作原图）
            gen_ref(string): 可选，生成图路径或链接；留空自动取第二张图
        """
        try:
            can_write = str(event.get_sender_id()) == OWNER_QQ or bool(event.is_admin())
            hub = await asyncio.to_thread(_get_pc_hub)
            return await _genre_tools.run_genre_diff_fix(
                hub,
                self.context,
                event,
                target_id=target_id,
                user_hint=user_hint,
                save=bool(save),
                orig_ref=orig_ref,
                gen_ref=gen_ref,
                can_write=can_write,
            )
        except Exception as e:
            return f"双图对比修卡失败：{e}"

    @filter.llm_tool(name="genre_delete")
    async def tool_genre_delete(self, event: AstrMessageEvent, card_id: str):
        """删除自建个人题材卡（G-02 及以后，G-01 不可删），同步更新 genres.md。仅主人/管理员可用。

        Args:
            card_id(string): 要删除的题材卡编号（如 "G-03"）
        """
        try:
            can_write = str(event.get_sender_id()) == OWNER_QQ or bool(event.is_admin())
            hub = await asyncio.to_thread(_get_pc_hub)
            return await _genre_tools.run_genre_delete(hub, card_id=card_id, can_write=can_write)
        except Exception as e:
            return f"删除题材卡失败：{e}"

    # ---------- 提示注入 ----------

    @filter.on_llm_request(priority=90)
    async def inject_guide(self, event: AstrMessageEvent, req: ProviderRequest):
        if not self.cfg.get("guide_in_system_prompt", True):
            return
        guide = (
            "\n\n【出图】本机接着一个 lora 管理器，用户要画图时直接调 lora_draw(prompt, preset, steps, workflow) 工具，插件会自动盯进度并把图发到聊天里；"
            "不要自己写 python 脚本去提交或轮询。如用代码查进度，必须请求 GET http://127.0.0.1:5179/api/gen?pid=<pid>，"
            "严禁直接访问 127.0.0.1:8188/history 或 8188/queue（云端模式下任务在 18188 云端代理，本机 8188 上没有记录）。"
            "不知道有哪些画风就先调 lora_presets；不知道有哪些工作流/云端用哪个工作流就先调 lora_workflows，需要切换默认工作流调 lora_switch_workflow(workflow, cloud)（用户也可发 /y 指令切换）；"
            "主人要查库里的 LoRA 调 lora_search，要把一组 LoRA 存成/更新为预设（如画风12）调 lora_save_preset(name, loras, desc)。"
            "出图要两三分钟，别承诺秒回。\n"
            "【测图与题材沉淀】只要用户发图或引用图说「测图/测一下/数值体检/AI深度解析/存成题材卡/沉淀成题材卡/写入 genres.md」，必须直接调用 genre_probe_and_save(save, target_id, title)，不要只口头概括；"
            "只要用户发来两张图（或引用图+发图）并说「对比/对比下两张图/对比这两张图/对比修卡/看看哪里画偏/修一下某题材卡（如 G-02）」，无论是否指定题材卡编号，都必须直接调用 genre_diff_fix(target_id, user_hint, save) 发出完整对比诊断与修正英文骨架聊天记录，禁止只口头对比而不调工具（不传 orig_ref/gen_ref 时工具会自动按 [引用图/图1=原图, 图2=生成图] 抓取）；"
            "查看已有题材卡调 genre_list(card_id)；删除自建题材卡调 genre_delete(card_id)。"
            "若工具返回 forward_sent=true，说明完整数值/骨架表/英文出图骨架已作为 QQ 聊天记录直接发出，你只需简短确认结果或提示重复卡决定即可，不要在聊天里重复大段内容。写入/修改/删除 genres.md 仅主人或管理员可用。"
        )
        req.system_prompt = (req.system_prompt or "") + guide
