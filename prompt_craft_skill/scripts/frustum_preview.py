#!/usr/bin/env python3
"""Headless Frustum 3D visual pre-visualization & exact MOSS BBox compiler.

Single-scene usage:
  python3 scripts/frustum_preview.py --spec scene.json --out preview.png [--out-json layout.json]
                                     [--width 1280 --height 896 --mode standard]
                                     [--modes standard,depth,lineart] [--html path/to/frustum_3d_moss.html]

Batch usage (single Chromium session for multiple specs):
  python3 scripts/frustum_preview.py --batch shot1.json shot2.json --out-dir out_dir/
                                     [--modes standard,depth] [--write-json]
"""
import argparse
import base64
import io
import json
import math
import re
import shutil
import hashlib
import sys
sys.dont_write_bytecode = True
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple


VALID_MODES = ("standard", "depth", "lineart", "normal")

POSE_PRESETS: Dict[str, dict] = {
    "standing_relaxed": {
        "desc": "自然重心微倾站立（不僵硬）",
        "joints": {
            "torsoRoll": 8, "headRoll": -6, "headYaw": 12,
            "lArmPitch": 8, "lArmSpread": 14, "lElbow": -36,
            "rArmPitch": -10, "rArmSpread": 8, "rElbow": -24,
            "lLegPitch": -8, "lLegSpread": 12, "lKnee": 14, "rLegSpread": 6,
        },
    },
    "leaning_back": {
        "desc": "后仰斜靠（窗台/栏杆/墙面松弛感）",
        "joints": {
            "torsoPitch": -14, "torsoRoll": -6, "headPitch": 8, "headYaw": -10,
            "lArmPitch": 24, "lArmSpread": 16, "lElbow": -12,
            "rArmPitch": -18, "rArmSpread": 10, "rElbow": -42,
            "lLegPitch": -14, "lLegSpread": 10, "lKnee": 18,
            "rLegPitch": 10, "rLegSpread": 8,
        },
    },
    "seated_floor": {
        "desc": "侧撑地斜坐（地板/台阶日常感）",
        "hipDropOverride": -0.84,
        "joints": {
            "torsoPitch": -8, "torsoRoll": -12, "headRoll": 10, "headPitch": 4,
            "lArmPitch": 18, "lArmSpread": 24, "lElbow": -6,
            "rArmPitch": -14, "rArmSpread": 12, "rElbow": -48, "rElbowSwing": -14,
            "lLegPitch": -86, "lLegSpread": 26, "lLegTwist": -46, "lKnee": 112,
            "rLegPitch": -84, "rLegSpread": 32, "rLegTwist": 44, "rKnee": 108,
        },
    },
    "crouching_low": {
        "desc": "低姿蹲伏/单膝半蹲（仰拍/近景压迫或日常捡物）",
        "hipDropOverride": -0.51,
        "joints": {
            "torsoPitch": 26, "headPitch": -18,
            "lArmPitch": -42, "lArmSpread": 12, "lElbow": -68,
            "rArmPitch": -34, "rArmSpread": 16, "rElbow": -52,
            "lLegPitch": -102, "lLegSpread": 18, "lKnee": 112,
            "rLegPitch": 28, "rLegSpread": 14, "rKnee": 106,
        },
    },
    "reaching_camera": {
        "desc": "前倾伸手向镜头（强前景透视/互动感）",
        "joints": {
            "torsoPitch": 22, "torsoYaw": -20, "headYaw": 18, "headPitch": -14,
            "lArmPitch": 16, "lArmSpread": 24, "lElbow": -48,
            "rArmPitch": -94, "rArmSpread": 8, "rElbow": -10,
            "lLegPitch": -14, "lLegSpread": 12, "lKnee": 16,
            "rLegPitch": 12, "rLegSpread": 12,
        },
    },
    "profile_stand": {
        "desc": "正侧身自然站立（适合街拍/荷塘/路边侧影反推）",
        "joints": {
            "torsoPitch": 0, "torsoYaw": 0, "torsoRoll": 0,
            "headPitch": 0, "headYaw": 0, "headRoll": 0,
            "lArmPitch": 8, "lArmSpread": 6, "lElbow": -12,
            "rArmPitch": -6, "rArmSpread": 6, "rElbow": -10,
            "lLegPitch": 4, "lKnee": 4, "rLegPitch": -4, "rKnee": 4,
        },
    },
    "squat_deep": {
        "desc": "双脚平踏深蹲（适合路边蹲身照料雪人/小动物反推）",
        "hipDropOverride": -0.47,
        "joints": {
            "torsoPitch": 24, "torsoYaw": 0, "torsoRoll": 0,
            "headPitch": -12, "headYaw": 0,
            "lArmPitch": -48, "lArmSpread": 14, "lElbow": -42,
            "rArmPitch": -48, "rArmSpread": 14, "rElbow": -42,
            "lLegPitch": -118, "lLegSpread": 18, "lKnee": 128, "lAnklePitch": -10,
            "rLegPitch": -118, "rLegSpread": 18, "rKnee": 128, "rAnklePitch": -10,
        },
    },
    "seated_sled": {
        "desc": "前伸腿坐雪橇/坐地抱膝",
        "hipDropOverride": -0.78,
        "joints": {
            "torsoPitch": 10, "torsoYaw": 0, "torsoRoll": 0,
            "headPitch": -4, "headYaw": 0,
            "lArmPitch": -55, "lArmSpread": 12, "lElbow": -50,
            "rArmPitch": -55, "rArmSpread": 12, "rElbow": -50,
            "lLegPitch": -96, "lLegSpread": 8, "lKnee": 68,
            "rLegPitch": -96, "rLegSpread": 8, "rKnee": 68,
        },
    },
    "lying_supine": {
        "desc": "仰卧平躺（适合高空俯拍雪原/草地躺姿）",
        "root_rot": {"rotX": -90},
        "hipDropOverride": -0.92,
        "joints": {
            "torsoPitch": 0, "headPitch": 0,
            "lArmPitch": -15, "lArmSpread": 38, "lElbow": -14,
            "rArmPitch": -15, "rArmSpread": 38, "rElbow": -14,
            "lLegPitch": 4, "lLegSpread": 8, "lKnee": 8,
            "rLegPitch": 4, "rLegSpread": 8, "rKnee": 8,
        },
    },
    "handstand": {
        "desc": "倒立/倒栽（头在下脚在上）",
        "root_rot": {"rotZ": 180},
        "inverted": True,
        "hipDropOverride": 0.24,
        "joints": {
            "torsoPitch": 0, "headPitch": 0,
            "lArmPitch": -165, "lArmSpread": 10, "lElbow": -6,
            "rArmPitch": -165, "rArmSpread": 10, "rElbow": -6,
            "lLegPitch": 6, "lLegSpread": 12, "lKnee": 10,
            "rLegPitch": -6, "rLegSpread": 12, "rKnee": 10,
        },
    },
    "selfie_fg": {
        "desc": "前景持机自拍（单手前伸+另一手比耶）",
        "joints": {
            "torsoPitch": 8, "torsoYaw": 14, "torsoRoll": -6,
            "headPitch": -6, "headYaw": -12, "headRoll": 8,
            "lArmPitch": -85, "lArmSpread": 18, "lElbow": -28, "lHandPose": "grip",
            "rArmPitch": -42, "rArmSpread": 22, "rElbow": -95, "rHandPose": "peace",
            "lLegPitch": 4, "lKnee": 6, "rLegPitch": -4, "rKnee": 6,
        },
    },
    "holding_overhead": {
        "desc": "单手抬起扶头顶伞/荷叶+另一手自然下垂",
        "joints": {
            "torsoPitch": -4, "torsoYaw": 0, "torsoRoll": 0,
            "headPitch": -28, "headYaw": 0, "headRoll": 0,
            "rArmPitch": -138, "rArmSpread": 18, "rElbow": -72, "rHandPose": "grip",
            "lArmPitch": 14, "lArmSpread": 10, "lElbow": -10, "lHandPose": "relaxed",
            "lLegPitch": 4, "lKnee": 4, "rLegPitch": -4, "rKnee": 4,
        },
    },
    "perched_drinking": {
        "pose": "stand",
        "hipDropOverride": -0.31,
        "joints": {
            "pelvisPitch": -6,
            "pelvisRoll": 4,
            "torsoPitch": -8,
            "torsoRoll": -5,
            "torsoYaw": -6,
            "headPitch": -28,
            "headRoll": 8,
            "headYaw": -6,
            "rArmPitch": -48,
            "rArmSpread": 36,
            "rArmTwist": -16,
            "rElbow": -96,
            "rElbowSwing": -18,
            "rWristPitch": -12,
            "rHandPose": "grip",
            "lArmPitch": -6,
            "lArmSpread": 10,
            "lArmTwist": 14,
            "lElbow": -26,
            "lWristPitch": 22,
            "lHandPose": "relaxed",
            "lLegPitch": -78,
            "lLegSpread": 8,
            "lKnee": 96,
            "lAnklePitch": -12,
            "lFootPose": "relaxed",
            "rLegPitch": -88,
            "rLegSpread": 8,
            "rKnee": 82,
            "rAnklePitch": 12,
            "rFootPose": "point",
        },
    },
    "squat_casual": {
        "pose": "stand",
        "hipDropOverride": -0.54,
        "joints": {
            "pelvisPitch": 16,
            "pelvisRoll": 0,
            "torsoPitch": 22,
            "torsoRoll": 3,
            "torsoYaw": 12,
            "headPitch": -28,
            "headRoll": -6,
            "headYaw": 16,
            "lLegPitch": -112,
            "lLegSpread": 14,
            "lLegTwist": -10,
            "lKnee": 112,
            "lAnklePitch": -16,
            "rLegPitch": -110,
            "rLegSpread": 16,
            "rLegTwist": 10,
            "rKnee": 110,
            "rAnklePitch": -16,
            "lArmPitch": -34,
            "lArmSpread": 12,
            "lArmTwist": 14,
            "lElbow": -46,
            "lWristPitch": -10,
            "lHandPose": "relaxed",
            "rArmPitch": -36,
            "rArmSpread": 12,
            "rArmTwist": -14,
            "rElbow": -50,
            "rWristPitch": -10,
            "rHandPose": "relaxed",
        },
    },
    "lying_prone": {
        "desc": "趴卧托腮/地板俯卧（顶拍或贴地低机位）",
        "root_rot": {"rotX": 90},
        "hipDropOverride": -0.84,
        "joints": {
            "torsoPitch": -22, "headPitch": -36, "headRoll": 8,
            "lArmPitch": -74, "lArmSpread": 14, "lElbow": -96, "lElbowSwing": -14,
            "rArmPitch": -74, "rArmSpread": 14, "rElbow": -96, "rElbowSwing": -14,
            "lLegPitch": 12, "lLegSpread": 8, "lKnee": 74,
            "rLegPitch": 10, "rLegSpread": 10, "rKnee": 46,
        },
    },
}

_MIRROR_PAIRS = (
    ("lArmPitch", "rArmPitch"), ("lArmSpread", "rArmSpread"),
    ("lElbow", "rElbow"), ("lElbowSwing", "rElbowSwing"),
    ("lWristPitch", "rWristPitch"), ("lWristYaw", "rWristYaw"), ("lWristRoll", "rWristRoll"),
    ("lHandPose", "rHandPose"),
    ("lLegPitch", "rLegPitch"), ("lLegSpread", "rLegSpread"),
    ("lKnee", "rKnee"), ("lKneeSwing", "rKneeSwing"),
    ("lAnklePitch", "rAnklePitch"), ("lAnkleYaw", "rAnkleYaw"), ("lAnkleRoll", "rAnkleRoll"),
    ("lToePitch", "rToePitch"), ("lFootPose", "rFootPose"),
    ("lArm", "rArm"), ("lLeg", "rLeg"),
)
_MIRROR_SWAP_NEGATE_PAIRS = (("lArmTwist", "rArmTwist"), ("lLegTwist", "rLegTwist"))
_MIRROR_NEGATE_KEYS = ("torsoYaw", "torsoRoll", "headYaw", "headRoll", "pelvisRoll")


def _mirror_joints(joints: dict) -> dict:
    out = dict(joints)
    for lk, rk in _MIRROR_PAIRS:
        lv, rv = joints.get(lk), joints.get(rk)
        if lv is not None:
            out[rk] = lv
        elif rk in out:
            del out[rk]
        if rv is not None:
            out[lk] = rv
        elif lk in out:
            del out[lk]
    for lk, rk in _MIRROR_SWAP_NEGATE_PAIRS:
        lv, rv = joints.get(lk), joints.get(rk)
        if lv is not None:
            out[rk] = -lv
        elif rk in out:
            del out[rk]
        if rv is not None:
            out[lk] = -rv
        elif lk in out:
            del out[lk]
    for k in _MIRROR_NEGATE_KEYS:
        if k in out and isinstance(out[k], (int, float)):
            out[k] = -out[k]
    return out


def _apply_prop_meshes(spec: dict) -> dict:
    """Compile any object declaring `prop_preset` / `prop_dsl` via prop_mesh into a Y-up mesh."""
    objs = spec.get("objects")
    if not isinstance(objs, list):
        return spec

    def _get_prop_fields(o: dict):
        preset = o.get("prop_preset") or o.get("sculta_preset")
        dsl = o.get("prop_dsl") or o.get("sculta")
        return preset, dsl

    if not any(isinstance(o, dict) and any(_get_prop_fields(o)) for o in objs):
        return spec

    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from prop_mesh import compile_prop_mesh
    except Exception as exc:
        print(f"[prop_mesh] unavailable ({exc}); falling back to box primitives.", file=sys.stderr)
        return spec

    out = dict(spec)
    new_objs = []
    for o in objs:
        if not isinstance(o, dict):
            new_objs.append(o)
            continue
        preset, dsl = _get_prop_fields(o)
        if not preset and not dsl:
            new_objs.append(o)
            continue
        no = dict(o)
        target_sz = None
        if any(k in no for k in ("sx", "sy", "sz")):
            target_sz = (
                float(no["sx"]) if no.get("sx") is not None else None,
                float(no["sy"]) if no.get("sy") is not None else None,
                float(no["sz"]) if no.get("sz") is not None else None,
            )
        try:
            mesh = compile_prop_mesh(
                dsl_code=dsl,
                preset=preset,
                default_color=no.get("color") or "#94a3b8",
                target_size=target_sz,
            )
            no["type"] = "mesh"
            no["mesh"] = mesh
            no.setdefault("sx", mesh["size"][0])
            no.setdefault("sy", mesh["size"][1])
            no.setdefault("sz", mesh["size"][2])
            if no.get("y") is None and no.get("stackOn") is None and no.get("on") is None and no.get("snapGround") is None:
                no["snapGround"] = True
        except Exception as exc:
            print(f"[prop_mesh] object '{no.get('name', '?')}' compile failed: {exc}; falling back to box.", file=sys.stderr)
        new_objs.append(no)
    out["objects"] = new_objs
    return out


def _resolve_spatial_constraints(spec: dict) -> dict:
    """Resolve declarative spatial placement (`on`, `beside`, `flush_floor`) with rotation-aware extents."""
    import math as _m
    objs = spec.get("objects")
    if not isinstance(objs, list):
        return spec
    out = dict(spec)
    resolved = [dict(o) if isinstance(o, dict) else o for o in objs]
    by_name = {o.get("name"): o for o in resolved if isinstance(o, dict) and o.get("name")}
    explicit_x = {id(o) for o in resolved if isinstance(o, dict) and o.get("x") is not None}
    explicit_z = {id(o) for o in resolved if isinstance(o, dict) and o.get("z") is not None}

    def _half_extents(o: dict) -> Tuple[float, float]:
        sc = float(o.get("scale") or 1.0)
        if o.get("type") == "human":
            if o.get("height_cm"):
                sc = float(o["height_cm"]) / 170.0
            hx, hz = 0.30 * sc, 0.22 * sc
        else:
            hx = float(o.get("sx") or 1.0) * sc * 0.5
            hz = float(o.get("sz") or 1.0) * sc * 0.5
        ry = float(o.get("rotY") or 0.0) * _m.pi / 180.0
        c, s = abs(_m.cos(ry)), abs(_m.sin(ry))
        return hx * c + hz * s, hx * s + hz * c

    for o in resolved:
        if not isinstance(o, dict):
            continue
        if "flush_floor" in o and o["flush_floor"] is not None:
            o["snapGround"] = bool(o["flush_floor"])
        if o.get("on") and not o.get("stackOn"):
            o["stackOn"] = o["on"]
            off = o.get("offset")
            if isinstance(off, (list, tuple)) and len(off) == 3 and "stackOffset" not in o:
                o["stackOffset"] = [float(off[0]), float(off[1]), float(off[2])]

    def _obj_height(o: dict) -> float:
        sc = float(o.get("scale") or 1.0)
        if o.get("type") == "human":
            if o.get("height_cm"):
                return float(o["height_cm"]) / 100.0
            return 1.70 * sc
        return float(o.get("sy") or 1.0) * sc

    # Resolve `stackOn` and `beside` together in topological / iterative passes
    max_passes = max(4, len(resolved) * 2)
    for _ in range(max_passes):
        changed = False
        for o in resolved:
            if not isinstance(o, dict):
                continue
            if o.get("stackOn"):
                tgt = by_name.get(o["stackOn"])
                if tgt:
                    tx = float(tgt.get("x") or 0.0)
                    ty = float(tgt.get("y") or 0.0)
                    tz = float(tgt.get("z") or 0.0)
                    off = o.get("stackOffset") or o.get("offset") or [0.0, 0.0, 0.0]
                    ox = float(off[0]) if isinstance(off, (list, tuple)) and len(off) >= 1 else 0.0
                    oy = float(off[1]) if isinstance(off, (list, tuple)) and len(off) >= 2 else 0.0
                    oz = float(off[2]) if isinstance(off, (list, tuple)) and len(off) >= 3 else 0.0
                    nx = round(tx + ox, 3)
                    ny = round(ty + _obj_height(tgt) + oy, 3)
                    nz = round(tz + oz, 3)
                    if o.get("x") != nx or o.get("y") != ny or o.get("z") != nz:
                        o["x"], o["y"], o["z"] = nx, ny, nz
                        changed = True
            if not o.get("beside"):
                continue
            tgt = by_name.get(o["beside"])
            if not tgt:
                continue
            side = str(o.get("side") or "right").lower()
            gap = float(o.get("gap") if o.get("gap") is not None else 0.12)
            tx, tz = float(tgt.get("x") or 0.0), float(tgt.get("z") or 0.0)
            thx, thz = _half_extents(tgt)
            ohx, ohz = _half_extents(o)
            old_x, old_z = o.get("x"), o.get("z")
            if side == "left":
                o["x"] = round(tx - thx - ohx - gap, 3)
                if id(o) not in explicit_z:
                    o["z"] = tz
            elif side == "right":
                o["x"] = round(tx + thx + ohx + gap, 3)
                if id(o) not in explicit_z:
                    o["z"] = tz
            elif side == "front":
                o["z"] = round(tz - thz - ohz - gap, 3)
                if id(o) not in explicit_x:
                    o["x"] = tx
            elif side == "back":
                o["z"] = round(tz + thz + ohz + gap, 3)
                if id(o) not in explicit_x:
                    o["x"] = tx
            if o.get("y") is None and tgt.get("y") is not None and o.get("stackOn") is None:
                o["y"] = tgt["y"]
                changed = True
            if o.get("x") != old_x or o.get("z") != old_z:
                changed = True
            if (
                o.get("y") is None
                and o.get("stackOn") is None
                and o.get("sitOn") is None
                and o.get("snapGround") is None
                and not o.get("airborne")
            ):
                o["snapGround"] = True
        if not changed:
            break

    out["objects"] = resolved
    return out


_UNIT_TO_M = 1.70 / 2.12
_GROUND_Y = -1.45
_PENETRATION_THRESHOLD_M = 0.004
_SEATED_FLOAT_THRESHOLD_M = 0.032
_COM_STATIC_MARGIN_M = 0.035
_COM_WALK_MARGIN_M = 0.15

_SELF_ADJACENT_PAIRS = {
    frozenset(("pelvis", "waist")),
    frozenset(("waist", "mid_spine")),
    frozenset(("mid_spine", "chest")),
    frozenset(("waist", "chest")),
    frozenset(("chest", "trapezius")),
    frozenset(("trapezius", "neck")),
    frozenset(("neck", "lArm_clavicle")),
    frozenset(("neck", "rArm_clavicle")),
    frozenset(("trapezius", "lArm_upper")),
    frozenset(("trapezius", "rArm_upper")),
    frozenset(("chest", "neck")),
    frozenset(("neck", "jaw")),
    frozenset(("neck", "head")),
    frozenset(("jaw", "head")),
    frozenset(("head", "visor")),
    frozenset(("neck", "visor")),
    frozenset(("chest", "lArm_clavicle")),
    frozenset(("chest", "rArm_clavicle")),
    frozenset(("trapezius", "lArm_clavicle")),
    frozenset(("trapezius", "rArm_clavicle")),
    frozenset(("lArm_clavicle", "lArm_shoulder_cap")),
    frozenset(("rArm_clavicle", "rArm_shoulder_cap")),
    frozenset(("lArm_clavicle", "lArm_upper")),
    frozenset(("rArm_clavicle", "rArm_upper")),
    frozenset(("chest", "lArm_shoulder_cap")),
    frozenset(("chest", "rArm_shoulder_cap")),
    frozenset(("chest", "lArm_upper")),
    frozenset(("chest", "rArm_upper")),
    frozenset(("lArm_shoulder_cap", "lArm_upper")),
    frozenset(("rArm_shoulder_cap", "rArm_upper")),
    frozenset(("lArm_upper", "lArm_elbow_cap")),
    frozenset(("lArm_elbow_cap", "lArm_forearm")),
    frozenset(("lArm_upper", "lArm_forearm")),
    frozenset(("lArm_forearm", "lArm_palm")),
    frozenset(("rArm_upper", "rArm_elbow_cap")),
    frozenset(("rArm_elbow_cap", "rArm_forearm")),
    frozenset(("rArm_upper", "rArm_forearm")),
    frozenset(("rArm_forearm", "rArm_palm")),
    frozenset(("pelvis", "lLeg_thigh")),
    frozenset(("pelvis", "rLeg_thigh")),
    frozenset(("lLeg_thigh", "lLeg_knee_cap")),
    frozenset(("lLeg_knee_cap", "lLeg_calf")),
    frozenset(("lLeg_thigh", "lLeg_calf")),
    frozenset(("rLeg_thigh", "rLeg_knee_cap")),
    frozenset(("rLeg_knee_cap", "rLeg_calf")),
    frozenset(("rLeg_thigh", "rLeg_calf")),
    frozenset(("lLeg_calf", "lLeg_heel")),
    frozenset(("lLeg_calf", "lLeg_instep")),
    frozenset(("rLeg_calf", "rLeg_heel")),
    frozenset(("rLeg_calf", "rLeg_instep")),
}

_PART_MASS = {
    "head": 0.055, "jaw": 0.015, "neck": 0.011,
    "chest": 0.210, "mid_spine": 0.080, "waist": 0.070, "pelvis": 0.142,
    "lArm_upper": 0.028, "lArm_forearm": 0.016, "lArm_palm": 0.006,
    "rArm_upper": 0.028, "rArm_forearm": 0.016, "rArm_palm": 0.006,
    "lLeg_thigh": 0.100, "lLeg_calf": 0.0465, "lLeg_heel": 0.006, "lLeg_sole": 0.0055, "lLeg_instep": 0.003,
    "rLeg_thigh": 0.100, "rLeg_calf": 0.0465, "rLeg_heel": 0.006, "rLeg_sole": 0.0055, "rLeg_instep": 0.003,
}

_SITTING_POSES = {
    "sit", "ledge", "lib_sit", "lib_ledge", "lib_hugknee",
    "lib_lotus", "lib_crossleg", "lib_seiza", "lib_sidefloor",
}
_DYNAMIC_OR_AERIAL_POSES = {
    "run", "jump", "hero_land", "lib_sprint", "lib_leap",
    "lib_heroland", "lib_kick", "lib_float",
}


def _dot3(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross3(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> Tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _obb_sat_penetration(obb_a: dict, obb_b: dict) -> float:
    """Exact 15-axis 3D OBB SAT penetration depth (world units). Returns 0.0 if separated."""
    ca = obb_a["center"]
    cb = obb_b["center"]
    ha = obb_a["halfExtents"]
    hb = obb_b["halfExtents"]
    t = (cb[0] - ca[0], cb[1] - ca[1], cb[2] - ca[2])

    ra_s = math.sqrt(ha[0] * ha[0] + ha[1] * ha[1] + ha[2] * ha[2])
    rb_s = math.sqrt(hb[0] * hb[0] + hb[1] * hb[1] + hb[2] * hb[2])
    if t[0] * t[0] + t[1] * t[1] + t[2] * t[2] >= (ra_s + rb_s) ** 2:
        return 0.0

    ua = obb_a["axes"]
    ub = obb_b["axes"]
    min_overlap = float("inf")

    def _test_axis(L: Tuple[float, float, float]) -> bool:
        nonlocal min_overlap
        d = abs(_dot3(t, L))
        ra = ha[0] * abs(_dot3(ua[0], L)) + ha[1] * abs(_dot3(ua[1], L)) + ha[2] * abs(_dot3(ua[2], L))
        rb = hb[0] * abs(_dot3(ub[0], L)) + hb[1] * abs(_dot3(ub[1], L)) + hb[2] * abs(_dot3(ub[2], L))
        ov = (ra + rb) - d
        if ov <= 0.0:
            return False
        if ov < min_overlap:
            min_overlap = ov
        return True

    for i in range(3):
        if not _test_axis(ua[i]):
            return 0.0
    for j in range(3):
        if not _test_axis(ub[j]):
            return 0.0

    for i in range(3):
        for j in range(3):
            c = _cross3(ua[i], ub[j])
            clen = math.sqrt(c[0] * c[0] + c[1] * c[1] + c[2] * c[2])
            if clen < 1e-5:
                continue
            inv = 1.0 / clen
            if not _test_axis((c[0] * inv, c[1] * inv, c[2] * inv)):
                return 0.0

    return min_overlap if math.isfinite(min_overlap) else 0.0


def _obb_world_corners(obb: dict) -> List[Tuple[float, float, float]]:
    c, u, h = obb["center"], obb["axes"], obb["halfExtents"]
    corners = []
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                corners.append((
                    c[0] + sx * h[0] * u[0][0] + sy * h[1] * u[1][0] + sz * h[2] * u[2][0],
                    c[1] + sx * h[0] * u[0][1] + sy * h[1] * u[1][1] + sz * h[2] * u[2][1],
                    c[2] + sx * h[0] * u[0][2] + sy * h[1] * u[1][2] + sz * h[2] * u[2][2],
                ))
    return corners


def _obb_aabb(obb: dict) -> Tuple[float, float, float, float, float, float]:
    c, u, h = obb["center"], obb["axes"], obb["halfExtents"]
    ex = abs(u[0][0]) * h[0] + abs(u[1][0]) * h[1] + abs(u[2][0]) * h[2]
    ey = abs(u[0][1]) * h[0] + abs(u[1][1]) * h[1] + abs(u[2][1]) * h[2]
    ez = abs(u[0][2]) * h[0] + abs(u[1][2]) * h[1] + abs(u[2][2]) * h[2]
    return (c[0] - ex, c[0] + ex, c[1] - ey, c[1] + ey, c[2] - ez, c[2] + ez)


def _hand_group(part_name: str) -> Optional[str]:
    for side in ("lArm", "rArm"):
        if part_name.startswith(side + "_") and not part_name.endswith(("_upper", "_forearm", "_clavicle", "_shoulder_cap", "_elbow_cap")):
            return side + "_hand"
    return None


def _foot_group(part_name: str) -> Optional[str]:
    for side in ("lLeg", "rLeg"):
        if part_name.startswith(side + "_") and not part_name.endswith(("_thigh", "_calf", "_knee_cap")):
            return side + "_foot"
    return None


def _is_self_pair_ignored(part_a: str, part_b: str) -> bool:
    if part_a == part_b or frozenset((part_a, part_b)) in _SELF_ADJACENT_PAIRS:
        return True
    ha, hb = _hand_group(part_a), _hand_group(part_b)
    if ha is not None and ha == hb:
        return True
    fa, fb = _foot_group(part_a), _foot_group(part_b)
    if fa is not None and fa == fb:
        return True
    return False


def _part_group_key(part_name: str) -> str:
    if _hand_group(part_name):
        return part_name.split("_")[0] + ("_thumb" if "thumb" in part_name else "_hand")
    if _foot_group(part_name):
        return part_name.split("_")[0] + "_foot"
    return part_name


def _matches_allow_target(spec_val, other_obj: str, other_part: str) -> bool:
    if not isinstance(spec_val, (list, tuple)):
        return False
    full = f"{other_obj}:{other_part}"
    for entry in spec_val:
        s = str(entry)
        if s == other_obj or s == full or (":" in s and full.startswith(s)):
            return True
    return False


def _is_pair_overlap_allowed(
    obb_a: dict,
    obb_b: dict,
    spec_by_name: Dict[str, dict],
    explicit_pairs: List[Tuple[str, str]],
) -> bool:
    na, nb = obb_a["objName"], obb_b["objName"]
    pa, pb = obb_a["partName"], obb_b["partName"]
    sa, sb = spec_by_name.get(na, {}), spec_by_name.get(nb, {})

    fa, fb = f"{na}:{pa}", f"{nb}:{pb}"
    for x, y in explicit_pairs:
        if (fa.startswith(x) and fb.startswith(y)) or (fa.startswith(y) and fb.startswith(x)):
            return True

    if _matches_allow_target(sa.get("allow_overlap"), nb, pb) or _matches_allow_target(sb.get("allow_overlap"), na, pa):
        return True

    involves_human = (obb_a.get("objType") == "human" or obb_b.get("objType") == "human")
    if not involves_human and (sa.get("allow_overlap") is True or sb.get("allow_overlap") is True):
        return True
    return False


def _convex_hull_2d(pts: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    uniq = sorted(set((round(p[0], 6), round(p[1], 6)) for p in pts))
    if len(uniq) <= 2:
        return uniq

    def cross2(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in uniq:
        while len(lower) >= 2 and cross2(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(uniq):
        while len(upper) >= 2 and cross2(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _point_to_convex_poly_dist(pt: Tuple[float, float], hull: List[Tuple[float, float]]) -> Tuple[float, Tuple[float, float]]:
    n = len(hull)
    px, py = pt
    if n == 0:
        return 0.0, pt
    if n == 1:
        return math.hypot(px - hull[0][0], py - hull[0][1]), hull[0]

    inside = (n >= 3)
    min_d2 = float("inf")
    best_c = hull[0]
    for i in range(n):
        ax, ay = hull[i]
        bx, by = hull[(i + 1) % n]
        ex, ey = bx - ax, by - ay
        if n >= 3 and ex * (py - ay) - ey * (px - ax) < -1e-9:
            inside = False
        l2 = ex * ex + ey * ey
        u = max(0.0, min(1.0, ((px - ax) * ex + (py - ay) * ey) / l2)) if l2 > 1e-12 else 0.0
        cx, cy = ax + u * ex, ay + u * ey
        d2 = (px - cx) ** 2 + (py - cy) ** 2
        if d2 < min_d2:
            min_d2 = d2
            best_c = (cx, cy)
    return (0.0, pt) if inside else (math.sqrt(min_d2), best_c)


def _check_obb_penetrations(part_obbs: List[dict], spec: dict) -> List[str]:
    spec_objs = spec.get("objects") or []
    spec_by_name = {o.get("name"): o for o in spec_objs if isinstance(o, dict) and o.get("name")}
    explicit_pairs = [
        (str(p[0]), str(p[1]))
        for p in (spec.get("allow_overlap_pairs") or [])
        if isinstance(p, (list, tuple)) and len(p) == 2
    ]

    active = [o for o in part_obbs if o.get("objType") not in ("plane", "frame")]
    worst_inter: Dict[Tuple[str, str, str], Tuple[float, str, str]] = {}
    worst_self: Dict[Tuple[str, str, str], Tuple[float, str, str]] = {}

    for i in range(len(active)):
        a = active[i]
        na, pa = a["objName"], a["partName"]
        for j in range(i + 1, len(active)):
            b = active[j]
            nb, pb = b["objName"], b["partName"]

            if na == nb:
                if a.get("objType") != "human":
                    continue
                if _is_self_pair_ignored(pa, pb):
                    continue
                depth_m = _obb_sat_penetration(a, b) * _UNIT_TO_M
                if depth_m > _PENETRATION_THRESHOLD_M:
                    ga, gb = sorted((_part_group_key(pa), _part_group_key(pb)))
                    key = (na, ga, gb)
                    if key not in worst_self or depth_m > worst_self[key][0]:
                        worst_self[key] = (depth_m, pa, pb)
            else:
                if _is_pair_overlap_allowed(a, b, spec_by_name, explicit_pairs):
                    continue
                depth_m = _obb_sat_penetration(a, b) * _UNIT_TO_M
                if depth_m > _PENETRATION_THRESHOLD_M:
                    if b.get("objType") == "human" and a.get("objType") != "human":
                        o1, p1, o2, p2 = nb, pb, na, pa
                    else:
                        o1, p1, o2, p2 = na, pa, nb, pb
                    g1 = _part_group_key(p1) if spec_by_name.get(o1, {}).get("type") == "human" else o1
                    key = (o1, g1, o2)
                    if key not in worst_inter or depth_m > worst_inter[key][0]:
                        worst_inter[key] = (depth_m, p1, p2)

    warnings: List[str] = []
    for (o1, _g1, o2), (dm, p1, p2) in sorted(worst_inter.items(), key=lambda kv: -kv[1][0]):
        warnings.append(
            f"OBB_PROP_PENETRATION_WARN: {o1}.{p1} 与 {o2}.{p2} 发生真实 3D 穿模 "
            f"{dm * 1000:.1f}mm（阈值 4mm；请微调握持偏移/手指姿态或移开家具/道具）。"
        )
    for (o1, _ga, _gb), (dm, pa, pb) in sorted(worst_self.items(), key=lambda kv: -kv[1][0]):
        warnings.append(
            f"OBB_SELF_PENETRATION_WARN: {o1} 自身部件 {pa} 与 {pb} 穿模 "
            f"{dm * 1000:.1f}mm（请调整关节角度避免自穿插）。"
        )
    return warnings


def _check_seated_pelvis_float(part_obbs: List[dict], spec: dict) -> List[str]:
    spec_objs = spec.get("objects") or []
    by_obj: Dict[str, List[dict]] = {}
    for o in part_obbs:
        by_obj.setdefault(o["objName"], []).append(o)

    warnings: List[str] = []
    for so in spec_objs:
        if not isinstance(so, dict) or so.get("type") != "human":
            continue
        name = so.get("name")
        sit_target = so.get("sitOn")
        pose_low = str(so.get("pose") or "").lower()
        if not sit_target and pose_low not in _SITTING_POSES:
            continue
        human_parts = by_obj.get(name) or []
        pelvis = next((p for p in human_parts if p["partName"] == "pelvis"), None)
        if not pelvis:
            continue

        p_min_x, p_max_x, p_min_y, _p_max_y, p_min_z, p_max_z = _obb_aabb(pelvis)
        p_cy = pelvis["center"][1]

        if sit_target and sit_target in by_obj:
            cand_obbs = by_obj[sit_target]
            target_label = sit_target
        else:
            cand_obbs = [o for o in part_obbs if o["objName"] != name and o.get("objType") != "plane"]
            target_label = "承托座面"

        xz_pad = 0.02 / _UNIT_TO_M
        seat_top_y = -float("inf")
        for c_obb in cand_obbs:
            c_min_x, c_max_x, _c_min_y, c_max_y, c_min_z, c_max_z = _obb_aabb(c_obb)
            if c_max_y > p_cy + 0.05:
                continue
            xz_hit = (min(p_max_x + xz_pad, c_max_x) >= max(p_min_x - xz_pad, c_min_x)) and (
                min(p_max_z + xz_pad, c_max_z) >= max(p_min_z - xz_pad, c_min_z)
            )
            if xz_hit and c_max_y > seat_top_y:
                seat_top_y = c_max_y

        if math.isfinite(seat_top_y):
            gap_m = (p_min_y - seat_top_y) * _UNIT_TO_M
            if gap_m > _SEATED_FLOAT_THRESHOLD_M:
                warnings.append(
                    f"SEATED_PELVIS_FLOAT_WARN: {name} 坐姿骨盆底部悬空于 {target_label} 座面上方 "
                    f"{gap_m * 100:.1f}cm（阈值 3.2cm；请检查 sitOn / hipDropOverride / sitOffset）。"
                )
    return warnings


def _check_com_balance(part_obbs: List[dict], spec: dict) -> List[str]:
    spec_objs = spec.get("objects") or []
    by_obj: Dict[str, List[dict]] = {}
    for o in part_obbs:
        by_obj.setdefault(o["objName"], []).append(o)
    non_plane_props = [o for o in part_obbs if o.get("objType") not in ("human", "plane")]

    warnings: List[str] = []
    for so in spec_objs:
        if not isinstance(so, dict) or so.get("type") != "human":
            continue
        if so.get("airborne") or so.get("allow_floating") or so.get("sitOn"):
            continue
        pose_low = str(so.get("pose") or "stand").lower()
        if pose_low in _SITTING_POSES or pose_low in _DYNAMIC_OR_AERIAL_POSES:
            continue

        name = so.get("name")
        h_parts = by_obj.get(name) or []
        if not h_parts:
            continue

        w_sum = 0.0
        com_x = com_z = 0.0
        char_min_y = float("inf")
        part_corners = []
        for p in h_parts:
            w = _PART_MASS.get(p["partName"], 0.0)
            if w > 0.0:
                w_sum += w
                com_x += p["center"][0] * w
                com_z += p["center"][2] * w
            cs = _obb_world_corners(p)
            my = min(v[1] for v in cs)
            if my < char_min_y:
                char_min_y = my
            part_corners.append((p, cs, my))
        if w_sum <= 0.0:
            continue
        com_x /= w_sum
        com_z /= w_sum

        ground_band = 0.05 / _UNIT_TO_M
        support_pts: List[Tuple[float, float]] = []
        has_grounded_foot = False
        for p, cs, my in part_corners:
            if my > char_min_y + ground_band:
                continue
            pn = p["partName"]
            if _foot_group(pn):
                has_grounded_foot = True
                support_pts.extend((v[0], v[2]) for v in cs)
            elif pn.endswith(("_palm", "_calf")):
                support_pts.extend((v[0], v[2]) for v in cs)

        if not has_grounded_foot or len(support_pts) < 3:
            continue

        brace_tol = 0.05 / _UNIT_TO_M
        braced = False
        for p in h_parts:
            pn = p["partName"]
            if not (pn in ("chest", "pelvis") or pn.endswith(("_palm", "_forearm"))):
                continue
            expanded = {
                "center": p["center"],
                "axes": p["axes"],
                "halfExtents": [h + brace_tol for h in p["halfExtents"]],
            }
            if any(_obb_sat_penetration(expanded, prop) > 0.0 for prop in non_plane_props):
                braced = True
                break
        if braced:
            continue

        hull = _convex_hull_2d(support_pts)
        dist_u, _closest = _point_to_convex_poly_dist((com_x, com_z), hull)
        margin_m = dist_u * _UNIT_TO_M
        thresh_m = _COM_WALK_MARGIN_M if pose_low == "walk" else _COM_STATIC_MARGIN_M
        if margin_m > thresh_m:
            warnings.append(
                f"COM_BALANCE_WARN: {name} 重心地面投影偏离足部支撑多边形外缘 {margin_m * 100:.1f}cm"
                f"（物理倾倒风险，阈值 {thresh_m * 100:.1f}cm；请调整 torsoPitch/pelvisPitch 或腿部支撑）。"
            )
    return warnings


def _check_contact_graph(
    world_bounds: List[dict],
    spec: dict,
    part_obbs: Optional[List[dict]] = None,
) -> List[str]:
    """Verify 3D contact graph: per-part OBB SAT penetration, seated pelvis float, CoM balance, and floor hover."""
    warnings: List[str] = []
    if part_obbs:
        warnings.extend(_check_obb_penetrations(part_obbs, spec))
        warnings.extend(_check_seated_pelvis_float(part_obbs, spec))
        warnings.extend(_check_com_balance(part_obbs, spec))

    if not world_bounds:
        return warnings

    spec_objs = spec.get("objects") or []
    spec_by_name = {o.get("name"): o for o in spec_objs if isinstance(o, dict) and o.get("name")}

    valid = []
    for wb in world_bounds:
        b = wb.get("bounds")
        if not isinstance(b, dict):
            continue
        if not all(k in b and b[k] is not None for k in ("minX", "maxX", "minY", "maxY", "minZ", "maxZ")):
            continue
        valid.append(wb)

    if not part_obbs:
        for i in range(len(valid)):
            a = valid[i]
            if a.get("type") == "plane":
                continue
            sa = spec_by_name.get(a.get("name"), {})
            if sa.get("allow_overlap"):
                continue
            ba = a["bounds"]
            for j in range(i + 1, len(valid)):
                b = valid[j]
                if b.get("type") == "plane":
                    continue
                sb = spec_by_name.get(b.get("name"), {})
                if sb.get("allow_overlap"):
                    continue
                a_att = str(sa.get("attachTo") or "").split(":")[0]
                b_att = str(sb.get("attachTo") or "").split(":")[0]
                if (
                    sa.get("stackOn") == b.get("name")
                    or sb.get("stackOn") == a.get("name")
                    or sa.get("on") == b.get("name")
                    or sb.get("on") == a.get("name")
                    or sa.get("sitOn") == b.get("name")
                    or sb.get("sitOn") == a.get("name")
                    or a_att == b.get("name")
                    or b_att == a.get("name")
                ):
                    continue
                if a.get("type") == "frame" or b.get("type") == "frame":
                    continue
                bb = b["bounds"]
                ox = min(ba["maxX"], bb["maxX"]) - max(ba["minX"], bb["minX"])
                oy = min(ba["maxY"], bb["maxY"]) - max(ba["minY"], bb["minY"])
                oz = min(ba["maxZ"], bb["maxZ"]) - max(ba["minZ"], bb["minZ"])
                pen_m = min(ox, oy, oz) * _UNIT_TO_M
                if pen_m > 0.05:
                    warnings.append(
                        f"CONTACT_INTERSECT_WARN: {a.get('name')} 与 {b.get('name')} 3D 包围盒穿模约 "
                        f"{pen_m * 100:.1f}cm（可用 beside/on 约束拉开间距，或确需骑乘/坐靠时标 allow_overlap=true）。"
                    )

    for a in valid:
        if a.get("type") in ("plane", "frame"):
            continue
        sa = spec_by_name.get(a.get("name"), {})
        if (
            sa.get("airborne")
            or sa.get("allow_floating")
            or sa.get("stackOn")
            or sa.get("on")
            or sa.get("sitOn")
            or sa.get("attachTo")
        ):
            continue
        ba = a["bounds"]
        gap_ground_m = (ba["minY"] - _GROUND_Y) * _UNIT_TO_M
        if 0.03 <= gap_ground_m <= 0.14:
            supported = False
            for b in valid:
                if b is a or b.get("type") == "frame":
                    continue
                bb = b["bounds"]
                xz_overlap = (min(ba["maxX"], bb["maxX"]) > max(ba["minX"], bb["minX"])) and (
                    min(ba["maxZ"], bb["maxZ"]) > max(ba["minZ"], bb["minZ"])
                )
                if xz_overlap and abs(ba["minY"] - bb["maxY"]) * _UNIT_TO_M < 0.03:
                    supported = True
                    break
            if not supported:
                warnings.append(
                    f"CONTACT_NEAR_GAP_WARN: {a.get('name')} 底部距地面微缝悬空 {gap_ground_m * 100:.1f}cm"
                    f"（建议加 flush_floor=true / snapGround=true 或用 on 指定承托物）。"
                )
    return warnings


_LEGACY_BASE_LEGS: Dict[str, Tuple[float, float, float, float]] = {
    "stand":     (0.0,   0.0,   0.0,  0.0),
    "walk":      (-24.0, 22.0,  10.0, 24.0),
    "run":       (-44.0, 38.0,  36.0, 62.0),
    "sit":       (-88.0, -88.0, 88.0, 88.0),
    "wave":      (0.0,   0.0,   0.0,  0.0),
    "ledge":     (-88.0, -82.0, 82.0, 104.0),
    "lean":      (-12.0, 10.0,  14.0, 12.0),
    "jump":      (-76.0, 38.0,  88.0, 42.0),
    "hero_land": (-92.0, 32.0,  95.0, 95.0),
    "tiptoe":    (0.0,   0.0,   0.0,  0.0),
}

_JS_SEATED_LIB_POSES = {
    "lib_sit", "lib_ledge", "lib_hugknee", "lib_lotus",
    "lib_crossleg", "lib_seiza", "lib_sidefloor",
    "hugknee", "lotus", "crossleg", "seiza", "sidefloor",
}


def _apply_pose_presets(spec: dict) -> dict:
    """Resolve unified pose / pose_preset, mirror_pose, and sitOn standing-pose guard."""
    import copy
    resolved = copy.deepcopy(spec)
    for obj in resolved.get("objects") or []:
        if obj.get("type") != "human":
            continue

        raw_preset = obj.get("pose_preset")
        raw_pose = obj.get("pose")
        preset_key: Optional[str] = None
        preset_from_pose = False

        if isinstance(raw_preset, str) and raw_preset.strip():
            cand = raw_preset.strip().lower()
            if cand in POSE_PRESETS:
                preset_key = cand
            elif cand in _LEGACY_BASE_LEGS or cand in _JS_SEATED_LIB_POSES or cand.startswith("lib_"):
                obj.setdefault("pose", raw_preset.strip())
            else:
                raise ValueError(
                    f"Unknown pose_preset '{raw_preset}'. Valid: {', '.join(POSE_PRESETS.keys())}"
                )
        elif isinstance(raw_pose, str) and raw_pose.strip().lower() in POSE_PRESETS:
            preset_key = raw_pose.strip().lower()
            preset_from_pose = True

        joints: dict = {}
        if preset_key:
            pdef = POSE_PRESETS[preset_key]
            base_pose = pdef.get("pose", "stand")
            if preset_from_pose or "pose" not in obj or str(obj.get("pose", "")).strip().lower() == preset_key:
                obj["pose"] = base_pose
            obj.setdefault("poseLabel", preset_key)
            if "hipDropOverride" in pdef and "hipDropOverride" not in obj:
                obj["hipDropOverride"] = pdef["hipDropOverride"]
            joints.update(pdef["joints"])
            for rk, rv in (pdef.get("root_rot") or {}).items():
                obj.setdefault(rk, rv)

        if obj.get("joints"):
            joints.update(obj["joints"])
        for hk in ("lHandPose", "rHandPose"):
            if hk in obj and hk not in joints:
                joints[hk] = obj.pop(hk)
        if obj.get("mirror_pose") and joints:
            joints = _mirror_joints(joints)

        if obj.get("sitOn"):
            pose_low = str(obj.get("pose") or "stand").strip().lower()
            if pose_low not in _JS_SEATED_LIB_POSES:
                b_llx, b_rlx, b_lk, b_rk = _LEGACY_BASE_LEGS.get(pose_low, (0.0, 0.0, 0.0, 0.0))
                l_delta = float(joints.get("lLegPitch", joints.get("lHipPitch", joints.get("lLeg", 0.0))))
                r_delta = float(joints.get("rLegPitch", joints.get("rHipPitch", joints.get("rLeg", 0.0))))
                eff_l = b_llx + l_delta
                eff_r = b_rlx + r_delta
                adapted = False
                if eff_l > -35.0:
                    joints["lLegPitch"] = round(-86.0 - b_llx, 1)
                    joints["lKnee"] = max(float(joints.get("lKnee", 0.0)), round(88.0 - b_lk, 1))
                    joints.setdefault("lLegSpread", 5.0)
                    adapted = True
                if eff_r > -35.0:
                    joints["rLegPitch"] = round(-86.0 - b_rlx, 1)
                    joints["rKnee"] = max(float(joints.get("rKnee", 0.0)), round(88.0 - b_rk, 1))
                    joints.setdefault("rLegSpread", 5.0)
                    adapted = True
                if adapted:
                    if "hipDropOverride" not in obj or float(obj["hipDropOverride"]) > -0.25:
                        obj["hipDropOverride"] = -0.42
                    print(
                        f"[sitOn auto-adapt] '{obj.get('name', 'human')}' had standing leg pitch "
                        f"(L={eff_l:.0f}°, R={eff_r:.0f}°) with sitOn='{obj['sitOn']}'; "
                        f"auto-folded to seated posture (-86° hip / 88° knee).",
                        file=sys.stderr,
                    )

        if joints:
            obj["joints"] = joints

        facing = obj.get("facing")
        if facing and "rotY" not in obj:
            _facing_map = {
                "front": 0, "back": 180,
                "left": -90, "right": 90,
                "three_quarter_left": -45, "three_quarter_right": 45,
            }
            if str(facing).lower() in _facing_map:
                obj["rotY"] = _facing_map[str(facing).lower()]
    return resolved


def _prepare_offline_html(html_path: Path) -> str:
    html = html_path.read_text(encoding="utf-8")
    html = re.sub(r'<script src="https?://[^"]+"></script>', "", html)
    html = re.sub(r"@import url\([^)]+\);", "", html)
    html = html.replace("<head>", "<head><script>window.lucide={createIcons:()=>{}};</script>", 1)
    return html


def _resolve_html_path(explicit_html: Optional[str]) -> Optional[Path]:
    if explicit_html:
        p = Path(explicit_html).resolve()
        return p if p.exists() else None
    script_dir = Path(__file__).resolve().parent
    candidates = [
        script_dir.parent / "assets" / "frustum_3d_moss.html",
        script_dir / "frustum_3d_moss.html",
        Path.cwd() / "frustum_3d_moss.html",
    ]
    for c in candidates:
        if c.exists():
            return c
    return None


def _check_bystander_camera(compiled: dict, spec: dict, width: int, height: int) -> List[str]:
    """Detect textbook safe bystander stage-shot framing and emit a hard warning."""
    if spec.get("symmetric") is True:
        return []
    cam = compiled.get("camera") or {}
    pitch = float(cam.get("pitch_deg", 0) or 0)
    roll = float(cam.get("roll_deg", 0) or 0)
    horizon = float(0.5 if cam.get("horizon_y_ratio") is None else cam.get("horizon_y_ratio"))

    if abs(pitch) >= 12.0 or abs(roll) >= 8.0 or horizon < 0.36 or horizon > 0.64:
        return []

    items = (compiled.get("moss_draft_skeleton") or {}).get("items") or []
    chars = [it for it in items if it.get("label") == "character"]
    if not chars:
        return []

    min_char_depth = min(float(c.get("depth_m", 999)) for c in chars)
    has_fg_slash = any(
        it.get("label") != "character"
        and "depth_m" in it
        and float(it["depth_m"]) < min_char_depth * 0.72
        for it in items
    )
    if has_fg_slash:
        return []

    all_safely_boxed = True
    for c in chars:
        x1, y1, x2, y2 = c.get("bbox", [0, 0, width, height])
        h_ratio = (y2 - y1) / max(height, 1)
        is_edge_cropped = (
            x1 <= width * 0.04
            or x2 >= width * 0.96
            or y1 <= height * 0.03
            or y2 >= height * 0.96
        )
        if is_edge_cropped or h_ratio >= 0.78:
            all_safely_boxed = False
            break

    if all_safely_boxed:
        return [
            (
                f"BYSTANDER_CAMERA_WARN: 检测到平庸旁观者安全机位"
                f"（pitch={pitch}°, roll={roll}°, horizon={horizon}，且角色完整落框无前景巨物遮挡或大胆裁切）——"
                f"除非明确需要冷峻对称构图，否则请把相机移入事件内部：拉大仰俯(|pitch|>=20°)、"
                f"加斜角(|roll|>=15°)、把地平线压到顶/底三分之一外，或加前景近大远小斜劈/大胆出框裁切。"
            )
        ]
    return []


def _has_geometric_support(prop_spec: dict, spec_objs: List[dict]) -> bool:
    """Check if a prop has explicit stackOn, ground contact, or an overlapping support surface below it."""
    if prop_spec.get("stackOn") or prop_spec.get("snapGround") is True:
        return True
    ptype = prop_spec.get("type", "box")
    if ptype == "plane":
        return True

    px = float(prop_spec.get("x", 0) or 0)
    py = float(prop_spec.get("y", 0) or 0)
    pz = float(prop_spec.get("z", 0) or 0)
    psc = float(prop_spec.get("scale", 1.0) or 1.0)
    psy = float(prop_spec.get("sy", 1.15) or 1.15) * psc
    prop_bottom = py - psy * 0.5

    # Ground plane sits at Y = -1.45
    if prop_bottom <= -1.35:
        return True

    prop_name = prop_spec.get("name")
    for other in spec_objs:
        if other is prop_spec or (prop_name and other.get("name") == prop_name):
            continue
        otype = other.get("type", "box")
        if otype not in ("plane", "box"):
            continue
        ox = float(other.get("x", 0) or 0)
        oy = float(other.get("y", -1.41 if otype == "plane" else 0) or 0)
        oz = float(other.get("z", 0) or 0)
        osc = float(other.get("scale", 1.0) or 1.0)
        osx = float(other.get("sx", 3.2 if otype == "plane" else 1.15) or 1.15) * osc
        osy = float((0.08 if otype == "plane" else 1.15) if other.get("sy") is None else other.get("sy")) * osc
        osz = float(other.get("sz", 3.2 if otype == "plane" else 1.15) or 1.15) * osc
        other_top = oy + osy * 0.5
        if (
            abs(px - ox) <= osx * 0.58
            and abs(pz - oz) <= osz * 0.58
            and abs(prop_bottom - other_top) <= 0.15
        ):
            return True
    return False


def _check_floating_props(compiled: dict, spec: dict, width: int, height: int) -> List[str]:
    """Check for unsupported lower-corner props under upward pitch (>= 12 deg)."""
    cam_pitch = float((compiled.get("camera") or {}).get("pitch_deg", 0) or 0)
    if cam_pitch < 12.0:
        return []

    spec_objs = spec.get("objects") or []
    spec_by_name = {o.get("name"): o for o in spec_objs if o.get("name")}
    warnings = []
    for it in (compiled.get("moss_draft_skeleton") or {}).get("items") or []:
        if it.get("label") != "object" or it.get("depth_m") is None:
            continue
        name = it.get("name")
        prop_spec = spec_by_name.get(name)
        if prop_spec and (prop_spec.get("attachTo") or prop_spec.get("on") or _has_geometric_support(prop_spec, spec_objs)):
            continue
        x1, y1, x2, y2 = it.get("bbox", [0, 0, 0, 0])
        cx = 0.5 * (x1 + x2)
        if y2 >= height * 0.72 and (cx <= width * 0.35 or cx >= width * 0.65):
            warnings.append(
                f"FLOATING_PROP_WARN: 仰拍机位(pitch={cam_pitch}°)下前景物体 {name} 位于下缘角落且下方未检测到承托平面/体块——"
                f"请添加承托地面/台面或使用 stackOn/snapGround，否则物体易悬空飘在天空或远景楼房前。"
            )
    return warnings




def _check_halo_headroom(compiled: dict, spec: dict, width: int, height: int) -> List[str]:
    """Warn if a haloed character has <12% top headroom above its BBox."""
    spec_objs = spec.get("objects") or []
    global_halo = bool(spec.get("has_halo"))
    halo_names = {
        o.get("name") for o in spec_objs
        if o.get("type") == "human" and o.get("has_halo") and o.get("name")
    }
    if not global_halo and not halo_names:
        return []
    warnings = []
    obj_by_label = {o.get("label"): o for o in (compiled.get("objects") or []) if isinstance(o, dict)}
    for it in (compiled.get("moss_draft_skeleton") or {}).get("items") or []:
        if it.get("label") != "character":
            continue
        name = it.get("name", "character")
        if not global_halo and name not in halo_names:
            continue
        raw_obj = obj_by_label.get(name) or {}
        head_bb = raw_obj.get("head_bbox_yxyx")
        if isinstance(head_bb, list) and len(head_bb) == 4:
            head_y1 = float(head_bb[0])
        else:
            head_y1 = float((it.get("bbox") or [0, 0, width, height])[1])
        top_ratio = head_y1 / max(height, 1)
        if top_ratio < 0.12:
            warnings.append(
                f"HALO_HEADROOM_WARN: 角色 {name} 标记 has_halo=true，但头顶留白仅 "
                f"{top_ratio * 100:.1f}% (<12%) —— 光环易顶出画框或被裁切，请下压角色或上抬机位留出 >=12% 顶部空间。"
            )
    return warnings


class FrustumSession:
    """Reusable headless Chromium session for fast single or batch Frustum rendering."""

    def __init__(self, offline_html: str, max_w: int = 1280, max_h: int = 896):
        self.offline_html = offline_html
        self.max_w = max_w
        self.max_h = max_h
        self.driver = None

    def __enter__(self):
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
        from selenium.webdriver.chrome.service import Service

        chrome_opts = Options()
        chrome_opts.add_argument("--headless=new")
        chrome_opts.add_argument("--no-sandbox")
        chrome_opts.add_argument("--disable-dev-shm-usage")
        chrome_opts.add_argument("--disable-gpu")
        chrome_opts.add_argument(f"--window-size={max(self.max_w, 1280)},{max(self.max_h, 896)}")

        chromium_bin = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
        if chromium_bin:
            chrome_opts.binary_location = chromium_bin

        chromedriver_bin = shutil.which("chromedriver")
        service = Service(executable_path=chromedriver_bin) if chromedriver_bin else Service()
        self.driver = webdriver.Chrome(service=service, options=chrome_opts)
        self.driver.get("about:blank")
        fid = self.driver.execute_cdp_cmd("Page.getFrameTree", {})["frameTree"]["frame"]["id"]
        self.driver.execute_cdp_cmd("Page.setDocumentContent", {"frameId": fid, "html": self.offline_html})

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if self.driver.execute_script("return typeof window.FRUSTUM_API !== 'undefined';"):
                return self
            time.sleep(0.02)
        raise RuntimeError("window.FRUSTUM_API not found in Frustum HTML (timed out)")

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.driver is not None:
            self.driver.quit()
            self.driver = None

    def render_spec(
        self,
        spec: dict,
        width: int,
        height: int,
        modes: List[str],
        bbox_overlay: bool,
        grid: bool,
    ) -> Tuple[dict, Dict[str, bytes]]:
        pass_opts = [
            {
                "width": width,
                "height": height,
                "renderMode": m,
                "bboxOverlay": bbox_overlay if m == "standard" else False,
                "grid": grid if m == "standard" else False,
            }
            for m in modes
        ]
        # Single-IPC fast path when runShot is available (falls back cleanly for older HTML)
        resolved_spec = _apply_pose_presets(_resolve_spatial_constraints(_apply_prop_meshes(spec)))
        res = self.driver.execute_script(
            "if (typeof window.FRUSTUM_API.runShot === 'function') { "
            "  return window.FRUSTUM_API.runShot(arguments[0], arguments[1], arguments[2], arguments[3]); "
            "} return null;",
            resolved_spec, width, height, pass_opts,
        )
        images: Dict[str, bytes] = {}
        if res is not None:
            compiled = res["compiled"]
            compiled["_resolved_spec"] = resolved_spec
            if res.get("worldBounds"):
                compiled["_world_bounds"] = res["worldBounds"]
            if res.get("partOBBs"):
                compiled["_part_obbs"] = res["partOBBs"]
            for m in modes:
                _, b64 = res["renders"][m].split(",", 1)
                images[m] = base64.b64decode(b64)
            return compiled, images

        self.driver.execute_script("return window.FRUSTUM_API.loadScene(arguments[0]);", resolved_spec)
        compiled = self.driver.execute_script(
            "return window.FRUSTUM_API.compile(arguments[0], arguments[1]);", width, height
        )
        for opts in pass_opts:
            data_url = self.driver.execute_script(
                "return window.FRUSTUM_API.renderDataURL(arguments[0]);", opts
            )
            _, b64 = data_url.split(",", 1)
            images[opts["renderMode"]] = base64.b64decode(b64)
        return compiled, images


def _parse_modes(mode_arg: str, modes_arg: Optional[str]) -> List[str]:
    if not modes_arg:
        return [mode_arg]
    out = []
    for raw in modes_arg.split(","):
        m = raw.strip().lower()
        if not m:
            continue
        if m not in VALID_MODES:
            raise ValueError(f"Unsupported mode '{m}'. Valid modes: {', '.join(VALID_MODES)}")
        if m not in out:
            out.append(m)
    return out or [mode_arg]




def _resolve_text_font(style: str, text: str, size: int):
    """Resolve an editorial font matching style and script (CJK vs Latin)."""
    from PIL import ImageFont

    has_cjk = any("\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" for ch in text)
    if has_cjk:
        candidates = [
            "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    elif style in ("serif_thin", "serif", "editorial_serif"):
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
            "/usr/share/fonts/truetype/liberation2/LiberationSerif-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        ]
    elif style in ("editorial_italic", "serif_italic"):
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSerifCondensed-BoldItalic.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        ]
    elif style in ("sans_micro", "swiss_thin", "hairline", "outline"):
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-ExtraLight.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/opentype/urw-base35/NimbusSans-Regular.otf",
        ]
    elif style in ("mono", "technical"):
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/usr/share/fonts/truetype/noto/NotoSansMono-Regular.ttf",
        ]
    else:
        candidates = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]

    for fp in candidates:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, max(size, 8))
            except Exception:
                continue
    return ImageFont.load_default()


def _parse_hex_rgba(color_str: str, alpha: int = 235) -> Tuple[int, int, int, int]:
    c = (color_str or "#FFFFFF").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except Exception:
        r, g, b = 255, 255, 255
    return (r, g, b, alpha)


def _measure_tracked_text(draw, text: str, font, tracking_px: float) -> Tuple[float, float]:
    if not text:
        return 0.0, 0.0
    total_w = 0.0
    max_h = 0.0
    for i, ch in enumerate(text):
        bb = draw.textbbox((0, 0), ch, font=font)
        cw = bb[2] - bb[0]
        ch_h = bb[3] - bb[1]
        total_w += cw + (tracking_px if i < len(text) - 1 else 0.0)
        if ch_h > max_h:
            max_h = ch_h
    return total_w, max_h


def _draw_dashed_rect(draw, box: Tuple[int, int, int, int], color: Tuple[int, int, int, int], dash: int = 10, width: int = 2):
    x1, y1, x2, y2 = box
    for x in range(x1, x2, dash * 2):
        draw.line([(x, y1), (min(x + dash, x2), y1)], fill=color, width=width)
        draw.line([(x, y2), (min(x + dash, x2), y2)], fill=color, width=width)
    for y in range(y1, y2, dash * 2):
        draw.line([(x1, y), (x1, min(y + dash, y2))], fill=color, width=width)
        draw.line([(x2, y), (x2, min(y + dash, y2))], fill=color, width=width)


def _overlay_texts_on_standard(
    img_bytes: bytes,
    texts: List[dict],
    width: int,
    height: int,
    show_boxes: bool = True,
) -> bytes:
    """Composite spec['texts'] typography layout previews onto the standard 3D render."""
    if not texts:
        return img_bytes
    from PIL import Image, ImageDraw, ImageFont

    base = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    try:
        badge_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 12)
    except Exception:
        badge_font = ImageFont.load_default()

    for idx, t in enumerate(texts):
        txt = str(t.get("text", "")).strip()
        bbox = t.get("bbox")
        if not txt or not bbox or len(bbox) != 4:
            continue
        x1, y1, x2, y2 = [int(round(v)) for v in bbox]
        bw = max(x2 - x1, 16)
        bh = max(y2 - y1, 16)
        style = str(t.get("style", "serif_thin")).lower()
        layer = str(t.get("layer", "overlay")).lower()
        align = str(t.get("align", "left")).lower()
        tracking_ratio = float(t.get("tracking", 0.14 if style in ("sans_micro", "swiss_thin", "serif_thin") else 0.04))

        # Auto-fit font size inside bbox with padding
        pad_x = max(6, int(bw * 0.02))
        pad_y = max(4, int(bh * 0.12))
        avail_w = max(bw - pad_x * 2, 10)
        avail_h = max(bh - pad_y * 2, 10)

        hi = max(12, int(avail_h * 1.15))
        lo = 8
        best_sz = lo
        while lo <= hi:
            mid = (lo + hi) // 2
            fnt = _resolve_text_font(style, txt, mid)
            tw, th = _measure_tracked_text(draw, txt, fnt, mid * tracking_ratio)
            if tw <= avail_w and th <= avail_h:
                best_sz = mid
                lo = mid + 1
            else:
                hi = mid - 1

        font = _resolve_text_font(style, txt, best_sz)
        tracking_px = best_sz * tracking_ratio
        tw, th = _measure_tracked_text(draw, txt, font, tracking_px)

        if align == "center":
            tx = x1 + (bw - tw) / 2.0
        elif align == "right":
            tx = x2 - pad_x - tw
        else:
            tx = x1 + pad_x
        ty = y1 + (bh - th) / 2.0 - best_sz * 0.12

        is_behind = layer in ("behind_character", "behind", "depth_behind")
        alpha = 155 if is_behind else 235
        rgba = _parse_hex_rgba(t.get("color", "#FFFFFF"), alpha=alpha)

        # Draw guide frame + layer badge
        if show_boxes:
            guide_col = (244, 114, 182, 210) if is_behind else (56, 189, 248, 200)
            fill_tint = (244, 114, 182, 22) if is_behind else (56, 189, 248, 18)
            draw.rectangle([x1, y1, x2, y2], fill=fill_tint)
            _draw_dashed_rect(draw, (x1, y1, x2, y2), guide_col, dash=9, width=2)
            tag = f"T{idx + 1} · {layer} · {style}"
            tbb = draw.textbbox((0, 0), tag, font=badge_font)
            tw_b = (tbb[2] - tbb[0]) + 10
            th_b = (tbb[3] - tbb[1]) + 6
            by = max(2, y1 - th_b - 2)
            draw.rectangle([x1, by, x1 + tw_b, by + th_b], fill=(15, 23, 42, 215), outline=guide_col, width=1)
            draw.text((x1 + 5, by + 2), tag, fill=guide_col, font=badge_font)

        # Render tracked text character-by-character
        cx = tx
        for ch in txt:
            if style == "outline":
                draw.text((cx, ty), ch, font=font, fill=(0, 0, 0, 0), stroke_width=2, stroke_fill=rgba)
            else:
                draw.text((cx, ty), ch, font=font, fill=rgba)
            cbb = draw.textbbox((0, 0), ch, font=font)
            cx += (cbb[2] - cbb[0]) + tracking_px

    out = Image.alpha_composite(base, overlay).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()



def _snap_bbox_16(x1: float, y1: float, x2: float, y2: float, width: int, height: int) -> List[int]:
    """Snap [x1, y1, x2, y2] to 16px grid within [0..width, 0..height], preserving >= 16px span."""
    import math as _m
    max_w = max(16, (int(width) // 16) * 16)
    max_h = max(16, (int(height) // 16) * 16)
    rx1, rx2 = min(float(x1), float(x2)), max(float(x1), float(x2))
    ry1, ry2 = min(float(y1), float(y2)), max(float(y1), float(y2))
    sx1 = max(0, min(max_w - 16, int(round(rx1 / 16.0)) * 16))
    sy1 = max(0, min(max_h - 16, int(round(ry1 / 16.0)) * 16))
    sx2 = max(sx1 + 16, min(max_w, int(round(rx2 / 16.0)) * 16))
    sy2 = max(sy1 + 16, min(max_h, int(round(ry2 / 16.0)) * 16))
    if sx2 - sx1 < 16:
        sx1 = max(0, sx2 - 16)
    if sy2 - sy1 < 16:
        sy1 = max(0, sy2 - 16)
    return [sx1, sy1, sx2, sy2]


def _ensure_z_layers(compiled: dict) -> None:
    """Ensure back-to-front integer z_layer ordering on projected_items and moss_draft_skeleton.items."""
    if not isinstance(compiled, dict):
        return
    proj = compiled.get("projected_items")
    depth_by_id: Dict[str, float] = {}
    if isinstance(proj, list) and proj:
        ranked_proj = sorted(
            enumerate(proj),
            key=lambda kv: (-float(kv[1].get("depth_cam") if kv[1].get("depth_cam") is not None else 0.0), kv[0]),
        )
        for z_idx, (_, pitem) in enumerate(ranked_proj):
            pitem["z_layer"] = z_idx
            pid = pitem.get("id") or pitem.get("name")
            if pid is not None:
                depth_by_id[str(pid)] = float(pitem.get("depth_cam") or 0.0)

    skel = compiled.get("moss_draft_skeleton")
    if isinstance(skel, dict) and isinstance(skel.get("items"), list):
        items = skel["items"]
        if items:
            def _item_depth(it: dict) -> float:
                if it.get("depth") is not None:
                    return float(it["depth"])
                for k in ("id", "name"):
                    if it.get(k) is not None and str(it[k]) in depth_by_id:
                        return depth_by_id[str(it[k])]
                return 0.0

            ranked_items = sorted(enumerate(items), key=lambda kv: (-_item_depth(kv[1]), kv[0]))
            ordered = []
            for z_idx, (_, it) in enumerate(ranked_items):
                it["z_layer"] = z_idx
                ordered.append(it)
            skel["items"] = ordered


def _render_spec_python(
    spec: dict,
    width: int,
    height: int,
    modes: List[str],
    bbox_overlay: bool = True,
    grid: bool = True,
) -> Tuple[dict, Dict[str, bytes]]:
    """Pure-Python 3D perspective projection + PIL wireframe/BBox renderer (zero browser dependency)."""
    import io
    import math as _m
    from PIL import Image, ImageDraw

    spec = _apply_pose_presets(spec)
    spec = _apply_prop_meshes(spec)
    spec = _resolve_spatial_constraints(spec)

    cam = spec.get("camera") or {}
    cpos = [float(v) for v in (cam.get("pos") or [0.0, 1.5, -5.0])]
    ctgt = [float(v) for v in (cam.get("target") or [0.0, 1.0, 0.0])]
    fov_deg = float(cam.get("fov") or 50.0)

    # Build right-handed camera basis looking from cpos -> ctgt (screen +X is viewer's right)
    fx, fy, fz = ctgt[0] - cpos[0], ctgt[1] - cpos[1], ctgt[2] - cpos[2]
    flen = _m.sqrt(fx * fx + fy * fy + fz * fz) or 1.0
    fwd = (fx / flen, fy / flen, fz / flen)
    world_up = (0.0, 1.0, 0.0)
    # right = up x fwd so that camera at z=-5 looking toward +Z has +X pointing right on screen
    rx = world_up[1] * fwd[2] - world_up[2] * fwd[1]
    ry = world_up[2] * fwd[0] - world_up[0] * fwd[2]
    rz = world_up[0] * fwd[1] - world_up[1] * fwd[0]
    rlen = _m.sqrt(rx * rx + ry * ry + rz * rz)
    if rlen < 1e-6:
        right = (1.0, 0.0, 0.0)
    else:
        right = (rx / rlen, ry / rlen, rz / rlen)
    # true up = fwd x right
    ux = fwd[1] * right[2] - fwd[2] * right[1]
    uy = fwd[2] * right[0] - fwd[0] * right[2]
    uz = fwd[0] * right[1] - fwd[1] * right[0]
    up = (ux, uy, uz)

    f_px = (height * 0.5) / _m.tan(_m.radians(max(10.0, min(140.0, fov_deg)) * 0.5))
    cx, cy = width * 0.5, height * 0.5

    def _project_pt(px: float, py: float, pz: float) -> Optional[Tuple[float, float, float]]:
        dx, dy, dz = px - cpos[0], py - cpos[1], pz - cpos[2]
        z_cam = dx * fwd[0] + dy * fwd[1] + dz * fwd[2]
        if z_cam <= 0.05:
            return None
        x_cam = dx * right[0] + dy * right[1] + dz * right[2]
        y_cam = dx * up[0] + dy * up[1] + dz * up[2]
        u = cx + (x_cam / z_cam) * f_px
        v = cy - (y_cam / z_cam) * f_px
        return (u, v, z_cam)

    objects_out = []
    projected_items = []
    skel_items = []
    cx_i, cy_i = width // 2, height // 2

    for idx, o in enumerate(spec.get("objects") or []):
        if not isinstance(o, dict):
            continue
        name = str(o.get("name") or f"obj_{idx + 1}")
        otype = str(o.get("type") or "box")
        ox = float(o.get("x") or 0.0)
        oy = float(o.get("y") or 0.0)
        oz = float(o.get("z") or 0.0)
        sc = float(o.get("scale") or 1.0)
        if otype == "human":
            h_m = float(o["height_cm"]) / 100.0 if o.get("height_cm") else 1.70 * sc
            hx, hy, hz = 0.28 * (h_m / 1.70), h_m, 0.20 * (h_m / 1.70)
            moss_label = "character"
        else:
            hx = float(o.get("sx") or 1.0) * sc * 0.5
            hy = float(o.get("sy") or 1.0) * sc
            hz = float(o.get("sz") or 1.0) * sc * 0.5
            moss_label = "object"

        corners = [
            (ox + sx * hx, oy + sy * hy, oz + sz * hz)
            for sx in (-1.0, 1.0)
            for sy in (0.0, 1.0)
            for sz in (-1.0, 1.0)
        ]
        pts = [p for p in (_project_pt(*c) for c in corners) if p is not None]
        if not pts:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        depth_cam = sum(p[2] for p in pts) / len(pts)
        bb = _snap_bbox_16(min(xs), min(ys), max(xs), max(ys), width, height)
        objects_out.append({
            "id": name,
            "label": name,
            "type": otype,
            "moss_label": moss_label,
            "bbox_xyxy": bb,
            "depth_cam": round(depth_cam, 3),
        })
        projected_items.append({
            "id": name,
            "name": name,
            "label": moss_label,
            "depth_cam": round(depth_cam, 3),
            "bbox": bb,
            "z_layer": None,
        })
        skel_items.append({
            "id": name,
            "name": name,
            "label": moss_label,
            "bbox": bb,
            "depth": round(depth_cam, 3),
            "depth_m": round(depth_cam, 3),
            "compiled_yxyx_centralized": [bb[1] - cy_i, bb[0] - cx_i, bb[3] - cy_i, bb[2] - cx_i],
            "caption": "",
        })

    pitch_deg = round(_m.degrees(_m.asin(max(-1.0, min(1.0, fwd[1])))), 1)
    compiled = {
        "generator": "frustum_preview.py",
        "renderer": "python",
        "width": width,
        "height": height,
        "camera": {
            "pos": cpos,
            "target": ctgt,
            "fov": fov_deg,
            "equiv_focal_mm": round(24.0 / (2.0 * _m.tan(_m.radians(max(10.0, min(140.0, fov_deg)) * 0.5))), 1),
            "height_m": round(cpos[1], 2),
            "pitch_deg": pitch_deg,
            "roll_deg": 0.0,
            "horizon_y_ratio": round(0.5 + fwd[1] * 0.5, 3),
            "projection": "persp",
        },
        "objects": objects_out,
        "projected_items": projected_items,
        "moss_draft_skeleton": {
            "width": width,
            "height": height,
            "bbox_coord_space": "abs",
            "bbox_format": "xyxy",
            "summary": {"caption": ""},
            "items": skel_items,
        },
        "topology_warnings": [],
    }
    _ensure_z_layers(compiled)

    # Render clean PIL PNG
    im = Image.new("RGB", (width, height), (242, 245, 248))
    draw = ImageDraw.Draw(im)
    if grid:
        for gx in range(0, width, 64):
            draw.line([(gx, 0), (gx, height)], fill=(224, 229, 235), width=1)
        for gy in range(0, height, 64):
            draw.line([(0, gy), (width, gy)], fill=(224, 229, 235), width=1)
    if bbox_overlay:
        palette = [(210, 60, 60), (40, 120, 210), (40, 155, 95), (195, 120, 30)]
        for idx, it in enumerate(compiled["moss_draft_skeleton"]["items"]):
            bb = it.get("bbox")
            if isinstance(bb, list) and len(bb) == 4:
                col = palette[idx % len(palette)]
                draw.rectangle(bb, outline=col, width=3)
                draw.text((bb[0] + 4, bb[1] + 4), f"{it.get('name', it.get('label'))} (z={it.get('z_layer', '')})", fill=col)

    buf = io.BytesIO()
    im.save(buf, format="PNG")
    png_bytes = buf.getvalue()
    images = {m: png_bytes for m in modes}
    return compiled, images


def _append_text_items_to_skeleton(compiled: dict, texts: List[dict], width: int, height: int) -> None:
    if not texts:
        return
    import math as _m
    skel = compiled.setdefault("moss_draft_skeleton", {}).setdefault("items", [])
    cx, cy = width // 2, height // 2
    max_w = max(16, (width // 16) * 16)
    max_h = max(16, (height // 16) * 16)
    behind_items = []
    front_items = []
    for idx, t in enumerate(texts):
        txt = str(t.get("text", "")).strip()
        bbox = t.get("bbox")
        if not txt or not bbox or len(bbox) != 4:
            continue
        vals = [float(v) for v in bbox]
        if max(vals) <= 1.0:
            vals = [vals[0] * width, vals[1] * height, vals[2] * width, vals[3] * height]
        rx1, rx2 = min(vals[0], vals[2]), max(vals[0], vals[2])
        ry1, ry2 = min(vals[1], vals[3]), max(vals[1], vals[3])
        x1 = max(0, min(max_w - 16, int(_m.floor(rx1 / 16.0)) * 16))
        y1 = max(0, min(max_h - 16, int(_m.floor(ry1 / 16.0)) * 16))
        x2 = max(x1 + 16, min(max_w, int(_m.ceil(rx2 / 16.0)) * 16))
        y2 = max(y1 + 16, min(max_h, int(_m.ceil(ry2 / 16.0)) * 16))
        layer = str(t.get("layer", "overlay"))
        item = {
            "label": "text",
            "name": f"text_{idx + 1}",
            "text": txt,
            "layer": layer,
            "style": str(t.get("style", "serif_thin")),
            "bbox": [x1, y1, x2, y2],
            "compiled_yxyx_centralized": [y1 - cy, x1 - cx, y2 - cy, x2 - cx],
            "caption": "",
        }
        if layer in ("behind", "behind_character"):
            behind_items.append(item)
        else:
            front_items.append(item)
    if behind_items:
        skel[:0] = behind_items
    if front_items:
        skel.extend(front_items)


def _save_and_report(
    compiled: dict,
    images: Dict[str, bytes],
    spec: dict,
    width: int,
    height: int,
    primary_out: Path,
    out_json: Optional[Path],
    modes: List[str],
) -> None:
    is_swap_workflow = (spec.get("workflow") == "swap")
    extra_warnings = [] if is_swap_workflow else _check_bystander_camera(compiled, spec, width, height)
    extra_warnings.extend(_check_floating_props(compiled, spec, width, height))
    extra_warnings.extend(_check_halo_headroom(compiled, spec, width, height))
    resolved_spec = compiled.pop("_resolved_spec", None) or spec
    world_bounds = compiled.pop("_world_bounds", None)
    part_obbs = compiled.pop("_part_obbs", None)
    if world_bounds or part_obbs:
        extra_warnings.extend(_check_contact_graph(world_bounds or [], resolved_spec, part_obbs=part_obbs))
    if extra_warnings:
        compiled.setdefault("topology_warnings", []).extend(extra_warnings)

    texts = spec.get("texts") or []
    if texts:
        if "standard" in images:
            images["standard"] = _overlay_texts_on_standard(images["standard"], texts, width, height, show_boxes=True)
        _append_text_items_to_skeleton(compiled, texts, width, height)

    primary_out.parent.mkdir(parents=True, exist_ok=True)
    rendered_paths: Dict[str, str] = {}
    for idx, m in enumerate(modes):
        target = primary_out if idx == 0 else primary_out.with_name(f"{primary_out.stem}_{m}{primary_out.suffix}")
        target.write_bytes(images[m])
        rendered_paths[m] = str(target.resolve())

    primary_mode = modes[0]
    compiled["generator"] = "frustum_preview.py"
    compiled["width"] = width
    compiled["height"] = height
    compiled["rendered_png"] = rendered_paths[primary_mode]
    compiled["rendered_png_bytes"] = len(images[primary_mode])
    png_sha = hashlib.sha256(images[primary_mode]).hexdigest()[:16]
    skel_items = (compiled.get("moss_draft_skeleton") or {}).get("items") or []
    skel_sig_payload = json.dumps(
        {"w": width, "h": height, "items": [[it.get("label"), it.get("bbox")] for it in skel_items]},
        separators=(",", ":"),
    ).encode("utf-8")
    compiled["verification"] = {
        "schema_version": "frustum_v2",
        "workflow": "swap" if is_swap_workflow else "standard",
        "png_sha256": png_sha,
        "skeleton_hash": hashlib.sha256(skel_sig_payload).hexdigest()[:16],
        "items_signature": [
            {
                "name": it.get("name"),
                "label": it.get("label"),
                "bbox_xyxy": it.get("bbox"),
                "aspect_ratio": round(
                    (it["bbox"][2] - it["bbox"][0]) / max(1, (it["bbox"][3] - it["bbox"][1])), 3
                ) if len(it.get("bbox") or []) == 4 else None,
            }
            for it in skel_items
        ],
    }
    if len(modes) > 1:
        compiled["rendered_passes"] = rendered_paths

    if out_json:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        with open(out_json, "w", encoding="utf-8") as f:
            json.dump(compiled, f, ensure_ascii=False, indent=2)

    cam = compiled["camera"]
    passes_str = ", ".join(f"{m}->{Path(p).name}" for m, p in rendered_paths.items())
    print(f"Rendered {width}x{height} ({passes_str})")
    print(
        f"Camera: {cam['projection']} | focal~{cam['equiv_focal_mm']}mm | "
        f"h={cam['height_m']}m | pitch={cam['pitch_deg']}° | roll={cam['roll_deg']}° | "
        f"horizon_y={cam['horizon_y_ratio']}"
    )
    print(f"Summary: {compiled.get('composition_summary', '')}")
    if compiled.get("topology_warnings"):
        print("TOPOLOGY WARNINGS:")
        for w_msg in compiled["topology_warnings"]:
            print("  !", w_msg)
    else:
        print("Topology Warnings: 0 (clean)")
    print("Draft Skeleton Items (bg->fg, 16px snapped abs/xyxy):")
    for it in compiled["moss_draft_skeleton"]["items"]:
        tag = f"depth={it['depth_m']}m" if "depth_m" in it else f"layer={it.get('layer', '2d')}"
        print(
            f"  - [{it['label']}] {it['name']} ({tag}) "
            f"abs/xyxy={it['bbox']} | centralized/yxyx={it['compiled_yxyx_centralized']}"
        )


def _build_contact_sheet(
    entries: List[Tuple[str, bytes, dict]],
    out_path: Path,
    cols_override: int = 0,
) -> None:
    """Stitch batch renders into a labeled comparison contact sheet with warning badges."""
    from PIL import Image, ImageDraw, ImageFont

    if not entries:
        return
    n = len(entries)
    if cols_override > 0:
        cols = min(n, cols_override)
    else:
        cols = n if n <= 3 else (2 if n == 4 else (3 if n <= 9 else 4))
    rows = (n + cols - 1) // cols

    tile_w = 640 if cols == 1 else (540 if cols == 2 else (400 if cols == 3 else 320))
    header_h = 34
    pad = 14
    imgs = []
    max_tile_h = 0
    for name, img_bytes, compiled in entries:
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        scale = tile_w / max(im.width, 1)
        th = max(1, int(round(im.height * scale)))
        im = im.resize((tile_w, th), Image.Resampling.LANCZOS)
        max_tile_h = max(max_tile_h, th)
        imgs.append((name, im, compiled))

    cell_w = tile_w
    cell_h = header_h + max_tile_h
    sheet_w = pad + cols * (cell_w + pad)
    sheet_h = pad + rows * (cell_h + pad)
    sheet = Image.new("RGB", (sheet_w, sheet_h), (11, 17, 32))
    draw = ImageDraw.Draw(sheet)

    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 13)
    except Exception:
        font = ImageFont.load_default()

    for idx, (name, im, compiled) in enumerate(imgs):
        r, c = divmod(idx, cols)
        x0 = pad + c * (cell_w + pad)
        y0 = pad + r * (cell_h + pad)

        # Tile border & header background
        draw.rectangle([x0 - 1, y0 - 1, x0 + cell_w + 1, y0 + cell_h + 1], outline=(51, 65, 85), width=1)
        draw.rectangle([x0, y0, x0 + cell_w, y0 + header_h], fill=(15, 23, 42))

        cam = compiled.get("camera") or {}
        warns = compiled.get("topology_warnings") or []
        meta = f"{name}  |  {cam.get('equiv_focal_mm', '?')}mm  P:{cam.get('pitch_deg', 0)}  R:{cam.get('roll_deg', 0)}"
        draw.text((x0 + 8, y0 + 9), meta, fill=(226, 232, 240), font=font)

        if not warns:
            badge = "CLEAN"
            b_col = (16, 185, 129)
        else:
            first_code = warns[0].split(":", 1)[0].strip()
            badge = f"{len(warns)} WARN: {first_code}"
            b_col = (245, 158, 11)
        bbox = draw.textbbox((0, 0), badge, font=font)
        bw = (bbox[2] - bbox[0]) + 14
        bx0 = max(x0 + cell_w - bw - 6, x0 + int(tile_w * 0.56))
        draw.rectangle([bx0, y0 + 5, bx0 + bw, y0 + header_h - 5], fill=b_col)
        draw.text((bx0 + 7, y0 + 9), badge, fill=(15, 23, 42), font=font)

        # Center image vertically if aspect ratios vary across shots
        iy = y0 + header_h + (max_tile_h - im.height) // 2
        sheet.paste(im, (x0, iy))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="PNG")
    print(f"\nContact sheet ({cols}x{rows}, {n} shots) -> {out_path.resolve()}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Render Frustum 3D pre-viz & export MOSS BBox skeleton.")
    parser.add_argument("--spec", default=None, help="Path to single JSON scene spec.")
    parser.add_argument("--out", default=None, help="Output PNG path (single-scene mode).")
    parser.add_argument("--out-json", default=None, help="Optional output JSON path for compiled Frustum layout.")
    parser.add_argument("--batch", nargs="+", default=None, help="Multiple JSON scene spec paths to render in one browser session.")
    parser.add_argument("--out-dir", default=None, help="Output directory for --batch mode.")
    parser.add_argument("--write-json", action="store_true", help="In --batch mode, also write <stem>_layout.json for each spec.")
    parser.add_argument("--contact-sheet", default=None, help="Optional PNG path to stitch a side-by-side contact sheet in --batch mode.")
    parser.add_argument("--cols", type=int, default=0, help="Columns for --contact-sheet (0=auto: 3x1 strip for 3 shots, <=1280px wide).")
    parser.add_argument("--html", default=None, help="Optional explicit path to frustum_3d_moss.html.")
    parser.add_argument("--width", type=int, default=None, help="Canvas width (16-multiple; overrides spec.width).")
    parser.add_argument("--height", type=int, default=None, help="Canvas height (16-multiple; overrides spec.height).")
    parser.add_argument("--mode", default="standard", choices=list(VALID_MODES), help="Single render mode.")
    parser.add_argument("--modes", default=None, help="Comma-separated multi-pass render modes (e.g. standard,depth,lineart).")
    parser.add_argument("--no-bbox", action="store_true", help="Disable BBox overlay on standard render.")
    parser.add_argument("--no-grid", action="store_true", help="Disable perspective grid lines.")
    parser.add_argument("--list-presets", action="store_true", help="List built-in pose_preset names and exit.")
    parser.add_argument("--renderer", choices=("auto", "browser", "python"), default="auto",
                        help="Render backend: auto (default), browser (headless Chrome), or python (pure-Python PIL fallback).")
    args = parser.parse_args()

    if args.list_presets:
        print("Built-in pose_preset library (combine with mirror_pose: true and/or joints overrides):")
        for k, v in POSE_PRESETS.items():
            print(f"  - {k:18s} : {v['desc']}")
        return 0

    if not args.batch and (not args.spec or not args.out):
        parser.error("Provide either --spec and --out, or --batch and --out-dir.")
    if args.batch and not args.out_dir:
        parser.error("--batch requires --out-dir.")

    try:
        modes = _parse_modes(args.mode, args.modes)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    jobs: List[Tuple[Path, dict, int, int, Path, Optional[Path]]] = []
    if args.batch:
        out_dir = Path(args.out_dir).resolve()
        for sp in args.batch:
            spec_path = Path(sp)
            with open(spec_path, "r", encoding="utf-8") as f:
                spec = json.load(f)
            w = args.width or int(spec.get("width", 1280))
            h = args.height or int(spec.get("height", 896))
            out_png = out_dir / f"{spec_path.stem}.png"
            out_js = (out_dir / f"{spec_path.stem}_layout.json") if args.write_json else None
            jobs.append((spec_path, spec, w, h, out_png, out_js))
    else:
        spec_path = Path(args.spec)
        with open(spec_path, "r", encoding="utf-8") as f:
            spec = json.load(f)
        w = args.width or int(spec.get("width", 1280))
        h = args.height or int(spec.get("height", 896))
        out_js = Path(args.out_json) if args.out_json else None
        jobs.append((spec_path, spec, w, h, Path(args.out).resolve(), out_js))

    for spec_path, _sp, jw, jh, _op, _oj in jobs:
        if jw < 16 or jh < 16 or jw % 16 != 0 or jh % 16 != 0:
            print(f"Error: {spec_path.name}: width and height must be positive multiples of 16 (got {jw}x{jh})", file=sys.stderr)
            return 2
    sheet_entries: List[Tuple[str, bytes, dict]] = []
    use_python = (args.renderer == "python")
    html_path = None if use_python else _resolve_html_path(args.html)
    if not use_python and not html_path:
        if args.renderer == "browser":
            print("Error: Frustum HTML not found. Pass --html path/to/frustum_3d_moss.html.", file=sys.stderr)
            return 1
        print("[WARN · Frustum Fallback] 未检测到 HTML/Chromium 后端，已回退纯 Python 线框投影（不含穿模/CoM/关节级 3D 检查）。", file=sys.stderr)
        use_python = True

    if use_python:
        for idx, (spec_path, spec, w, h, out_png, out_js) in enumerate(jobs):
            if len(jobs) > 1:
                print(f"\n[{idx + 1}/{len(jobs)}] === {spec_path.name} ===")
            compiled, images = _render_spec_python(
                spec=spec,
                width=w,
                height=h,
                modes=modes,
                bbox_overlay=not args.no_bbox,
                grid=not args.no_grid,
            )
            _save_and_report(compiled, images, spec, w, h, out_png, out_js, modes)
            sheet_entries.append((spec_path.stem, images[modes[0]], compiled))
    else:
        max_w = max(j[2] for j in jobs)
        max_h = max(j[3] for j in jobs)
        offline_html = _prepare_offline_html(html_path)
        with FrustumSession(offline_html, max_w=max_w, max_h=max_h) as session:
            for idx, (spec_path, spec, w, h, out_png, out_js) in enumerate(jobs):
                if len(jobs) > 1:
                    print(f"\n[{idx + 1}/{len(jobs)}] === {spec_path.name} ===")
                compiled, images = session.render_spec(
                    spec=spec,
                    width=w,
                    height=h,
                    modes=modes,
                    bbox_overlay=not args.no_bbox,
                    grid=not args.no_grid,
                )
                _save_and_report(compiled, images, spec, w, h, out_png, out_js, modes)
                sheet_entries.append((spec_path.stem, images[modes[0]], compiled))

    if args.contact_sheet:
        _build_contact_sheet(sheet_entries, Path(args.contact_sheet), cols_override=args.cols)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())