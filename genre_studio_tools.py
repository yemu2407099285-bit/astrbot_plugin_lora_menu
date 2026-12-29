"""QQ Bot tool helpers bridging AstrBot events to Prompt Craft Hub's Probe & Genre Card endpoints."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import os
import re
import urllib.parse
from pathlib import Path
from typing import Any


def _normalize_gid(raw: str) -> str:
    s = (raw or "").strip().upper()
    if not s:
        return ""
    m = re.fullmatch(r"G-?(\d+)", s)
    if m:
        return f"G-{int(m.group(1)):02d}"
    if s.isdigit():
        return f"G-{int(s):02d}"
    return (raw or "").strip()


async def _dispatch_hub(
    hub: Any,
    method: str,
    target: str,
    payload: dict[str, Any] | None = None,
    context: Any = None,
) -> tuple[int, dict[str, Any]]:
    raw_body = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else None
    )
    status, _ct, raw = await hub.handle_proxy_request(
        method, target, raw_body, context=context
    )
    try:
        data = json.loads((raw or b"{}").decode("utf-8", "replace"))
    except Exception:
        data = {"ok": False, "error": f"非 JSON 响应 (HTTP {status})"}
    if not isinstance(data, dict):
        data = {"ok": False, "error": f"响应格式异常 (HTTP {status})"}
    return status, data


_IMAGE_LIMIT = 15 * 1024**2


async def _read_image_ref_bytes(ref: str, *, hub: Any, attachment: bool = False) -> bytes | None:
    """显式参数只能提供公网图片或图片数据，本地文件只接受消息附件。"""
    s = (ref or "").strip()
    if not s:
        return None

    def _read():
        if s.startswith("base64://"):
            encoded = s[len("base64://"):]
            if len(encoded) > 4 * ((_IMAGE_LIMIT + 2) // 3):
                raise ValueError("图片超过 15 MB")
            data = base64.b64decode(encoded, validate=True)
        elif s.lower().startswith(("http://", "https://")):
            return hub._public_image(urllib.parse.urlsplit(s), limit=_IMAGE_LIMIT)[1]
        elif attachment:
            path = s
            if s.startswith("file:///"):
                path = urllib.parse.unquote(s[len("file://"):])
                if os.name == "nt":
                    path = path.lstrip("/")
            file = Path(path)
            if not file.is_file():
                return None
            with file.open("rb") as stream:
                data = stream.read(_IMAGE_LIMIT + 1)
        else:
            raise ValueError("不支持本地图片路径，请发送或引用图片")
        if len(data) > _IMAGE_LIMIT:
            raise ValueError("图片超过 15 MB")
        hub._verify_image(data)
        return data

    return await asyncio.to_thread(_read)


async def _image_comp_to_bytes(comp: Any, hub: Any) -> bytes | None:
    conv = getattr(comp, "convert_to_file_path", None)
    if callable(conv):
        try:
            fp = await conv()
            if fp:
                got = await _read_image_ref_bytes(str(fp), hub=hub, attachment=True)
                if got:
                    return got
        except Exception:
            pass
    for attr in ("file", "path", "url"):
        val = str(getattr(comp, attr, "") or "").strip()
        if val:
            try:
                got = await _read_image_ref_bytes(val, hub=hub, attachment=attr != "url")
                if got:
                    return got
            except Exception:
                continue
    return None


async def collect_event_images_b64(
    event: Any,
    explicit_refs: list[str] | None = None,
    limit: int = 2,
    *, hub: Any,
) -> list[str]:
    """Collect image bytes as base64 strings, prioritizing explicit refs, quoted images, then message images."""
    out: list[str] = []
    seen_sha1: set[str] = set()

    def _add_bytes(raw: bytes | None) -> None:
        if not raw or len(out) >= limit:
            return
        digest = hashlib.sha1(raw).hexdigest()
        if digest in seen_sha1:
            return
        seen_sha1.add(digest)
        out.append(base64.b64encode(raw).decode("ascii"))

    for ref in explicit_refs or []:
        if (ref or "").strip():
            try:
                _add_bytes(await _read_image_ref_bytes(ref, hub=hub))
            except Exception:
                return []
            if len(out) >= limit:
                return out

    chain = getattr(getattr(event, "message_obj", None), "message", None) or []
    # Quoted images first so [原图(引用), 生成图(本轮发送)] naturally maps to [图1, 图2]
    for comp in chain:
        if type(comp).__name__ == "Reply":
            for sub in getattr(comp, "chain", None) or []:
                if type(sub).__name__ == "Image":
                    _add_bytes(await _image_comp_to_bytes(sub, hub))
                    if len(out) >= limit:
                        return out

    for comp in chain:
        if type(comp).__name__ == "Image":
            _add_bytes(await _image_comp_to_bytes(comp, hub))
            if len(out) >= limit:
                return out

    return out


def extract_top_palette(hex_grid: Any, count: int = 6) -> list[str]:
    """Match frontend extractTopPalette(hexGrid, count) with 48-RGB distance diversity."""
    flat: list[str] = []
    if isinstance(hex_grid, list):
        for row in hex_grid:
            if isinstance(row, list):
                for cell in row:
                    if isinstance(cell, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", cell.strip()):
                        flat.append(cell.strip().upper())
            elif isinstance(row, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", row.strip()):
                flat.append(row.strip().upper())
    if not flat:
        return []

    counts: dict[str, int] = {}
    for hx in flat:
        counts[hx] = counts.get(hx, 0) + 1
    ordered = [k for k, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]

    def _rgb(h: str) -> tuple[int, int, int]:
        n = int(h[1:], 16)
        return (n >> 16) & 255, (n >> 8) & 255, n & 255

    picked: list[str] = []
    for hx in ordered:
        r, g, b = _rgb(hx)
        if all(math.dist((r, g, b), _rgb(p)) >= 48.0 for p in picked):
            picked.append(hx)
        if len(picked) >= count:
            break
    return picked or ordered[:count]


def _extract_metrics_from_body(body: str) -> dict[str, str]:
    m: dict[str, str] = {}
    sz_m = re.search(r"样本[：:\s]*([^,，)\n]+)", body or "")
    if sz_m and sz_m.group(1).strip():
        m["size"] = sz_m.group(1).strip()
    for k in ("mean", "dark", "mid", "bright", "nw", "p1", "p99", "sat", "lit", "shadow", "flat"):
        km = re.search(rf"`{k}`\s*:\s*`([^`]+)`", body or "")
        if km and km.group(1).strip() != "—":
            m[k] = km.group(1).strip()
    return m


def parse_genre_card_fields(card: dict[str, Any]) -> dict[str, Any]:
    """Extract editable fields from a parsed genre card dict (mirrors editGenreCard in frontend)."""
    body = str(card.get("body") or "")

    def _sec(pat: str) -> str:
        m = re.search(pat, body)
        return m.group(1).strip() if m else ""

    raw_feat = _sec(r"###\s*识别特征[^\n]*\n([\s\S]*?)(?=\n###\s|$)")
    feat_lines = [
        ln for ln in raw_feat.splitlines() if not re.search(r"\*\*(?:主体人数|版式锁框)\*\*", ln)
    ]
    lay_raw = _sec(r"###\s*视觉骨架[^\n]*\n([\s\S]*?)(?=\n###\s|$)")
    lay_lines = [
        ln for ln in lay_raw.splitlines()
        if ln.strip().startswith("|") and "---" not in ln and "占画面" not in ln
    ]
    pal_m = re.search(r"\*\*实测主色板\*\*[：:]\s*(.*)", body)
    palette = [x.strip() for x in (pal_m.group(1) if pal_m else "").split(",") if x.strip()]
    pit_raw = _sec(r"###\s*失败模式[^\n]*\n([\s\S]*?)(?=\n###\s|$)")
    pit_lines = [
        ln for ln in pit_raw.splitlines()
        if ln.strip().startswith("|") and "---" not in ln and "写错了会怎样" not in ln
    ]
    return {
        "id": str(card.get("id") or ""),
        "title": str(card.get("title") or ""),
        "evidence": str(card.get("evidence") or "单样本观察"),
        "feature": "\n".join(feat_lines).strip(),
        "layers_md": "\n".join(lay_lines).strip(),
        "palette": palette,
        "key_points": _sec(r"###\s*写法要点[^\n]*\n([\s\S]*?)(?=\n###\s|$)"),
        "pitfalls": "\n".join(pit_lines).strip(),
        "english_style": _sec(r"###\s*英文出图骨架[^\n]*\n([\s\S]*?)(?=\n###\s|$)"),
        "subject_count": card.get("subject_count"),
        "is_poster_layout": card.get("lock_stage"),
        "metrics": _extract_metrics_from_body(body),
    }


def _find_genre_card(genres: list[dict[str, Any]], query: str) -> dict[str, Any] | None:
    q = (query or "").strip()
    if not q:
        return None
    norm = _normalize_gid(q)
    for g in genres:
        if str(g.get("id") or "").upper() == norm:
            return g
    ql = q.lower()
    for g in genres:
        if ql in str(g.get("title") or "").lower():
            return g
    return None


def _safe_float(v: Any, default: float) -> float:
    if v is None or isinstance(v, bool):
        return default
    try:
        n = float(str(v).strip().rstrip("%"))
        return n if math.isfinite(n) else default
    except Exception:
        return default


def _build_probe_fallback_fields(probe_data: dict[str, Any]) -> dict[str, Any]:
    m = probe_data.get("metrics") or {}
    def pct(v: Any) -> str:
        n = _safe_float(v, float("nan"))
        return f"{n * 100:.1f}%" if math.isfinite(n) else "—"
    mean_v = _safe_float(m.get("mean"), 0.5)
    tone = "高调清透" if mean_v >= 0.60 else ("低调暗调" if mean_v <= 0.38 else "中调均衡")
    p1_v = _safe_float(m.get("p1"), 0.0)
    dark_note = (
        f"全图无纯黑（最暗 p1={m.get('p1')}，暗部占 {pct(m.get('dark'))}）"
        if p1_v >= 0.13
        else f"保留深黑锚点（p1={m.get('p1')}，暗部占 {pct(m.get('dark'))}）"
    )
    lit_raw = m.get("lit")
    shadow_raw = m.get("shadow")
    lit_f = _safe_float(lit_raw, float("nan"))
    shadow_f = _safe_float(shadow_raw, float("nan"))
    sat_note = (
        f"暗部色彩更浓（shadow {shadow_raw} > lit {lit_raw}）"
        if math.isfinite(lit_f) and math.isfinite(shadow_f) and lit_f < shadow_f
        else f"亮面色彩更鲜明（lit {lit_raw} > shadow {shadow_raw}）"
    )
    flat_v = _safe_float(m.get("flat"), 0.45)
    edge_note = (
        f"大面积柔雾/平涂光晕（flat {flat_v}）"
        if flat_v > 0.55
        else (f"硬光硬边为主（flat {flat_v}）" if flat_v < 0.35 else f"软硬过渡适中（flat {flat_v}）")
    )
    top_pal = extract_top_palette(probe_data.get("hex"), 6)
    mid_f = _safe_float(m.get("mid"), 0.0)
    bright_f = _safe_float(m.get("bright"), 0.0)
    nw_f = _safe_float(m.get("nw"), 0.0)
    p99_f = _safe_float(m.get("p99"), 0.0)
    return {
        "title": f"{tone}题材卡 ({m.get('size') or 'custom'})",
        "feature": f"- {tone}风格，{dark_note}\n- {edge_note}，{sat_note}",
        "layers_md": (
            f"| 底 / 背景 | 大面积基调区（中调 {pct(m.get('mid'))} / 亮部 {pct(m.get('bright'))}） | "
            f"{pct(mid_f + bright_f * 0.6)} |\n"
            f"| 主体层 | 主体受光面与明暗交界（{sat_note}） | 约 30% |\n"
            f"| 暗部 / 高光 | 最暗落点（{pct(m.get('dark'))}）与高光（nw {pct(m.get('nw'))}） | 约 15% |"
        ),
        "palette": top_pal,
        "key_points": f"1. 保持 mean≈{m.get('mean')} 的{tone}定调，{dark_note}。\n2. 主光与层次符合 {edge_note}。",
        "pitfalls": (
            f"| 亮面过曝飘白 | nw={m.get('nw')}, p99={m.get('p99')}，写词需避开 pure white |"
            if nw_f > 0.04 or p99_f >= 0.98
            else f"| 破坏三档比例 | 暗 {pct(m.get('dark'))} / 中 {pct(m.get('mid'))} / 亮 {pct(m.get('bright'))} 失衡 |"
        ),
        "english_style": "",
    }


async def _send_forward_record(
    event: Any,
    sections: list[tuple[str, str]],
) -> bool:
    """Send multi-section full report as a QQ merged-forward chat record (Nodes)."""
    if event is None:
        return False
    plat = ""
    try:
        plat = str(event.get_platform_name() or "")
    except Exception:
        plat = ""
    if plat != "aiocqhttp" or not callable(getattr(event, "send", None)):
        return False
    try:
        from astrbot.api.message_components import Node, Nodes, Plain
        from astrbot.core.message.message_event_result import MessageChain
    except Exception:
        return False

    self_id = "10000"
    try:
        self_id = str(event.get_self_id() or "").strip() or "10000"
    except Exception:
        self_id = "10000"

    nodes = [
        Node(uin=self_id, name=label, content=[Plain(body.strip())])
        for label, body in sections
        if isinstance(body, str) and body.strip()
    ]
    if not nodes:
        return False
    try:
        await event.send(MessageChain([Nodes(nodes)]))
        return True
    except Exception:
        return False


def _format_metrics_block(metrics: dict[str, Any], top_pal: list[str], grid: Any = None) -> str:
    keys = ("size", "mean", "dark", "mid", "bright", "nw", "p1", "p99", "sat", "lit", "shadow", "flat")
    parts = [f"{k}={metrics[k]}" for k in keys if metrics.get(k) not in (None, "")]
    lines = ["【probe.py 实测数值】", " | ".join(parts) if parts else "（无数值）"]
    if top_pal:
        lines.append(f"【候选主色板】{', '.join(top_pal)}")
    if isinstance(grid, list) and grid:
        grid_lines = []
        for row in grid[:6]:
            if isinstance(row, list):
                grid_lines.append("[" + ", ".join(f"{float(v):.2f}" for v in row) + "]")
        if grid_lines:
            lines.append("【6×6 明度网格（上到下、左到右）】\n" + "\n".join(grid_lines))
    return "\n".join(lines)


async def run_genre_list(hub: Any, card_id: str = "", event: Any = None) -> str:
    _, state = await _dispatch_hub(hub, "GET", "/api/prompt-craft/state")
    genres = state.get("genres") or []
    if not genres:
        return "目前 genres.md 里还没有任何题材卡。"
    if (card_id or "").strip():
        card = _find_genre_card(genres, card_id)
        if not card:
            ids = ", ".join(f"{g.get('id')}({str(g.get('title') or '')[:18]})" for g in genres)
            return f"没找到题材卡「{card_id}」。现有：{ids}"
        fields = parse_genre_card_fields(card)
        body = str(card.get("body") or "").strip()
        en_style = str(fields.get("english_style") or card.get("prompt_en") or "").strip()
        detail_no_en = re.sub(r"\n*###\s*英文出图骨架[\s\S]*$", "", body).strip()
        sections = [(f"📖 {card.get('id')} {card.get('title')}", detail_no_en or body)]
        if en_style:
            sections.append(("🧩 英文出图骨架（可直接复制）", en_style))
        forward_sent = await _send_forward_record(event, sections)
        payload = {
            "id": card.get("id"),
            "title": card.get("title"),
            "evidence": card.get("evidence"),
            "subject_count": card.get("subject_count"),
            "is_poster_layout": card.get("lock_stage"),
            "palette": card.get("palette"),
            "forward_sent": forward_sent,
        }
        if forward_sent:
            payload["note"] = "完整题材卡详情与英文骨架已用 QQ 聊天记录发出，简短回复即可，不必重复全文。"
        else:
            payload["english_style"] = card.get("prompt_en")
            payload["body"] = card.get("body")
        return json.dumps(payload, ensure_ascii=False)
    items = [
        {
            "id": g.get("id"),
            "title": g.get("title"),
            "evidence": g.get("evidence"),
            "subject_count": g.get("subject_count"),
            "is_poster_layout": bool(g.get("lock_stage")),
            "palette": (g.get("palette") or [])[:6],
        }
        for g in genres
    ]
    lines = [
        f"· {it['id']} | {it['title']}（{it['evidence'] or '未标'}，{it['subject_count']}人，{'锁框' if it['is_poster_layout'] else '开放'}）"
        + (f"\n  色板: {', '.join(it['palette'])}" if it["palette"] else "")
        for it in items
    ]
    forward_sent = await _send_forward_record(
        event,
        [(f"📚 个人题材卡目录（共 {len(items)} 张）", "\n".join(lines))],
    )
    out: dict[str, Any] = {"count": len(items), "genres": items, "forward_sent": forward_sent}
    if forward_sent:
        out["note"] = "题材卡目录已用 QQ 聊天记录发出，只需简短提示即可。"
    return json.dumps(out, ensure_ascii=False)


async def run_genre_probe_and_save(
    hub: Any,
    context: Any,
    event: Any,
    *,
    save: bool = True,
    target_id: str = "",
    title: str = "",
    allow_duplicate: bool = False,
    evidence: str = "",
    image_ref: str = "",
    can_write: bool = True,
) -> str:
    if save and not can_write:
        return "仅主人/管理员可将测图结果写入 genres.md（如需只读测图，请设 save=false）。"

    imgs = await collect_event_images_b64(event, [image_ref] if image_ref else None, limit=1, hub=hub)
    if not imgs:
        return "没有拿到图片。请在发送或引用一条带图片的消息后再让我测图。"
    b64 = imgs[0]

    st_p, probe_res = await _dispatch_hub(hub, "POST", "/api/prompt-craft/probe", {"data_b64": b64})
    if st_p != 200 or not probe_res.get("ok"):
        return f"probe.py 测图失败：{probe_res.get('error') or probe_res}"

    metrics = probe_res.get("metrics") or {}
    grid = probe_res.get("grid") or []
    top_pal = extract_top_palette(probe_res.get("hex"), 6)

    st_a, analyze_res = await _dispatch_hub(
        hub,
        "POST",
        "/api/prompt-craft/genre-analyze",
        {
            "data_b64": b64,
            "metrics": metrics,
            "palette": top_pal,
            "grid": grid,
        },
        context=context,
    )

    ai_ok = st_a == 200 and bool(analyze_res.get("ok")) and isinstance(analyze_res.get("analysis"), dict)
    if not ai_ok:
        fallback = _build_probe_fallback_fields(probe_res)
        err_msg = analyze_res.get("error") or "视觉解析失败，未自动写入 genres.md，请确认当前模型支持看图。"
        fb_report = (
            f"⚠️ AI 视觉解析未成功：{err_msg}\n\n"
            + _format_metrics_block(metrics, top_pal, grid)
            + f"\n\n【自动推断特征】\n{fallback['feature']}"
            + f"\n\n【层次占位】\n{fallback['layers_md']}"
            + f"\n\n【写法要点】\n{fallback['key_points']}"
        )
        forward_sent = await _send_forward_record(
            event,
            [("📊 probe.py 数值体检（视觉解析失败回退）", fb_report)],
        )
        return json.dumps({
            "ok": False,
            "probe_ok": True,
            "ai_vision_ok": False,
            "saved": False,
            "forward_sent": forward_sent,
            "error": err_msg,
            "metrics": metrics,
            "top_palette": top_pal,
            "probe_fallback": fallback,
        }, ensure_ascii=False)

    doc = analyze_res["analysis"]
    norm_tid = _normalize_gid(target_id)
    if norm_tid == "G-01":
        return "G-01 是内置基准卡，不能覆盖更新；请留空 target_id 新建一张卡（G-02 及以后），或指定其它 G-XX。"

    feature_str = "\n".join(
        "- " + re.sub(r"^[-*]\s*", "", str(x))
        for x in (doc.get("feature") or [])
        if str(x).strip()
    )
    layers_str = "\n".join(
        f"| {row.get('layer') or '层'} | {row.get('content') or ''} | {row.get('pct') or '—'} |"
        for row in (doc.get("layers") or [])
        if isinstance(row, dict)
    )
    palette_list = [str(x).strip() for x in (doc.get("palette_notes") or []) if str(x).strip()] or top_pal
    key_points_str = "\n".join(str(x).strip() for x in (doc.get("key_points") or []) if str(x).strip())
    pitfalls_str = "\n".join(
        f"| {str(row.get('symptom') or '').replace('|', '／')} | {str(row.get('reason') or '').replace('|', '／')} |"
        for row in (doc.get("pitfalls") or [])
        if isinstance(row, dict) and (row.get("symptom") or row.get("reason"))
    )

    save_payload: dict[str, Any] = {
        "id": norm_tid,
        "title": (title or "").strip() or str(doc.get("title") or "").strip(),
        "evidence": (evidence or "").strip() or "单样本观察",
        "feature": feature_str,
        "layers_md": layers_str,
        "palette": palette_list,
        "key_points": key_points_str,
        "pitfalls": pitfalls_str,
        "english_style": str(doc.get("english_style") or "").strip(),
        "subject_count": doc.get("subject_count"),
        "is_poster_layout": doc.get("is_poster_layout"),
        "allow_duplicate": bool(allow_duplicate),
        "metrics": metrics,
    }

    result_obj: dict[str, Any] = {
        "ok": True,
        "probe_ok": True,
        "ai_vision_ok": True,
        "provider": analyze_res.get("provider"),
        "metrics": metrics,
        "top_palette": top_pal,
        "title": save_payload["title"],
        "subject_count": save_payload["subject_count"],
        "is_poster_layout": save_payload["is_poster_layout"],
        "saved": False,
        "forward_sent": False,
    }

    status_banner = "仅测图分析（未保存 genres.md）"
    if save:
        st_s, save_res = await _dispatch_hub(hub, "POST", "/api/prompt-craft/genre-save", save_payload)
        if save_res.get("ok"):
            result_obj["saved"] = True
            result_obj["id"] = save_res.get("id")
            result_obj["action"] = "已覆盖更新" if norm_tid else "已新建并写入 genres.md"
            status_banner = f"{result_obj['action']}：{result_obj['id']}"
        elif save_res.get("duplicate_id"):
            result_obj["saved"] = False
            result_obj["duplicate_id"] = save_res.get("duplicate_id")
            result_obj["duplicate_title"] = save_res.get("duplicate_title")
            result_obj["save_notice"] = save_res.get("error")
            status_banner = f"⚠️ 未写入：与 {result_obj['duplicate_id']} 高度相似，等待确认覆盖或强制新建"
        else:
            result_obj["ok"] = False
            result_obj["error"] = save_res.get("error") or f"写入 genres.md 失败 (HTTP {st_s})"
            status_banner = f"⚠️ 写入失败：{result_obj['error']}"

    sc_disp = save_payload.get("subject_count")
    sc_txt = f"{sc_disp}人" if sc_disp is not None else "未知"
    poster_txt = "是（锁框）" if save_payload.get("is_poster_layout") else "否（开放）"
    sec1 = (
        f"📌 题材：{save_payload['title']}\n"
        f"📂 状态：{status_banner}\n"
        f"👤 主体人数：{sc_txt} | 版式锁框：{poster_txt} | 解析模型：{analyze_res.get('provider') or '视觉模型'}\n\n"
        + _format_metrics_block(metrics, palette_list, grid)
        + f"\n\n【识别特征】\n{feature_str or '（无）'}"
        + f"\n\n【视觉骨架】\n| 层 | 内容 | 占画面 |\n|---|---|---|\n{layers_str or '| — | — | — |'}"
    )
    sec2 = (
        f"【写法要点】\n{key_points_str or '（无）'}"
        + f"\n\n【失败模式】\n| 写错了会怎样 | 原因 |\n|---|---|\n{pitfalls_str or '| — | — |'}"
    )
    sections: list[tuple[str, str]] = [
        ("📊 测图体检与识别特征", sec1),
        ("✍️ 写法要点与失败模式", sec2),
    ]
    if save_payload["english_style"]:
        sections.append(("🧩 英文出图骨架（可直接复制）", save_payload["english_style"]))

    forward_sent = await _send_forward_record(event, sections)
    result_obj["forward_sent"] = forward_sent
    if forward_sent:
        result_obj["note"] = "完整测图报告、骨架表与英文出图骨架已通过 QQ 聊天记录发出，回复只需简短确认一句即可，不要重复全文。"
    else:
        result_obj["feature"] = doc.get("feature") or []
        result_obj["layers"] = doc.get("layers") or []
        result_obj["key_points"] = doc.get("key_points") or []
        result_obj["pitfalls"] = doc.get("pitfalls") or []
        result_obj["english_style"] = save_payload["english_style"]
    return json.dumps(result_obj, ensure_ascii=False)


async def run_genre_diff_fix(
    hub: Any,
    context: Any,
    event: Any,
    *,
    target_id: str = "",
    user_hint: str = "",
    save: bool = True,
    orig_ref: str = "",
    gen_ref: str = "",
    can_write: bool = True,
) -> str:
    if save and target_id and not can_write:
        return "仅主人/管理员可修改并写入 genres.md（如需只做对比诊断，请设 save=false）。"

    explicit = [r for r in (orig_ref, gen_ref) if (r or "").strip()]
    imgs = await collect_event_images_b64(event, explicit or None, limit=2, hub=hub)
    if len(imgs) < 2:
        if len(imgs) == 1 and len(explicit) >= 2:
            return "检测到提供的两张图片内容完全相同，请分别提供 1 张原图参考和 1 张不同的生成图再做对比。"
        return "双图对比需要 2 张不同的图片（图1=原图参考，图2=当前生成的图）。请同时发送两张不同图片，或引用原图并在消息里附上生成图。"
    orig_b64, gen_b64 = imgs[0], imgs[1]

    card_fields: dict[str, Any] | None = None
    norm_tid = _normalize_gid(target_id)
    if (target_id or "").strip():
        _, state = await _dispatch_hub(hub, "GET", "/api/prompt-craft/state")
        card = _find_genre_card(state.get("genres") or [], target_id)
        if not card:
            return f"没找到要修正的题材卡「{target_id}」，可以先调 genre_list 查看现有题材卡编号。"
        card_fields = parse_genre_card_fields(card)
        norm_tid = card_fields["id"]

    st_d, diff_res = await _dispatch_hub(
        hub,
        "POST",
        "/api/prompt-craft/genre-diff-fix",
        {
            "orig_b64": orig_b64,
            "gen_b64": gen_b64,
            "current_title": (card_fields or {}).get("title") or "",
            "current_en": (card_fields or {}).get("english_style") or "",
            "current_pitfalls": (card_fields or {}).get("pitfalls") or "",
            "user_hint": (user_hint or "").strip(),
        },
        context=context,
    )
    if st_d != 200 or not diff_res.get("ok"):
        return f"双图对比修卡失败：{diff_res.get('error') or diff_res}"

    r = diff_res.get("result") or {}
    out: dict[str, Any] = {
        "ok": True,
        "provider": diff_res.get("provider"),
        "target_id": norm_tid or None,
        "summary_cn": r.get("summary_cn"),
        "subject_count": r.get("subject_count"),
        "saved": False,
        "forward_sent": False,
    }

    diff_status = "未写入（仅对比诊断）"
    if save and card_fields:
        if norm_tid == "G-01":
            out["save_notice"] = "G-01 是内置基准卡，未覆盖原文件，仅返回对比修正结果。"
            diff_status = out["save_notice"]
        else:
            cur_pit = card_fields.get("pitfalls") or ""
            add_rows: list[str] = []
            for x in r.get("pitfalls_add") or []:
                sym = str(x.get("symptom") or "").replace("|", "／").strip()
                rsn = str(x.get("reason") or "").replace("|", "／").strip()
                if sym and sym not in cur_pit:
                    add_rows.append(f"| {sym} | {rsn} |")
            merged_pit = "\n".join(p for p in (cur_pit, "\n".join(add_rows)) if p).strip()

            save_payload: dict[str, Any] = {
                "id": norm_tid,
                "title": card_fields["title"],
                "evidence": card_fields["evidence"],
                "feature": card_fields["feature"],
                "layers_md": card_fields["layers_md"],
                "palette": card_fields["palette"],
                "key_points": card_fields["key_points"],
                "pitfalls": merged_pit,
                "english_style": r.get("fixed_english_style") or card_fields["english_style"],
                "subject_count": r.get("subject_count") if r.get("subject_count") is not None else card_fields["subject_count"],
                "is_poster_layout": card_fields["is_poster_layout"],
                "allow_duplicate": True,
                "metrics": card_fields["metrics"],
            }
            _, save_res = await _dispatch_hub(hub, "POST", "/api/prompt-craft/genre-save", save_payload)
            if save_res.get("ok"):
                out["saved"] = True
                out["id"] = save_res.get("id")
                diff_status = f"已更新写入 {out['id']}"
            else:
                out["save_error"] = save_res.get("error") or "写回 genres.md 失败"
                diff_status = f"⚠️ {out['save_error']}"

    pts_txt = "\n".join(f"- {p}" for p in (r.get("diff_points") or [])) or "（无）"
    pit_add_txt = "\n".join(
        f"| {str(x.get('symptom') or '').replace('|', '／')} | {str(x.get('reason') or '').replace('|', '／')} |"
        for x in (r.get("pitfalls_add") or [])
        if isinstance(x, dict)
    )
    diff_sec1 = (
        f"📌 目标卡：{norm_tid or '未指定'}\n"
        f"📂 状态：{diff_status} | 模型：{diff_res.get('provider') or '视觉模型'}\n"
        f"📝 总结：{r.get('summary_cn') or '（无）'}\n\n"
        f"【差距清单】\n{pts_txt}"
        + (f"\n\n【新增失败模式】\n| 症状 | 原因与改法 |\n|---|---|\n{pit_add_txt}" if pit_add_txt else "")
    )
    sections: list[tuple[str, str]] = [("🔍 双图对比诊断", diff_sec1)]
    if r.get("fixed_english_style"):
        sections.append(("🧩 修正后英文出图骨架（可直接复制）", str(r["fixed_english_style"])))

    forward_sent = await _send_forward_record(event, sections)
    out["forward_sent"] = forward_sent
    if forward_sent:
        out["note"] = "完整对比诊断与修正后英文骨架已通过 QQ 聊天记录发出，回复只需简短说明一句即可。"
    else:
        out["diff_points"] = r.get("diff_points") or []
        out["pitfalls_add"] = r.get("pitfalls_add") or []
        out["fixed_english_style"] = r.get("fixed_english_style")
    return json.dumps(out, ensure_ascii=False)


async def run_genre_delete(hub: Any, card_id: str, *, can_write: bool = True) -> str:
    if not can_write:
        return "仅主人/管理员可删除题材卡。"
    gid = _normalize_gid(card_id)
    if not re.fullmatch(r"G-\d+", gid):
        return f"题材卡编号无效：{card_id}（请传如 G-02、G-03）"
    _, res = await _dispatch_hub(hub, "POST", "/api/prompt-craft/genre-delete", {"id": gid})
    if not res.get("ok"):
        return f"删除失败：{res.get('error') or res}"
    return f"已删除题材卡 {gid}（已同步更新 genres.md）。"
