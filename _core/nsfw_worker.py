"""Local ONNX NSFW batch classifier for astrbot_plugin_lora_menu gallery.

Reads a JSON payload from stdin:
  {"model": ".../nsfwjs.onnx", "items": [{"rel": "...", "file": "...", "thumb": "..."}]}

Outputs newline-delimited JSON progress records to stdout:
  {"type": "batch", "done": 16, "total": 100, "results": [{"rel": "...", "score": 0.8123}]}
  {"type": "done", "done": 100, "total": 100, "errors": 0}
"""

from __future__ import annotations

import json
import os
import sys

import numpy as np
import onnxruntime as ort
from PIL import Image


def load_rgb_224(item: dict) -> np.ndarray | None:
    for key in ("thumb", "file"):
        p = item.get(key) or ""
        if not p or not os.path.isfile(p):
            continue
        try:
            with Image.open(p) as im:
                im = im.convert("RGB").resize((224, 224), Image.BILINEAR)
                return np.asarray(im, dtype=np.float32) / 255.0
        except Exception:
            continue
    return None


def main() -> int:
    raw = sys.stdin.read()
    if not raw.strip():
        print(json.dumps({"type": "error", "error": "empty input"}), flush=True)
        return 1
    payload = json.loads(raw)
    model_path = str(payload.get("model") or "")
    items = payload.get("items") or []
    batch_size = max(1, min(64, int(payload.get("batch_size") or 16)))
    if not model_path or not os.path.isfile(model_path):
        print(json.dumps({"type": "error", "error": f"model not found: {model_path}"}), flush=True)
        return 1

    sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
    in_meta = sess.get_inputs()[0]
    in_name = in_meta.name
    nhwc = len(in_meta.shape) == 4 and in_meta.shape[-1] == 3

    total = len(items)
    done = 0
    errors = 0

    for start in range(0, total, batch_size):
        chunk = items[start : start + batch_size]
        valid_rels: list[str] = []
        arrays: list[np.ndarray] = []
        results = []
        for it in chunk:
            arr = load_rgb_224(it)
            if arr is None:
                errors += 1
                done += 1
                results.append({"rel": str(it["rel"]), "score": None})
                continue
            valid_rels.append(str(it["rel"]))
            arrays.append(arr)


        if arrays:
            try:
                x = np.stack(arrays, axis=0)
                if not nhwc:
                    x = np.transpose(x, (0, 3, 1, 2))
                preds = sess.run(None, {in_name: x})[0]
                # NSFWJS MobileNetV2 class order: [drawings, hentai, neutral, porn, sexy]
                for rel, row in zip(valid_rels, preds):
                    if len(row) >= 5:
                        score = float(row[1]) + float(row[3]) + float(row[4])
                    elif len(row) >= 2:
                        score = float(row[1])
                    else:
                        score = float(row[0])
                    if not np.isfinite(score):
                        results.append({"rel": rel, "score": None})
                        continue
                    score = max(0.0, min(1.0, score))
                    results.append({"rel": rel, "score": round(score, 4)})
            except Exception:
                errors += len(valid_rels)
                results.extend({"rel": rel, "score": None} for rel in valid_rels)

            done += len(valid_rels)

        print(
            json.dumps({"type": "batch", "done": done, "total": total, "results": results}, ensure_ascii=False),
            flush=True,
        )

    print(json.dumps({"type": "done", "done": done, "total": total, "errors": errors}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
