# -*- coding: utf-8 -*-
"""Anima Wardrobe V6 独立桥接模块（零 ComfyUI 运行时依赖）。

将 ComfyUI 自定义节点 `Comfyui-Anima-Wardrobe-V6` 的纯 Python 引擎、词库、
角色/服装/场景库与原生前端面板 `anima_wardrobe_v4_studio.js` 直接桥接到
AstrBot「绘图终端」插件页面中，支持离线抽词、数据同源共享、沙箱缩略图代理
以及与「本页出图」「LoRA 轮盘」的联动。
"""
from __future__ import annotations

import base64
import importlib.util
import json
import os
import re
import sys
import threading
import traceback
import types
import urllib.parse
from pathlib import Path
from typing import Any

_PKG_NAME = "_anima_wardrobe_v6_ext"
_LOCK = threading.RLock()
_BRIDGE_SINGLETON: "AnimaWardrobeBridge | None" = None

_DEFAULT_COMFY_ROOTS = (
    r"D:\ComfyUI\ComfyUI",
    r"C:\ComfyUI\ComfyUI",
)

_FRAME_DEFAULTS = {
    "aspect_ratio": "9:16 (Portrait Widescreen)",
    "width": 720,
    "height": 1280,
}

_WIDGET_DEFAULTS: dict[str, Any] = {
    "nsfw_level": "sfw",
    "seed": -1,
    "tag_cap": "自动",
    "base_prob": 0.8,
    "disabled_sections": "",
    "lock_fields": "",
    "force_role": "",
    "weights_json": "",
    "extra_body": "",
    "appearance_follow": True,
    "selected_roles": "",
    "big_breasts": False,
    "role_works": "",
    "breast_size": "不指定",
    "outfit_style": "随机",
    "role_fav_only": False,
    "hair_follow": True,
    "hair_len_pick": "角色标签发型",
    "hair_tie_pick": "角色标签发型",
    "hair_curl_pick": "角色标签发型",
    "hair_acc_pick": "角色标签发型",
    "role_pick": True,
    "scene_pick": False,
    "dry_skin_filter": False,
    "dry_skin_groups": "",
    "dry_skin_tags": "",
    "duo_role_fill": True,
    "pick_pool_mode": "",
    "pick_pool_ids": "",
    "age_look": "不指定",
    "force_white_bg": False,
    "lora_outfit_mode": False,
}


def _jsonable(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (set, frozenset)):
        return sorted(obj, key=str)
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    return obj


def _json_resp(data: Any, status: int = 200) -> tuple[int, str, bytes]:
    payload = data
    if isinstance(data, dict) and status >= 400:
        payload = dict(data)
        payload.setdefault("ok", False)
        payload.setdefault("status", status)
    raw = json.dumps(_jsonable(payload), ensure_ascii=False).encode("utf-8")
    return status, "application/json; charset=utf-8", raw


def _decode_data_url(s: Any) -> bytes:
    txt = str(s or "").strip()
    m = re.match(r"^data:image/[a-zA-Z0-9.+-]+;base64,(.+)$", txt, re.S)
    if not m:
        raise ValueError("图片数据格式不正确（应为 base64 data URL）")
    try:
        return base64.b64decode(m.group(1), validate=False)
    except Exception as exc:
        raise ValueError("图片 base64 解码失败") from exc


def _resolve_comfy_root(comfy_root: str = "") -> Path:
    candidates: list[str] = []
    if comfy_root and str(comfy_root).strip():
        candidates.append(str(comfy_root).strip())
    env_root = os.environ.get("LORA_MENU_COMFY_ROOT", "").strip()
    if env_root:
        candidates.append(env_root)
    candidates.extend(_DEFAULT_COMFY_ROOTS)
    for c in candidates:
        p = Path(c)
        if (p / "custom_nodes" / "Comfyui-Anima-Wardrobe-V6" / "nodes.py").is_file():
            return p
        if (p / "ComfyUI" / "custom_nodes" / "Comfyui-Anima-Wardrobe-V6" / "nodes.py").is_file():
            return p / "ComfyUI"
    return Path(candidates[0]) if candidates else Path(_DEFAULT_COMFY_ROOTS[0])


class AnimaWardrobeBridge:
    def __init__(self, comfy_root: str = "", data_dir: Path | str | None = None):
        self._comfy_root_cfg = str(comfy_root or "").strip()
        self._data_dir = Path(data_dir) if data_dir else (Path(__file__).resolve().parent / "_core" / "data")
        self._comfy_root = _resolve_comfy_root(self._comfy_root_cfg)
        self._ext_dir = self._comfy_root / "custom_nodes" / "Comfyui-Anima-Wardrobe-V6"
        self._loaded_dir: Path | None = None
        self._nodes = None
        self._rules = None
        self._store = None
        self._version = "6.0.0"

    def configure(self, comfy_root: str = "", data_dir: Path | str | None = None) -> None:
        with _LOCK:
            new_cfg = str(comfy_root or "").strip()
            if data_dir:
                self._data_dir = Path(data_dir)
            if new_cfg != self._comfy_root_cfg:
                self._comfy_root_cfg = new_cfg
                self._comfy_root = _resolve_comfy_root(new_cfg)
                self._ext_dir = self._comfy_root / "custom_nodes" / "Comfyui-Anima-Wardrobe-V6"

    @property
    def state_file(self) -> Path:
        return self._data_dir / "anima_wardrobe_state.json"

    def _ensure_loaded(self) -> None:
        with _LOCK:
            if self._nodes is not None and self._loaded_dir == self._ext_dir:
                return
            if not (self._ext_dir / "nodes.py").is_file():
                raise FileNotFoundError(
                    f"未找到 Comfyui-Anima-Wardrobe-V6 插件目录：{self._ext_dir}"
                )
            # 清理旧合成包，确保重配路径后能正确重载
            for k in list(sys.modules.keys()):
                if k == _PKG_NAME or k.startswith(_PKG_NAME + "."):
                    sys.modules.pop(k, None)

            pkg = types.ModuleType(_PKG_NAME)
            pkg.__path__ = [str(self._ext_dir)]  # type: ignore[attr-defined]
            pkg.__file__ = str(self._ext_dir / "__init__.py")
            pkg.__package__ = _PKG_NAME
            sys.modules[_PKG_NAME] = pkg

            def _load_sub(sub: str):
                mod_name = f"{_PKG_NAME}.{sub}"
                file_path = self._ext_dir / f"{sub}.py"
                spec = importlib.util.spec_from_file_location(mod_name, str(file_path))
                if spec is None or spec.loader is None:
                    raise ImportError(f"无法加载模块：{file_path}")
                mod = importlib.util.module_from_spec(spec)
                mod.__package__ = _PKG_NAME
                sys.modules[mod_name] = mod
                spec.loader.exec_module(mod)
                setattr(pkg, sub, mod)
                return mod

            # 按依赖顺序加载核心纯 Python 模块（绕开 __init__.py 对 ComfyUI PromptServer 的注册）
            for sub in (
                "anima_v4_store",
                "anima_v4_overrides",
                "anima_v4_nsfw",
                "anima_v4_outfit_style",
                "anima_v4_pngmeta",
                "anima_v4_link",
                "anima_v4_rules",
                "nodes",
            ):
                if (self._ext_dir / f"{sub}.py").is_file():
                    _load_sub(sub)

            self._store = sys.modules[f"{_PKG_NAME}.anima_v4_store"]
            self._rules = sys.modules[f"{_PKG_NAME}.anima_v4_rules"]
            self._nodes = sys.modules[f"{_PKG_NAME}.nodes"]
            self._loaded_dir = self._ext_dir
            self._version = self._read_version()

    def _read_version(self) -> str:
        init_py = self._ext_dir / "__init__.py"
        try:
            for line in init_py.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("__version__"):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
        except Exception:
            pass
        return "6.42.0"

    def _seed_state_from_workflow(self) -> dict[str, Any]:
        widgets = dict(_WIDGET_DEFAULTS)
        frame = dict(_FRAME_DEFAULTS)
        wf_path = self._comfy_root / "user" / "default" / "workflows" / "Anima 本地随机词条文本生图.json"
        if wf_path.is_file():
            try:
                doc = json.loads(wf_path.read_text(encoding="utf-8"))
                for nd in doc.get("nodes") or []:
                    if not isinstance(nd, dict):
                        continue
                    ntype = str(nd.get("type") or "")
                    named = nd.get("widgets_values_named")
                    if not isinstance(named, dict):
                        continue
                    if ntype in ("AnimaV6RandomPrompt", "AnimaV5RandomPrompt", "AnimaV4RandomPrompt", "AnimaV3RandomPrompt"):
                        for k in list(widgets.keys()):
                            if k in named and named[k] is not None:
                                if k == "dry_skin_groups" and isinstance(named[k], bool):
                                    widgets[k] = ""
                                else:
                                    widgets[k] = named[k]
                    elif re.search(r"ImageParamsMaster(Mini)?$", ntype, re.I):
                        if named.get("aspect_ratio"):
                            frame["aspect_ratio"] = str(named["aspect_ratio"])
                        if isinstance(named.get("width"), (int, float)) and named["width"] >= 256:
                            frame["width"] = int(named["width"])
                        if isinstance(named.get("height"), (int, float)) and named["height"] >= 256:
                            frame["height"] = int(named["height"])
            except Exception:
                pass
        return {"widgets": widgets, "frame": frame}

    def load_widget_state(self) -> dict[str, Any]:
        with _LOCK:
            if self.state_file.is_file():
                try:
                    raw = json.loads(self.state_file.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        w = dict(_WIDGET_DEFAULTS)
                        if isinstance(raw.get("widgets"), dict):
                            for k, v in raw["widgets"].items():
                                if k in w:
                                    w[k] = v
                        f = dict(_FRAME_DEFAULTS)
                        if isinstance(raw.get("frame"), dict):
                            for k in ("aspect_ratio", "width", "height"):
                                if raw["frame"].get(k) is not None:
                                    f[k] = raw["frame"][k]
                        return {"widgets": w, "frame": f}
                except (OSError, ValueError) as exc:
                    raise ValueError("衣装设置读取失败，已保留原文件") from exc
                raise ValueError("衣装设置格式错误，已保留原文件")
            seeded = self._seed_state_from_workflow()
            self.save_widget_state(seeded)
            return seeded

    def save_widget_state(self, state: dict[str, Any]) -> dict[str, Any]:
        with _LOCK:
            w = dict(_WIDGET_DEFAULTS)
            if isinstance(state.get("widgets"), dict):
                for k, v in state["widgets"].items():
                    if k in w:
                        w[k] = v
            f = dict(_FRAME_DEFAULTS)
            if isinstance(state.get("frame"), dict):
                if state["frame"].get("aspect_ratio"):
                    f["aspect_ratio"] = str(state["frame"]["aspect_ratio"])
                for dim in ("width", "height"):
                    val = state["frame"].get(dim)
                    try:
                        iv = int(val)
                        if 256 <= iv <= 4096:
                            f[dim] = iv
                    except Exception:
                        pass
            out = {"widgets": w, "frame": f}
            self._data_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_suffix(".json.tmp")
            try:
                tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(str(tmp), str(self.state_file))
            finally:
                tmp.unlink(missing_ok=True)
            return out

    def _scene_fixed_of(self, weights_json: Any) -> bool:
        try:
            raw = json.loads(str(weights_json or "")) if not isinstance(weights_json, dict) else weights_json
            return bool(raw.get("_sceneFixed")) if isinstance(raw, dict) else False
        except Exception:
            return False

    def _forced_of(self, weights_json: Any) -> dict[str, str]:
        try:
            raw = json.loads(str(weights_json or "")) if not isinstance(weights_json, dict) else weights_json
            f = raw.get("forced") if isinstance(raw, dict) else None
            if isinstance(f, dict):
                return {str(k): str(v) for k, v in f.items() if v is not None and str(v).strip() != ""}
        except Exception:
            pass
        return {}

    def _chars_resp(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        self._rules.clear_cache()
        out: dict[str, Any] = {"ok": True, "data": self._nodes.characters_payload()}
        if extra:
            out.update(extra)
        return out

    def _scene_tag_errors(self, tags: Any) -> list[str]:
        errs: list[str] = []
        for k, v in (tags or {}).items():
            _sec, fld = self._rules.field_by_key(k)
            if not fld:
                errs.append(f"未知字段 {k}")
                continue
            opts = [str(p[1]) for p in (fld.get("opts") or [])]
            if v not in opts:
                errs.append(f"「{fld.get('lab', k)}」没有选项 {v}")
        return errs

    def serve_image(self, kind: str, name: str) -> tuple[int, str, bytes]:
        self._ensure_loaded()
        S = self._store
        if kind == "thumb":
            if not re.fullmatch(r"[a-z0-9_]{1,120}", name):
                return 400, "text/plain; charset=utf-8", b"bad slug"
            thumb_dir = str(self._ext_dir / "presets" / "thumbs")
            for folder in (S.USER_THUMB_DIR, thumb_dir):
                for ext in ("webp", "jpg", "png"):
                    fp = os.path.join(folder, f"{name}.{ext}")
                    if os.path.isfile(fp):
                        mime = "image/jpeg" if ext == "jpg" else f"image/{ext}"
                        return 200, mime, Path(fp).read_bytes()
            return 404, "text/plain; charset=utf-8", b"not found"
        if kind == "scene-thumb":
            if not re.fullmatch(r"sc_[a-z0-9_]{1,80}", name):
                return 400, "text/plain; charset=utf-8", b"bad scene id"
            for ext in ("webp", "jpg", "png"):
                fp = os.path.join(S.SCENE_THUMB_DIR, f"{name}.{ext}")
                if os.path.isfile(fp):
                    mime = "image/jpeg" if ext == "jpg" else f"image/{ext}"
                    return 200, mime, Path(fp).read_bytes()
            return 404, "text/plain; charset=utf-8", b"not found"
        if kind == "outfit-thumb":
            if not re.fullmatch(r"[a-z0-9_]{1,80}", name):
                return 400, "text/plain; charset=utf-8", b"bad outfit id"
            for ext in ("webp", "jpg", "png"):
                fp = os.path.join(S.OUTFIT_THUMB_DIR, f"{name}.{ext}")
                if os.path.isfile(fp):
                    mime = "image/jpeg" if ext == "jpg" else f"image/{ext}"
                    return 200, mime, Path(fp).read_bytes()
            return 404, "text/plain; charset=utf-8", b"not found"
        return 404, "text/plain; charset=utf-8", b"unknown image kind"

    def build_html(self, standalone_direct: bool = False) -> str:
        self._ensure_loaded()
        js_file = self._ext_dir / "js" / "anima_wardrobe_v4_studio.js"
        if not js_file.is_file():
            raise FileNotFoundError(f"未找到前端脚本：{js_file}")
        src = js_file.read_text(encoding="utf-8")
        # 替换 ComfyUI 专属的两个相对模块 import 为宿主 Shim
        src = re.sub(
            r'import\s*\{\s*app\s*\}\s*from\s*["\']\.\./\.\./scripts/app\.js["\']\s*;?',
            "const app = window.__AW_SHIM__.app;",
            src,
            count=1,
        )
        src = re.sub(
            r'import\s*\{\s*api\s*\}\s*from\s*["\']\.\./\.\./scripts/api\.js["\']\s*;?',
            "const api = window.__AW_SHIM__.api;",
            src,
            count=1,
        )
        src = src.replace("</script", "<\\/script")

        init_state = self.load_widget_state()
        init_json = json.dumps(init_state, ensure_ascii=False).replace("</", "<\\/")
        direct_flag = "true" if standalone_direct else "false"

        shim_js = f"""(function(){{
  var DIRECT = {direct_flag};
  var INIT_STATE = {init_json};
  var frameId = Math.random().toString(36).slice(2) + '_';
  var seq = 0, pend = new Map(), imgPend = new Map(), imgCache = new Map(), inflight = new Map(), queue = [], active = 0, MAX_CONC = 6;
  var lastPromptText = '', lastCnSummary = '', lastLevel = '', lastSeed = null;
  var manualThemePicked = false;

  // 在无 allow-same-origin 的 iframe 沙箱里用内存垫片替代 localStorage，避免 SecurityError
  var memStore = Object.create(null);
  try {{
    window.localStorage.getItem('__probe__');
  }} catch (e) {{
    try {{
      Object.defineProperty(window, 'localStorage', {{
        configurable: true,
        value: {{
          getItem: function(k){{ return Object.prototype.hasOwnProperty.call(memStore, k) ? memStore[k] : null; }},
          setItem: function(k, v){{ memStore[k] = String(v); }},
          removeItem: function(k){{ delete memStore[k]; }},
          clear: function(){{ memStore = Object.create(null); }}
        }}
      }});
    }} catch (_) {{}}
  }}

  function mapApiUrl(u) {{
    var s = String(u || '');
    var m = s.match(/^\\/anima-wardrobe-v[3456](\\/.*)$/);
    if (m) return '/api/anima-wardrobe' + m[1];
    if (s.startsWith('/api/anima-wardrobe/')) return s;
    return s;
  }}

  function mapImgUrl(u) {{
    var s = String(u || '');
    var m = s.match(/^\\/anima-wardrobe-v[3456]\\/(thumb|scene-thumb|outfit-thumb)\\/([^?#]+)(?:\\?(.*))?$/);
    if (m) {{
      var clean = '/api/anima-wardrobe/img/' + m[1] + '/' + m[2];
      var qs = m[3] || '';
      var rm = qs.match(/(?:^|&)r=([^&]+)/);
      return {{ path: clean, key: rm ? (clean + '?r=' + rm[1]) : clean }};
    }}
    if (s.startsWith('/api/anima-wardrobe/img/')) {{
      var clean2 = s.split('?')[0];
      return {{ path: clean2, key: s }};
    }}
    return null;
  }}

  // ── 内置原图 Lightbox（替代沙箱内无法弹窗的 window.open(im.src)）──
  var lbEl = null, lbImg = null;
  function openLightbox(src) {{
    if (!src) return;
    if (!lbEl) {{
      lbEl = document.createElement('div');
      lbEl.id = 'aw-lightbox';
      lbEl.innerHTML = '<div class="aw-lb-bar"><span>原图预览（点空白或按 Esc 关闭）</span><button type="button" class="av3-btn" id="aw-lb-close">✕ 关闭</button></div><img id="aw-lb-img" alt="原图预览" />';
      lbEl.addEventListener('click', function(ev) {{
        if (ev.target === lbEl || (ev.target && ev.target.id === 'aw-lb-close')) lbEl.classList.remove('open');
      }});
      document.addEventListener('keydown', function(ev) {{
        if (ev.key === 'Escape' && lbEl && lbEl.classList.contains('open')) {{
          ev.stopPropagation();
          lbEl.classList.remove('open');
        }}
      }}, true);
      document.body.appendChild(lbEl);
      lbImg = lbEl.querySelector('#aw-lb-img');
    }}
    if (lbImg) lbImg.src = src;
    lbEl.classList.add('open');
  }}

  var _origOpen = window.open ? window.open.bind(window) : null;
  window.open = function(url, target) {{
    var s = String(url || '');
    if (s.startsWith('data:image/')) {{
      openLightbox(s);
      return {{ opener: null }};
    }}
    var mi = mapImgUrl(s);
    if (mi) {{
      if (imgCache.has(mi.key)) {{
        openLightbox(imgCache.get(mi.key));
      }} else if (DIRECT || window.parent === window) {{
        openLightbox(mi.path);
      }} else {{
        var id = 'awlb_' + frameId + (++seq);
        imgPend.set(id, function(msg) {{
          if (msg && msg.dataUrl) {{
            imgCache.set(mi.key, msg.dataUrl);
            openLightbox(msg.dataUrl);
          }}
        }});
        window.parent.postMessage({{ __aw_img: 1, id: id, path: mi.path }}, '*');
      }}
      return {{ opener: null }};
    }}
    if (/^https?:\\/\\//i.test(s)) {{
      if (window.parent && window.parent !== window) {{
        window.parent.postMessage({{ __aw_action: 'open-url', url: s }}, '*');
        return {{ opener: null }};
      }}
      return _origOpen ? _origOpen(s, target || '_blank') : null;
    }}
    return _origOpen ? _origOpen(url, target) : null;
  }};

  window.addEventListener('message', function(ev) {{
    if (ev.source !== window.parent) return;
    var d = ev.data;
    if (!d || typeof d !== 'object') return;
    if (d.__aw_res && pend.has(d.id)) {{
      var cb = pend.get(d.id); pend.delete(d.id); cb(d);
    }} else if (d.__aw_img_res && imgPend.has(d.id)) {{
      var icb = imgPend.get(d.id); imgPend.delete(d.id); icb(d);
    }} else if (d.type === 'amane-theme') {{
      applyHostTheme(!!d.night);
    }}
  }});

  function applyHostTheme(isNight) {{
    if (manualThemePicked) return;
    var mask = document.querySelector('.av3-mask');
    if (mask) mask.dataset.av3theme = isNight ? 'dark' : 'paper';
  }}

  function bridgeFetch(url, init) {{
    var mapped = mapApiUrl(url);
    if (DIRECT || window.parent === window) {{
      return window.fetch(mapped, init);
    }}
    var method = String((init && init.method) || 'GET').toUpperCase();
    var body = null;
    if (init && init.body != null) {{
      if (typeof init.body === 'string') {{
        try {{ body = JSON.parse(init.body); }} catch (_) {{ body = init.body; }}
      }} else {{
        body = init.body;
      }}
    }}
    var id = 'awr_' + frameId + (++seq);
    return new Promise(function(resolve, reject) {{
      var tm = setTimeout(function() {{
        pend.delete(id);
        reject(new Error('请求超时'));
      }}, 90000);
      pend.set(id, function(msg) {{
        clearTimeout(tm);
        var txt = typeof msg.raw === 'string' ? msg.raw : JSON.stringify(msg.data == null ? {{}} : msg.data);
        var ok = msg.status ? (msg.status >= 200 && msg.status < 300) : (msg.ok !== false);
        resolve({{
          ok: ok,
          status: msg.status || (ok ? 200 : 500),
          headers: {{ get: function(k){{ return /^content-type$/i.test(k) ? 'application/json; charset=utf-8' : null; }} }},
          json: function(){{ try {{ return Promise.resolve(JSON.parse(txt)); }} catch (_) {{ return Promise.resolve({{}}); }} }},
          text: function(){{ return Promise.resolve(txt); }}
        }});
      }});
      window.parent.postMessage({{ __aw_req: 1, id: id, method: method, path: mapped, body: body }}, '*');
    }});
  }}

  // ── 虚拟节点 & 状态持久化 ──
  var widgetState = Object.assign({{}}, INIT_STATE.widgets || {{}});
  var frameState = Object.assign({{ aspect_ratio: '9:16 (Portrait Widescreen)', width: 720, height: 1280 }}, INIT_STATE.frame || {{}});

  function makeWidgets(obj) {{
    return Object.keys(obj).map(function(name) {{
      return {{ name: name, value: obj[name], label: name, callback: null }};
    }});
  }}

  var promptNode = {{
    id: 45,
    type: 'AnimaV6RandomPrompt',
    comfyClass: 'AnimaV6RandomPrompt',
    widgets: makeWidgets(widgetState),
    _buttons: [],
    addWidget: function(type, text, value, fn) {{
      var b = {{ type: type, name: text, text: text, value: value, callback: fn }};
      if (type === 'button') this._buttons.push(b);
      else this.widgets.push(b);
      return b;
    }}
  }};

  var frameNode = {{
    id: 12,
    type: 'XB_ImageParamsMaster',
    comfyClass: 'XB_ImageParamsMaster',
    widgets: [
      {{ name: 'aspect_ratio', value: frameState.aspect_ratio }},
      {{ name: 'width', value: frameState.width }},
      {{ name: 'height', value: frameState.height }}
    ]
  }};

  function snapshotState() {{
    var w = {{}};
    for (var i = 0; i < promptNode.widgets.length; i++) {{
      var item = promptNode.widgets[i];
      if (item && item.name && item.type !== 'button') w[item.name] = item.value;
    }}
    var f = {{}};
    for (var j = 0; j < frameNode.widgets.length; j++) {{
      var fi = frameNode.widgets[j];
      if (fi && fi.name) f[fi.name] = fi.value;
    }}
    return {{ widgets: w, frame: f }};
  }}

  var saveTimer=null, saveQueue=Promise.resolve();
  function scheduleSave() {{
    clearTimeout(saveTimer);
    saveTimer=setTimeout(function() {{
      saveTimer=null;
      var body=JSON.stringify(snapshotState());
      saveQueue=saveQueue.then(function(){{
        return bridgeFetch('/api/anima-wardrobe/widget-state',{{
          method:'POST',headers:{{'Content-Type':'application/json'}},body:body
        }});
      }}).then(function(r){{
        if(!r.ok)throw Error('衣装设置保存失败');
        document.getElementById('aw-save-error')?.remove();
      }}).catch(function(){{
        if(document.getElementById('aw-save-error'))return;
        var note=document.createElement('div');
        note.id='aw-save-error';note.setAttribute('role','alert');
        note.style.cssText='position:fixed;bottom:12px;left:12px;padding:8px;background:#862742;color:white;border-radius:6px;z-index:2147483647;pointer-events:none';
        note.textContent='衣装设置未保存，请检查文件和写入权限';
        document.body.appendChild(note);
      }});
    }},450);
  }}

  function currentFrame() {{
    var w = 720, h = 1280, ratio = '9:16';
    for (var j = 0; j < frameNode.widgets.length; j++) {{
      var fi = frameNode.widgets[j];
      if (fi.name === 'width' && Number(fi.value) >= 256) w = Number(fi.value);
      if (fi.name === 'height' && Number(fi.value) >= 256) h = Number(fi.value);
      if (fi.name === 'aspect_ratio' && fi.value) ratio = String(fi.value).split(' ')[0];
    }}
    return {{ w: w, h: h, label: ratio }};
  }}

  function buildRollPayload(seedOverride) {{
    var snap = snapshotState().widgets;
    var seed = seedOverride != null ? seedOverride : Math.floor(Math.random() * 2147483000);
    return {{
      section: 'all',
      seed: seed,
      nsfw_level: snap.nsfw_level || 'sfw',
      tag_cap: snap.tag_cap || '自动',
      base_prob: Number(snap.base_prob != null ? snap.base_prob : 0.8),
      weights_json: snap.weights_json || '',
      disabled_sections: snap.disabled_sections || '',
      lock_fields: snap.lock_fields || '',
      force_role: snap.force_role || '',
      selected_roles: snap.selected_roles || '',
      role_works: snap.role_works || '',
      extra_body: snap.extra_body || '',
      appearance_follow: snap.appearance_follow !== false,
      hair_follow: snap.hair_follow !== false,
      hair_len_pick: snap.hair_len_pick || '角色标签发型',
      hair_tie_pick: snap.hair_tie_pick || '角色标签发型',
      hair_curl_pick: snap.hair_curl_pick || '角色标签发型',
      hair_acc_pick: snap.hair_acc_pick || '角色标签发型',
      breast_size: snap.breast_size || '不指定',
      outfit_style: snap.outfit_style || '随机',
      role_fav_only: !!snap.role_fav_only,
      role_pick: snap.role_pick !== false,
      scene_pick: !!snap.scene_pick,
      dry_skin_filter: !!snap.dry_skin_filter,
      dry_skin_groups: String(snap.dry_skin_groups || ''),
      dry_skin_tags: String(snap.dry_skin_tags || ''),
      duo_role_fill: snap.duo_role_fill !== false,
      pick_pool_mode: String(snap.pick_pool_mode || ''),
      pick_pool_ids: String(snap.pick_pool_ids || ''),
      age_look: snap.age_look || '不指定',
      force_white_bg: !!snap.force_white_bg,
      lora_outfit_mode: !!snap.lora_outfit_mode
    }};
  }}

  async function rollFreshAndReflect() {{
    var seed = Math.floor(Math.random() * 2147483000);
    var r = await bridgeFetch('/anima-wardrobe-v6/roll', {{
      method: 'POST',
      headers: {{ 'Content-Type': 'application/json' }},
      body: JSON.stringify(buildRollPayload(seed))
    }});
    var d = await r.json();
    if (!d || d.error) throw new Error((d && d.error) || '抽词失败');
    lastPromptText = String(d.text || '').trim();
    lastCnSummary = String(d.cn_summary || '');
    lastLevel = String(d.level_label || d.level || '');
    lastSeed = seed;
    var outEl = document.querySelector('.av3-out');
    if (outEl) outEl.textContent = lastPromptText || '（空）';
    var sumEl = document.querySelector('.av3-sum');
    if (sumEl) sumEl.textContent = lastCnSummary ? '中文摘要：' + lastCnSummary : '';
    var st = document.getElementById('av3-status');
    if (st) {{
      st.textContent = '已抽新词 · seed ' + seed + (lastLevel ? ' · ' + lastLevel : '');
      st.className = 'av3-meta av3-ok';
    }}
    return lastPromptText;
  }}

  function getDisplayedPrompt() {{
    var outEl = document.querySelector('.av3-out');
    if (outEl) {{
      var txt = String(outEl.textContent || '').trim();
      if (!txt || txt.indexOf('点下方「全部随机」') === 0 || txt === '（空）') {{
        // 面板重绘（例如套用新预设）把预览框重置回占位语，清空旧缓存避免误发过期提示词
        lastPromptText = '';
        return '';
      }}
      lastPromptText = txt;
      return txt;
    }}
    return lastPromptText || '';
  }}

  function sendToHost(action, promptText) {{
    var f = currentFrame();
    var msg = {{
      __aw_action: action,
      prompt: promptText,
      width: f.w,
      height: f.h,
      ratio: f.label,
      seed: lastSeed,
      cn_summary: lastCnSummary,
      level: lastLevel
    }};
    if (window.parent && window.parent !== window) {{
      window.parent.postMessage(msg, '*');
    }} else if (action === 'copy' && navigator.clipboard) {{
      navigator.clipboard.writeText(promptText).catch(function(){{}});
    }}
  }}

  function setLocalStatus(text, cls) {{
    var st = document.getElementById('av3-status');
    if (st) {{
      st.textContent = text;
      st.className = 'av3-meta' + (cls ? ' ' + cls : '');
    }}
  }}

  // ── 捕获原版 /roll 响应，更新 lastPromptText 并附带最新 age_look / force_white_bg / lora_outfit_mode ──
  var apiObj = {{
    fetchApi: function(url, init) {{
      var u = String(url || '');
      var patchedInit = init;
      if (/\\/roll(?:\\?|$)/.test(u) && init && init.method && String(init.method).toUpperCase() === 'POST' && typeof init.body === 'string') {{
        try {{
          var bodyObj = JSON.parse(init.body);
          var snap = snapshotState().widgets;
          if (bodyObj.age_look === undefined) bodyObj.age_look = snap.age_look || '不指定';
          if (bodyObj.force_white_bg === undefined) bodyObj.force_white_bg = !!snap.force_white_bg;
          if (bodyObj.lora_outfit_mode === undefined) bodyObj.lora_outfit_mode = !!snap.lora_outfit_mode;
          patchedInit = Object.assign({{}}, init, {{ body: JSON.stringify(bodyObj) }});
        }} catch (_) {{}}
      }}
      var p = bridgeFetch(u, patchedInit);
      if (/\\/(?:characters|scenes|outfit-library)\\/thumb(?:-clear)?(?:\\?|$)/.test(u)) {{
        // 上传或清除缩略图后立即清前端图缓存，避免命中旧图
        p.then(function() {{ imgCache.clear(); }}).catch(function() {{}});
      }}
      if (/\\/roll(?:\\?|$)/.test(u)) {{
        return p.then(function(resp) {{
          var origJson = resp.json.bind(resp);
          resp.json = function() {{
            return origJson().then(function(d) {{
              if (d && typeof d.text === 'string' && d.text.trim()) {{
                lastPromptText = d.text.trim();
                lastCnSummary = String(d.cn_summary || '');
                lastLevel = String(d.level_label || d.level || '');
              }}
              return d;
            }});
          }};
          return resp;
        }});
      }}
      return p;
    }}
  }};

  var appObj = {{
    canvas: {{}},
    graph: {{
      _nodes: [promptNode, frameNode],
      nodes: [promptNode, frameNode],
      setDirtyCanvas: function() {{ scheduleSave(); }}
    }},
    registerExtension: function(ext) {{
      window.__AW_EXT__ = ext;
      setTimeout(function() {{
        try {{
          var Ctor = function() {{}};
          Ctor.prototype = Object.create(Object.prototype);
          Promise.resolve(ext.beforeRegisterNodeDef && ext.beforeRegisterNodeDef(Ctor, {{ name: 'AnimaV6RandomPrompt' }})).then(function() {{
            if (typeof Ctor.prototype.onNodeCreated === 'function') {{
              Ctor.prototype.onNodeCreated.call(promptNode);
            }}
            var openBtn = promptNode._buttons.find(function(b){{ return b.text && b.text.indexOf('打开随机面板') >= 0; }}) || promptNode._buttons[0];
            if (openBtn && typeof openBtn.callback === 'function') {{
              openBtn.callback();
              mountEnhancements();
            }}
          }});
        }} catch (e) {{
          document.body.innerHTML = '<div style="padding:24px;color:#f87171;font:14px/1.6 sans-serif">Anima 词库面板初始化失败：' + String(e && e.message || e) + '</div>';
        }}
      }}, 0);
    }}
  }};

  window.__AW_SHIM__ = {{ app: appObj, api: apiObj, promptNode: promptNode, frameNode: frameNode }};

  // ── 缩略图沙箱代理（复用 LoRA 轮盘同款 IntersectionObserver + 并发限流 + LRU 缓存）──
  function settleImg(key, dataUrl) {{
    var list = inflight.get(key) || [];
    inflight.delete(key);
    if (dataUrl) {{
      if (imgCache.size > 400) imgCache.delete(imgCache.keys().next().value);
      imgCache.set(key, dataUrl);
    }}
    for (var i = 0; i < list.length; i++) {{
      var el = list[i];
      if (!el || !el.isConnected || el.getAttribute('data-aw-key') !== key) continue;
      if (dataUrl) el.setAttribute('src', dataUrl);
      else el.dispatchEvent(new Event('error'));
    }}
  }}

  function pumpImg() {{
    while (active < MAX_CONC && queue.length) {{
      var job = queue.shift();
      var key = job.key, path = job.path;
      var list = inflight.get(key);
      if (!list || !list.some(function(el){{ return el && el.isConnected && el.getAttribute('data-aw-key') === key; }})) {{
        inflight.delete(key);
        continue;
      }}
      active++;
      (function(k, s) {{
        var id = 'awi_' + frameId + (++seq);
        var tm = setTimeout(function() {{
          if (!imgPend.has(id)) return;
          imgPend.delete(id);
          active = Math.max(0, active - 1);
          settleImg(k, '');
          pumpImg();
        }}, 30000);
        imgPend.set(id, function(msg) {{
          clearTimeout(tm);
          active = Math.max(0, active - 1);
          settleImg(k, msg && msg.dataUrl ? msg.dataUrl : '');
          pumpImg();
        }});
        window.parent.postMessage({{ __aw_img: 1, id: id, path: s }}, '*');
      }})(key, path);
    }}
  }}

  function loadImgNow(el) {{
    if (!el || !el.isConnected) return;
    var s = el.getAttribute('data-aw-src') || '';
    var k = el.getAttribute('data-aw-key') || s;
    if (!s) return;
    if (imgCache.has(k)) {{ el.setAttribute('src', imgCache.get(k)); return; }}
    var list = inflight.get(k);
    if (list) {{ if (list.indexOf(el) < 0) list.push(el); return; }}
    inflight.set(k, [el]);
    queue.push({{ key: k, path: s }});
    pumpImg();
  }}

  var io = typeof IntersectionObserver === 'function' ? new IntersectionObserver(function(entries) {{
    for (var i = 0; i < entries.length; i++) {{
      if (!entries[i].isIntersecting) continue;
      var el = entries[i].target;
      io.unobserve(el);
      loadImgNow(el);
    }}
  }}, {{ rootMargin: '600px 0px' }}) : null;

  function fixImg(el) {{
    if (!el || el.tagName !== 'IMG') return;
    var raw = el.getAttribute('src') || '';
    var mapped = mapImgUrl(raw);
    if (!mapped) return;
    if (DIRECT || window.parent === window) {{
      if (raw !== mapped.key) el.setAttribute('src', mapped.key);
      return;
    }}
    el.setAttribute('data-aw-src', mapped.path);
    el.setAttribute('data-aw-key', mapped.key);
    el.removeAttribute('src');
    if (imgCache.has(mapped.key)) {{
      el.setAttribute('src', imgCache.get(mapped.key));
      return;
    }}
    if (!io || el.closest('.av3-modal,.av3-pop,.av3-preview')) {{
      loadImgNow(el);
      return;
    }}
    io.observe(el);
  }}

  function unobsImg(n) {{
    if (!io || !n || n.nodeType !== 1) return;
    if (n.tagName === 'IMG') io.unobserve(n);
    else if (n.querySelectorAll) n.querySelectorAll('img[data-aw-src]').forEach(function(el){{ io.unobserve(el); }});
  }}

  // ── 面板增强：全屏挂载 + 保留结果预览 + 注入「抽新并生图 / 用此条生图 / 送入本页出图 / 送入轮盘 / 复制」──
  function injectHostBar() {{
    var statusEl = document.getElementById('av3-status');
    if (!statusEl) return;
    var actBox = statusEl.closest('.av3-box');
    if (!actBox || actBox.querySelector('#aw-host-bar')) return;

    // 让右上角生成结果框可见（原版为了省 ComfyUI 空间隐藏了，在独立页里直接展示抽出的英文词条非常实用）
    var outEl = document.querySelector('.av3-out');
    if (outEl) {{
      var outBox = outEl.closest('.av3-box');
      if (outBox) outBox.classList.add('aw-show-out');
    }}

    // 隐藏原版「关闭」按钮，避免在页签内误关成空白
    var headBtns = document.querySelectorAll('.av3-head > button.av3-btn');
    for (var i = 0; i < headBtns.length; i++) {{
      if (String(headBtns[i].textContent || '').trim() === '关闭') {{
        headBtns[i].style.display = 'none';
      }}
    }}

    // 监听手动点主题，记录后不再被宿主主题覆盖
    var themePop = document.querySelector('.av3-theme-pop');
    if (themePop && !themePop.__awHooked) {{
      themePop.__awHooked = true;
      themePop.addEventListener('click', function() {{ manualThemePicked = true; }});
    }}

    var bar = document.createElement('div');
    bar.id = 'aw-host-bar';
    bar.className = 'aw-host-bar';

    function mk(label, cls, title, handler) {{
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'av3-btn ' + (cls || '');
      b.textContent = label;
      b.title = title || '';
      b.onclick = handler;
      return b;
    }}

    bar.appendChild(mk('🚀 抽新并生图', 'aw-go', '按当前配置重新抽一条提示词，并连同当前画幅直接送本页出图开画', async function() {{
      try {{
        setLocalStatus('正在按当前配置抽新词…', '');
        var txt = await rollFreshAndReflect();
        if (!txt) {{ setLocalStatus('抽出的提示词为空', 'no'); return; }}
        sendToHost('draw-now', txt);
        setLocalStatus('已送入本页出图并开始生成', 'ok');
      }} catch (e) {{
        setLocalStatus('抽词失败：' + (e.message || e), 'no');
      }}
    }}));

    bar.appendChild(mk('🎨 用此条生图', 'aw-use', '用当前已抽出的预览提示词直接开始出图（未抽过则自动先抽一条）', async function() {{
      try {{
        var txt = getDisplayedPrompt();
        if (!txt) txt = await rollFreshAndReflect();
        if (!txt) {{ setLocalStatus('提示词为空', 'no'); return; }}
        sendToHost('draw-now', txt);
        setLocalStatus('已用当前提示词开始出图', 'ok');
      }} catch (e) {{
        setLocalStatus('出图失败：' + (e.message || e), 'no');
      }}
    }}));

    bar.appendChild(mk('📥 送入本页出图', '', '把提示词和画幅填入「本页出图」页签，手动微调后再生成', async function() {{
      try {{
        var txt = getDisplayedPrompt();
        if (!txt) txt = await rollFreshAndReflect();
        if (!txt) {{ setLocalStatus('提示词为空', 'no'); return; }}
        sendToHost('send-draw', txt);
        setLocalStatus('已填入「本页出图」', 'ok');
      }} catch (e) {{
        setLocalStatus('发送失败：' + (e.message || e), 'no');
      }}
    }}));

    bar.appendChild(mk('🎰 送入轮盘', '', '把提示词和画幅同步到 LoRA 轮盘', async function() {{
      try {{
        var txt = getDisplayedPrompt();
        if (!txt) txt = await rollFreshAndReflect();
        if (!txt) {{ setLocalStatus('提示词为空', 'no'); return; }}
        sendToHost('send-roul', txt);
        setLocalStatus('已送到 LoRA 轮盘', 'ok');
      }} catch (e) {{
        setLocalStatus('发送失败：' + (e.message || e), 'no');
      }}
    }}));

    bar.appendChild(mk('📋 复制正文', '', '复制当前英文提示词到剪贴板', async function() {{
      try {{
        var txt = getDisplayedPrompt();
        if (!txt) txt = await rollFreshAndReflect();
        if (!txt) {{ setLocalStatus('还没有可复制的提示词', 'no'); return; }}
        sendToHost('copy', txt);
        setLocalStatus('已复制正文（' + txt.length + ' 字符）', 'ok');
      }} catch (e) {{
        setLocalStatus('复制失败：' + (e.message || e), 'no');
      }}
    }}));

    statusEl.parentNode.insertBefore(bar, statusEl);
  }}

  function mountEnhancements() {{
    var mo = new MutationObserver(function(ms) {{
      var needBar = false;
      for (var i = 0; i < ms.length; i++) {{
        var m = ms[i];
        if (m.type === 'attributes' && m.attributeName === 'src') {{
          fixImg(m.target);
        }} else {{
          if (m.removedNodes && io) m.removedNodes.forEach(unobsImg);
          if (m.addedNodes && m.addedNodes.length) {{
            needBar = true;
            m.addedNodes.forEach(function(n) {{
              if (n.nodeType !== 1) return;
              if (n.tagName === 'IMG') fixImg(n);
              else if (n.querySelectorAll) n.querySelectorAll('img[src]').forEach(fixImg);
            }});
          }}
        }}
      }}
      if (needBar) injectHostBar();
    }});
    mo.observe(document.documentElement, {{ subtree: true, childList: true, attributes: true, attributeFilter: ['src'] }});
    document.querySelectorAll('img[src]').forEach(fixImg);
    injectHostBar();
    // 阻止点击外围遮罩关闭面板；同时接管未加载完的预览图 ↗ 看原图点击
    document.addEventListener('click', function(ev) {{
      if (ev.target && ev.target.classList && ev.target.classList.contains('av3-mask')) {{
        ev.stopPropagation();
        return;
      }}
      var zoom = ev.target && ev.target.closest ? ev.target.closest('.av3-imgzoom') : null;
      if (zoom) {{
        var fig = zoom.parentElement;
        var im = fig ? fig.querySelector('img') : null;
        if (im) {{
          var cur = im.getAttribute('src') || '';
          var raw = cur.startsWith('data:image/') ? cur : (im.getAttribute('data-aw-src') || cur);
          if (raw) {{
            ev.stopPropagation();
            ev.preventDefault();
            window.open(raw, '_blank');
          }}
        }}
      }}
    }}, true);
    if (window.parent && window.parent !== window) {{
      window.parent.postMessage({{ __aw_ready: 1 }}, '*');
    }}
  }}
}})();"""

        override_css = """
html, body {
  margin: 0;
  padding: 0;
  width: 100%;
  height: 100%;
  overflow: hidden;
  background: transparent;
}
.av3-mask {
  position: fixed !important;
  inset: 0 !important;
  padding: 0 !important;
  background: transparent !important;
  z-index: 10 !important;
}
.av3-panel {
  width: 100vw !important;
  height: 100vh !important;
  max-width: 100vw !important;
  max-height: 100vh !important;
  border-radius: 0 !important;
  border: 0 !important;
  box-shadow: none !important;
}
.av3-box.aw-show-out {
  display: block !important;
}
.av3-box.aw-show-out .av3-out {
  max-height: 145px;
  overflow-y: auto;
  user-select: text;
  word-break: break-word;
}
.aw-host-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--av3-bd, rgba(255,255,255,.12));
}
.aw-host-bar .aw-go {
  background: linear-gradient(135deg, #2563eb, #4f46e5) !important;
  border-color: #60a5fa !important;
  color: #fff !important;
  font-weight: 600;
}
.aw-host-bar .aw-use {
  background: linear-gradient(135deg, #059669, #10b981) !important;
  border-color: #34d399 !important;
  color: #fff !important;
  font-weight: 600;
}
#aw-lightbox {
  display: none;
  position: fixed;
  inset: 0;
  z-index: 99999;
  background: rgba(5, 8, 14, .92);
  backdrop-filter: blur(6px);
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 18px;
}
#aw-lightbox.open {
  display: flex;
}
#aw-lightbox .aw-lb-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  color: #cbd5e1;
  font: 13px/1.4 system-ui, -apple-system, sans-serif;
}
#aw-lightbox img {
  max-width: 94vw;
  max-height: 84vh;
  object-fit: contain;
  border-radius: 8px;
  box-shadow: 0 20px 60px rgba(0, 0, 0, .65);
}
"""
        return (
            '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8" />'
            '<meta name="viewport" content="width=device-width, initial-scale=1" />'
            "<title>Anima 词库</title>"
            f"<style>{override_css}</style>"
            f"<script>{shim_js}</script>"
            "</head><body>"
            f'<script type="module">{src}</script>'
            "</body></html>"
        )

    def handle_request(
        self, method: str, target: str, body_bytes: bytes | None = None, standalone_direct: bool = False
    ) -> tuple[int, str, bytes]:
        parsed = urllib.parse.urlsplit(target)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        m = (method or "GET").upper()

        prefix = "/api/anima-wardrobe"
        if not path.startswith(prefix):
            return _json_resp({"error": "invalid prefix"}, 404)
        sub = path[len(prefix):] or "/"

        # 图片代理路由：/api/anima-wardrobe/img/{kind}/{name}
        if sub.startswith("/img/") and m in ("GET", "HEAD"):
            rest = sub[len("/img/"):]
            parts = rest.split("/", 1)
            if len(parts) != 2:
                return 400, "text/plain; charset=utf-8", b"bad image path"
            return self.serve_image(parts[0], urllib.parse.unquote(parts[1]))

        if sub == "/html" and m == "GET":
            try:
                html_doc = self.build_html(standalone_direct=standalone_direct)
                return _json_resp({"ok": True, "html": html_doc}, 200)
            except Exception as exc:
                return _json_resp({"ok": False, "error": f"Anima 词库页面生成失败：{exc}"}, 500)

        if sub == "/widget-state":
            try:
                if m == "GET":
                    return _json_resp({"ok": True, "state": self.load_widget_state()})
                if m != "POST":
                    return _json_resp({"error": "method not allowed"}, 405)
                patch = self._parse_json(body_bytes)
                keys = ("widgets", "frame")
                if not any(k in patch for k in keys) or any(
                    k in patch and not isinstance(patch[k], dict) for k in keys
                ):
                    return _json_resp({"error": "无效的衣装设置，已取消保存"}, 400)
                with _LOCK:
                    previous = self.load_widget_state() if self.state_file.exists() else self._seed_state_from_workflow()
                    for k in keys:
                        previous[k].update(patch.get(k, {}))
                    saved = self.save_widget_state(previous)
                return _json_resp({"ok": True, "state": saved})
            except (OSError, ValueError):
                return _json_resp({"error": "衣装设置读写失败，请检查文件格式和写入权限"}, 500)

        try:
            self._ensure_loaded()
        except Exception as exc:
            return _json_resp({"ok": False, "error": str(exc)}, 500)

        R = self._rules
        S = self._store
        N = self._nodes
        body = self._parse_json(body_bytes) if m == "POST" else {}

        try:
            if m == "GET":
                if sub == "/health":
                    return _json_resp({
                        "ok": True,
                        "version": self._version,
                        "ext_dir": str(self._ext_dir),
                        "sections": len(R.sections()),
                        "fields": len(R.field_keys()),
                        "options": sum(len(f.get("opts", [])) for s in R.sections() for f in s["fields"]),
                        "scenes": len(R.scene_list()),
                        "outfit_library": len(R.library_data().get("items") or []),
                        "outfit_library_active": (R.library_data().get("meta") or {}).get("active") or "",
                        "library_scene_override": R.library_scene_override(),
                        "library_yield_guard": R.scene_yield_guard(),
                        "levels": list(R.LEVEL_KEYS),
                    })
                if sub == "/pools":
                    return _json_resp(N.pools_payload())
                if sub == "/contract":
                    return _json_resp(N.contract_payload())
                if sub == "/characters":
                    return _json_resp(N.characters_payload())
                if sub == "/characters/detail":
                    tag = (qs.get("tag") or [""])[0]
                    data = N.character_detail_payload(tag)
                    if not data.get("ok"):
                        return _json_resp({"error": data.get("error", "找不到该角色")}, 404)
                    return _json_resp(data)
                if sub == "/scenes":
                    return _json_resp(N.scenes_payload())
                if sub == "/roll-options":
                    return _json_resp({
                        "levels": N.contract_payload()["levels"],
                        "tag_cap_choices": ["自动", "16", "20", "24", "28", "32", "36", "40", "48"],
                        "base_prob_default": R.DEFAULT_BASE_PROB,
                        "weights_default": R.empty_weights(),
                        "dry_skin_groups": [
                            {
                                "id": k,
                                "zh": zh,
                                "tags": list(tags),
                                "items": [{"en": en, "zh": z} for en, z in R.skin_moisture_items(k)],
                            }
                            for k, zh, tags in R.skin_moisture_group_options()
                        ],
                        "sections": [
                            {"id": s["id"], "title": s["title"], "max_level": R.section_max_level(s["id"])}
                            for s in R.sections()
                        ],
                    })
                if sub == "/presets":
                    return _json_resp({"presets": S.list_presets()})
                if sub == "/favorites":
                    return _json_resp({"favorites": S.list_favorites()})
                if sub == "/scenes/favorites":
                    return _json_resp({"favorites": S.list_scene_favorites()})
                if sub == "/works/favorites":
                    return _json_resp({"favorites": S.list_work_favorites()})
                if sub == "/outfits":
                    return _json_resp({"outfits": S.list_outfits()})
                if sub == "/outfit-library":
                    return _json_resp(S.library_payload())
                # 兼容直接访问 /thumb/{name} 等路径
                for kind in ("thumb", "scene-thumb", "outfit-thumb"):
                    if sub.startswith(f"/{kind}/"):
                        return self.serve_image(kind, urllib.parse.unquote(sub[len(kind) + 2:]))
                return _json_resp({"error": f"未知接口：{sub}"}, 404)

            if m == "POST":
                if sub == "/roll":
                    return self._handle_roll(body)
                if sub == "/presets/save":
                    items = S.save_preset(body.get("name"), body.get("data"))
                    return _json_resp({"presets": items})
                if sub == "/presets/delete":
                    return _json_resp({"presets": S.delete_preset(body.get("name"))})
                if sub == "/favorites/toggle":
                    items = S.toggle_favorite(body.get("tag"), body.get("on"))
                    return _json_resp({"favorites": items})
                if sub == "/scenes/favorites/toggle":
                    items = S.toggle_scene_favorite(body.get("id"), body.get("on"))
                    return _json_resp({"favorites": items})
                if sub == "/scenes/aspect":
                    sid = str(body.get("id") or "").strip()
                    S.set_scene_aspect(sid, body.get("a"))
                    R.clear_cache()
                    return _json_resp({"ok": True, "id": sid, "aspect": R.scene_aspect(sid)})
                if sub == "/scenes/save":
                    rec = body.get("scene")
                    if not isinstance(rec, dict):
                        return _json_resp({"error": "缺少 scene 字段"}, 400)
                    errs = self._scene_tag_errors(rec.get("tags"))
                    if errs:
                        return _json_resp({"error": "；".join(errs[:6])}, 400)
                    _items, sid = S.save_user_scene(rec, new=bool(body.get("new")))
                    R.clear_cache()
                    return _json_resp({"ok": True, "id": sid, "data": N.scenes_payload()})
                if sub == "/scenes/delete":
                    S.delete_user_scene(body.get("id"))
                    R.clear_cache()
                    return _json_resp({"ok": True, "data": N.scenes_payload()})
                if sub == "/scenes/thumb":
                    sid = str(body.get("id") or "").strip()
                    raw = _decode_data_url(body.get("image"))
                    fmt = S.set_user_scene_thumb(sid, raw)
                    R.clear_cache()
                    return _json_resp({"ok": True, "id": sid, "fmt": fmt, "url": f"/anima-wardrobe-v6/scene-thumb/{sid}"})
                if sub == "/scenes/thumb-clear":
                    sid = str(body.get("id") or "").strip()
                    S.clear_user_scene_thumb(sid)
                    R.clear_cache()
                    return _json_resp({"ok": True, "id": sid})
                if sub == "/works/favorites/toggle":
                    items = S.toggle_work_favorite(body.get("work"), body.get("on"))
                    return _json_resp({"favorites": items})
                if sub == "/characters/save":
                    taken = [c.get("tag") for c in R.characters_data().get("characters", [])]
                    rec, _ov = S.save_user_character(
                        body.get("mode"), body.get("tag"), body.get("fields") or {}, taken_tags=taken
                    )
                    return _json_resp(self._chars_resp({"character": rec}))
                if sub == "/characters/delete":
                    tags = body.get("tags")
                    if isinstance(tags, list) and tags:
                        ok, bad, _ov = S.delete_characters([str(t) for t in tags])
                        if not ok:
                            return _json_resp({"error": (bad[0]["error"] if bad else "删除失败"), "failed": bad}, 400)
                        return _json_resp(self._chars_resp({"deleted": ok, "failed": bad}))
                    kind, _ov = S.delete_character(body.get("tag"))
                    return _json_resp(self._chars_resp({"deleted": [str(body.get("tag") or "")], "kind": kind}))
                if sub == "/characters/reset":
                    S.reset_user_character(body.get("tag"))
                    return _json_resp(self._chars_resp())
                if sub == "/characters/thumb":
                    raw = _decode_data_url(body.get("data_url"))
                    slug = S.set_user_thumb(body.get("tag"), raw)
                    return _json_resp(self._chars_resp({"thumb": slug}))
                if sub == "/characters/thumb-clear":
                    slug = S.clear_user_thumb(body.get("tag"))
                    return _json_resp(self._chars_resp({"thumb": slug}))
                if sub == "/outfits/save":
                    rec, items = S.save_outfit(body.get("role"), body.get("outfit") or {}, new=bool(body.get("new")))
                    R.clear_cache()
                    return _json_resp({"ok": True, "outfit": rec, "list": items, "outfits": S.list_outfits()})
                if sub == "/outfits/import":
                    role = body.get("role")
                    items = body.get("outfits")
                    if not isinstance(items, list) or not items:
                        return _json_resp({"error": "outfits 必须是非空数组"}, 400)
                    added, errors = [], []
                    for idx, o in enumerate(items):
                        try:
                            rec, _lst = S.save_outfit(role, o or {}, new=bool(body.get("new", True)))
                            added.append(rec)
                        except ValueError as exc:
                            errors.append({"index": idx, "id": (o or {}).get("id") if isinstance(o, dict) else "", "error": str(exc)})
                    R.clear_cache()
                    return _json_resp({"ok": True, "added": added, "errors": errors, "outfits": S.list_outfits()})
                if sub == "/outfits/delete":
                    items, enabled = S.delete_outfit(body.get("role"), body.get("id"))
                    R.clear_cache()
                    return _json_resp({"ok": True, "list": items, "enabled": enabled, "outfits": S.list_outfits()})
                if sub == "/outfits/enable":
                    enabled = S.set_outfit_enabled(body.get("role"), body.get("id"))
                    R.clear_cache()
                    return _json_resp({"ok": True, "enabled": enabled, "outfits": S.list_outfits()})
                if sub == "/outfit-library/save":
                    rec, items = S.save_library_outfit(body.get("outfit") or {}, new=bool(body.get("new")))
                    R.clear_cache()
                    return _json_resp({"ok": True, "outfit": rec, "count": len(items), "library": S.library_payload()})
                if sub == "/outfit-library/thumb":
                    oid = str(body.get("id") or "").strip()
                    raw = _decode_data_url(body.get("image"))
                    fmt = S.set_library_outfit_thumb(oid, raw)
                    R.clear_cache()
                    return _json_resp({"ok": True, "id": oid, "fmt": fmt, "library": S.library_payload()})
                if sub == "/outfit-library/thumb-clear":
                    S.clear_library_outfit_thumb(body.get("id"))
                    R.clear_cache()
                    return _json_resp({"ok": True, "library": S.library_payload()})
                if sub == "/outfit-library/delete":
                    items = S.delete_library_outfit(body.get("id"))
                    R.clear_cache()
                    return _json_resp({"ok": True, "count": len(items), "library": S.library_payload()})
                if sub == "/outfit-library/enable":
                    active = S.set_library_active(body.get("id"))
                    R.clear_cache()
                    return _json_resp({"ok": True, "active": active, "library": S.library_payload()})
                if sub == "/outfit-library/pool":
                    pool = S.set_library_pool(
                        on=body.get("on", None),
                        cats=body.get("cats", None),
                        max_level=body.get("max_level", None),
                        ids=body.get("ids", None),
                    )
                    R.clear_cache()
                    return _json_resp({"ok": True, "pool": pool, "library": S.library_payload()})
                if sub == "/outfit-library/override":
                    field = str(body.get("field") or "").strip().lower()
                    value = str(body.get("value") or "").strip().lower()
                    if field not in ("socks", "shoes"):
                        return _json_resp({"error": "只支持 socks / shoes"}, 400)
                    if value:
                        _sec, fld = R.field_by_key(field)
                        vals = {str(o[1]).strip().lower() for o in ((fld or {}).get("opts") or [])}
                        if field == "shoes":
                            vals.add(str(getattr(R, "NO_SHOES_TAG", "no shoes")).lower())
                        if value not in vals:
                            return _json_resp({"error": f"词库里没有这个选项：{value}"}, 400)
                    ov = S.set_library_override(field, value)
                    R.clear_cache()
                    return _json_resp({"ok": True, "overrides": ov, "library": S.library_payload()})
                if sub == "/outfit-library/scene-override":
                    raw_en = body.get("enabled")
                    enabled = raw_en if isinstance(raw_en, bool) else str(raw_en or "").strip().lower() in ("1", "true", "yes", "on")
                    val = S.set_library_scene_override(enabled)
                    R.clear_cache()
                    return _json_resp({"ok": True, "scene_override": val, "library": S.library_payload()})
                if sub == "/outfit-library/yield-guard":
                    return _json_resp({
                        "ok": True,
                        "deprecated": True,
                        "yield_guard": R.scene_yield_guard(),
                        "scene_override": S.library_scene_override(),
                        "library": S.library_payload(),
                    })
                return _json_resp({"error": f"未知接口：{sub}"}, 404)
            return _json_resp({"error": "method not allowed"}, 405)
        except ValueError as exc:
            return _json_resp({"error": str(exc)}, 400)
        except Exception as exc:
            return _json_resp({"error": str(exc), "traceback": traceback.format_exc()[-1500:]}, 500)

    def _handle_roll(self, body: dict[str, Any]) -> tuple[int, str, bytes]:
        R = self._rules
        section = str(body.get("section") or "all")
        seed = body.get("seed", None)
        try:
            seed = None if seed in (None, "") else int(seed)
        except (TypeError, ValueError):
            seed = None

        enabled = set(R.section_ids())
        for chunk in str(body.get("disabled_sections") or "").replace("\n", ",").split(","):
            c = chunk.strip()
            if c:
                enabled.discard(c)
        locks = set()
        for chunk in str(body.get("lock_fields") or "").replace("\n", ",").split(","):
            c = chunk.strip()
            if c:
                locks.add(c)
        if section != "all":
            if section not in set(R.section_ids()):
                return _json_resp({"error": f"未知段落 id：{section}"}, 400)
            for sid in R.section_ids():
                if sid != section:
                    enabled.discard(sid)

        saved_w = self.load_widget_state().get("widgets") or {}
        weights_raw = body.get("weights_json") or ""

        res = R.draw(
            level=body.get("nsfw_level") or "sfw",
            seed=seed,
            base_prob=float(body.get("base_prob") or R.DEFAULT_BASE_PROB),
            weights=R.parse_weights(weights_raw),
            enabled_sections=enabled,
            locks=locks,
            tag_cap=body.get("tag_cap") or "自动",
            force_role=str(body.get("force_role") or "").strip(),
            extra_body=str(body.get("extra_body") or ""),
            appearance_follow=bool(body.get("appearance_follow", True)),
            selected_roles=R.parse_selected_roles(body.get("selected_roles") or ""),
            big_breasts=bool(body.get("big_breasts", False)),
            breast_size=str(body.get("breast_size") or "不指定"),
            age_look=str(body.get("age_look") if body.get("age_look") is not None else saved_w.get("age_look", "不指定")),
            role_works=str(body.get("role_works") or "").strip(),
            outfit_style=str(body.get("outfit_style") or "随机"),
            role_fav_only=bool(body.get("role_fav_only", False)),
            hair_follow=bool(body.get("hair_follow", True)),
            hair_picks={
                "hair_len": str(body.get("hair_len_pick") or "").strip(),
                "hair_tie": str(body.get("hair_tie_pick") or "").strip(),
                "hair_curl": str(body.get("hair_curl_pick") or "").strip(),
                "hair_acc": str(body.get("hair_acc_pick") or "").strip(),
            },
            role_pick=bool(body.get("role_pick", True)),
            scene_pick=bool(body.get("scene_pick", False)),
            forced=self._forced_of(weights_raw),
            dry_skin_filter=bool(body.get("dry_skin_filter", False)),
            dry_skin_groups=str(body.get("dry_skin_groups") or "").strip(),
            dry_skin_tags=str(body.get("dry_skin_tags") or "").strip(),
            duo_role_fill=bool(body.get("duo_role_fill", True)),
            pick_pool_mode=str(body.get("pick_pool_mode") or "").strip(),
            pick_pool_ids=str(body.get("pick_pool_ids") or "").strip(),
            force_white_bg=bool(body.get("force_white_bg") if body.get("force_white_bg") is not None else saved_w.get("force_white_bg", False)),
            lora_outfit_mode=bool(body.get("lora_outfit_mode") if body.get("lora_outfit_mode") is not None else saved_w.get("lora_outfit_mode", False)),
            scene_fixed=self._scene_fixed_of(weights_raw),
        )
        return _json_resp({
            "text": res["text"],
            "tags": _jsonable(res["tags"]),
            "state": _jsonable(res["state"]),
            "level": res["level"],
            "level_label": res["level_label"],
            "cn_summary": res["cn_summary"],
            "dropped": res["dropped"],
            "notes": res["notes"],
            "report": {
                "n": res["report"]["n"],
                "ok_f": res["report"]["ok_f"],
                "total_f": res["report"]["total_f"],
                "ok_s": res["report"]["ok_s"],
                "total_s": res["report"]["total_s"],
                "real_level": res["report"]["real_level"],
                "drawn": res["report"]["drawn"],
                "role_full": res["report"].get("role_full") or [],
            },
        })

    @staticmethod
    def _parse_json(body_bytes: bytes | None) -> dict[str, Any]:
        if not body_bytes:
            return {}
        try:
            doc = json.loads(body_bytes.decode("utf-8", "replace"))
            return doc if isinstance(doc, dict) else {}
        except Exception:
            return {}


def get_bridge(comfy_root: str = "", data_dir: Path | str | None = None) -> AnimaWardrobeBridge:
    global _BRIDGE_SINGLETON
    with _LOCK:
        if _BRIDGE_SINGLETON is None:
            _BRIDGE_SINGLETON = AnimaWardrobeBridge(comfy_root=comfy_root, data_dir=data_dir)
        else:
            _BRIDGE_SINGLETON.configure(comfy_root=comfy_root, data_dir=data_dir)
        return _BRIDGE_SINGLETON
