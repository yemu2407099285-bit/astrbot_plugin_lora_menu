"""Run with the AstrBot interpreter. Uses temporary data, loopback ports and no GPU."""
import asyncio
import importlib
import io
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import urllib.request
from unittest.mock import patch

from PIL import Image

PLUGIN = Path(__file__).resolve().parents[2]


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


def http(url, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.load(response)


async def check(root, node):
    sys.path.insert(0, str(PLUGIN.parent))
    main = importlib.import_module(PLUGIN.name + ".main")
    hub = main._pc_hub
    hub.BOT_SKILL_DIR = root / "missing"
    hub.MIRROR_SKILL_DIR = root / "also-missing"
    comfy = root / "test comfy"
    models = comfy / "models" / "loras"
    models.mkdir(parents=True)
    (models / "moss-test.safetensors").write_bytes(b"test")
    (models / "other.safetensors").write_bytes(b"other model")
    gallery = comfy / "output"
    gallery.mkdir()
    Image.new("RGB", (640, 480)).save(gallery / "test.png")
    base = "http://127.0.0.1:" + port()
    target = "http://127.0.0.1:" + port()
    plugin = main.LoraMenuPlugin(None, {"base_url": base, "node_path": node,
        "comfy_root": str(comfy), "comfy_url": target})
    assert plugin.data_dir == hub._PLUGIN_DATA_DIR and plugin.data_dir.is_relative_to(root)
    try:
        await plugin.ensure_server()
        assert plugin._owned
        from types import SimpleNamespace
        admin = SimpleNamespace(is_admin=lambda: True, get_sender_id=lambda: "admin")
        other = SimpleNamespace(is_admin=lambda: False, get_sender_id=lambda: "other")
        assert plugin._is_owner(admin) and not plugin._is_owner(other)
        plugin.owner_id = "other"
        assert not plugin._is_owner(admin) and plugin._is_owner(other)
        assert http(base + "/api/items")["lorasDir"] == str(models)
        assert http(base + "/api/scan", {"dir": ""})["added"] == 2
        assert http(base + "/api/models/manage", {"op": "list"})["ok"]
        assert http(base + "/api/skill?dir=anima")["ok"]
        assert http(base + "/api/tags/danbooru-rand-char?count=1")["ok"]
        print("PASS scan, models, skills, SQLite")
        assert "test.png" in str(http(base + "/api/gallery/list"))
        with urllib.request.urlopen(base + "/api/gallery/thumb/test.png/160", timeout=12) as response:
            assert Image.open(io.BytesIO(response.read())).width == 160
        print("PASS gallery thumbnail")
        await plugin._ensure_roulette_server()
        assert plugin._roul_owned
        assert http(plugin._roul_base + "/api/instances/edit")["instances"][0]["url"] == target
        assert len(http(plugin._roul_base + "/api/loras/sync", {})["loras"]) == 1
        http(plugin._roul_base + "/api/settings", {"loraPrefix": ""})
        assert len(http(plugin._roul_base + "/api/loras/sync", {})["loras"]) == 2
        print("PASS roulette")
        from quart import Quart
        web = Quart(__name__)
        for path in ("items", "roulette/html", "prompt-craft/html", "prompt-craft/state"):
            async with web.test_request_context("/proxy?p=/api/" + path):
                response = await plugin._proxy()
                result = await response.get_json()
                assert response.status_code == 200 and (result.get("ok") or result.get("items")), path
        # Check an accelerator that the regular list alone need not expose.
        (models / "moss-8step.safetensors").write_bytes(b"accelerator sample")
        http(base + "/api/scan", {"dir": ""})
        async with web.test_request_context("/proxy?p=/api/accel-loras"):
            response = await plugin._proxy()
            result = await response.get_json()
            assert response.status_code == 200 and result["ok"], result
            assert any(x["file"] == "moss-8step.safetensors" for x in result["items"]), result
        assert not main._allowed_target("/api/accel-loras", media=True)
        assert not main._allowed_target("/api/accel-loras/other")
        async with web.test_request_context("/proxy", method="POST", json={
            "__target": "/api/gen/workspace", "__payload": {"op": "list"},
        }):
            response = await plugin._proxy()
            result = await response.get_json()
            assert response.status_code == 200 and result["rev"] and result["tasks"] == [], result
        print("PASS AstrBot proxy, accelerator list and empty workspace queue")
        hub.configure_runtime(base, str(comfy))

        def craft(action, payload=None):
            code, _, raw = hub._handle_sync("GET" if payload is None else "POST",
                "/api/prompt-craft/" + action, json.dumps(payload).encode() if payload else None)
            result = json.loads(raw)
            assert code == 200 and result["ok"], (action, result.get("error"))
            return result

        state = craft("state")
        stats = state["local_stats"]
        layouts = state["cover_layouts"]
        print("Craft:", len(layouts), "layouts,", len(state["genres"]), "genres,", stats)
        assert layouts and state["genres"] and all(stats[k] for k in
            ("danbooru_chars", "costumes", "poses", "prompts", "mp_compositions"))
        draft = craft("cover-layout?id=" + layouts[0]["id"])["draft"]
        assert craft("cover-compile", {"draft": draft})["compiled"]
        assert craft("cover-preview", {"draft": draft})
        # Exercise the dashboard GET and POST bridge with a tiny offline release.
        from qtc_install import demo_release
        manager = hub._qtc_sync()
        sync = sys.modules[type(manager).__module__]
        files = demo_release(sync)

        async def qtc(action=None, token=None):
            path = "/api/prompt-craft/qtc-sync"
            args = {"method": "POST", "json": {"__target": path,
                    "__payload": {"action": action, "token": token}}} if action else {"query_string": {"p": path}}
            async with web.test_request_context("/proxy", **args):
                response = await plugin._proxy()
                result = await response.get_json()
                assert response.status_code == 200 and result["ok"], result
                return result

        with patch.object(plugin, "context", object()), patch.object(sync, "get",
                lambda path, *args: files[path.split("/")[-1]]):
            status = await qtc()
            assert not status["hasBooks"]
            for action in ("check", "preview", "apply"):
                await qtc(action, (status.get("plan") or {}).get("token"))
                await asyncio.to_thread(manager.worker.join, 10)
                status = await qtc()
                assert not status["busy"] and not status.get("error"), status
            assert status["hasBooks"] and status["pending"] == 1
            assert craft("qtc-list?view=topics&q=blue")["total"] == 1
        with patch.object(hub, "_qtc_anima_bridge", return_value=None):
            for source in ("anima_stable", "anima_hybrid"):
                payload = dict(poolMode=source, plus={}, rating="safe", keys=["scene"])
                status, _, body = await hub.handle_proxy_request(
                    "POST", "/api/prompt-craft/local-draw", json.dumps(payload).encode(), context=object())
                assert status == 400 and "comfy_root" in json.loads(body)["error"]
        print("PASS QTC dashboard install, search and optional Anima dependency hints")
        marker = hub._skill_dir() / "references" / "user.txt"
        marker.write_text("custom", encoding="utf8")
        assert (hub._skill_dir() / "references" / marker.name).read_text() == "custom"
        print("PASS compile, preview, QTC initialization, persistence")
        http(base + "/api/auto-zh", {"limit": 20})
        for _ in range(100):
            status = http(base + "/api/auto-zh")
            if not status["running"]:
                break
            await asyncio.sleep(.1)
        assert status["code"] == 0 and status["done"] > status["failed"], status
        print("PASS offline translation", status["done"] - status["failed"])
        manga = http(base + "/api/manga/url")
        assert manga["ok"], manga
        config = http(manga["url"] + "api/config")
        assert config["comfy"]["url"] == target
        workflows = http(manga["url"] + "api/workflows")["workflows"]
        assert len(workflows) == 3 and all(w["ok"] for w in workflows)
        assert {config[k]["name"] for k in ("workflow", "edit", "snapref")} == {w["name"] for w in workflows}
        print("PASS manga workflows")
    finally:
        await plugin.terminate()


if __name__ == "__main__":
    node = os.getenv("LORA_MENU_NODE") or shutil.which("node")
    assert node, "Set LORA_MENU_NODE to the Node executable"
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("LORA_", "ROULETTE_", "MOSS_"))}
        env.update(ASTRBOT_ROOT=temp, LORA_MENU_DATA=str(root / "data/plugin_data/astrbot_plugin_lora_menu"),
                   LORA_MENU_MANGA_PORT=port(), LORA_ROULETTE_PORT=port())
        with patch.dict(os.environ, env, clear=True):
            asyncio.run(check(root, node))
