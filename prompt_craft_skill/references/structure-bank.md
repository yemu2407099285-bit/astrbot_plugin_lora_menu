# 双层骨架库与四维智能召回指南（Structure Bank · v11.0）

> 平时从零创作按需使用：可盲抽破冰（`ignite_roll.py`），也可按当前命题的 **情绪氛围 + 构图画幅 + 镜头角度 + 光照** 自动从 双层骨架库中捞出最对味的 2–3 套参考（`bank_manage.py recall`）。

## 一、双层库结构与 5 字段极简入库

- **内置轻种子层**（`references/starter_bank.json`，45 套只读受保护，零原图零 IP，含 36 条带 `explicit-medium` 标签的旧媒介种子）
- **个人养成层**（`references/user_bank.json`，私人审美沉淀槽；公开发行版为空数组 `[]`）
- **极简 5 必填字段**：`id`（自动分配 `U##`）、`title`、`lane`（`story`/`film`/`graphic`/`concept`/`spatial`/`light`）、`caption_blueprint`（彻底去角色，必含 `[SUBJECT_1]` 或 `[SUBJECT_GROUP]`）、`tags`（非空数组）。可选扩展：`canvas`/`size`、`spatial_slots`、`rating`（1–5）、`uses`。

## 二、四维自动召回（按情绪 / 构图 / 镜头角度 / 光照）

不唯打分论——优先按四维分类匹配最契合当前画面的骨架结构，仅在四维得分相近时轻微参考 `rating` 与使用频次：

```bash
# 按四维条件召回 Top 3（--style-free 自动避开 explicit-medium 旧媒介种子）
python3 -B scripts/bank_manage.py recall --mood 孤寂 --composition 留白 --angle 俯拍 --lighting 雨夜 --aspect portrait --style-free --top 3
# 也可直接传自然语言短语自动拆词匹配
python3 -B scripts/bank_manage.py recall --query "雨夜便利店门口发呆，低角度大留白" --style-free --top 3 --json
```

- **四维内置中英映射**：
  1. **情绪氛围（`--mood`）**：孤寂/静谧、松弛/日常、悬疑/压迫、荒诞/反差、热烈/动感、怀旧/余温。
  2. **构图画幅（`--composition` / `--aspect`）**：留白/极简、框中框/前景遮挡、居中对称、大字海报、多格拼贴、竖/横/方/超宽。
  3. **镜头角度（`--angle`）**：平视、低仰拍、高俯拍、贴地广角、鱼眼、背影/侧影、特写/远景。
  4. **光照时段（`--lighting`）**：阴天漫射、雨夜霓虹/荧光、黄昏逆光、烈日硬影、室内冷暖对冲、硬闪。

## 三、盲抽与维护速查（完整参数见 `--help`）

- **盲抽破冰**：`ignite_roll.py --lane <story|perspective|skeleton|matrix> --count 3 [--weighted] [--collide] [--exclude-tag explicit-medium]`
- **脱敏入库（仅用户确认过关 + 全 PASS 且 `>= 8.0` 后）**：`bank_manage.py desensitize` → `add`；日常体检与清洗用 `validate` / `migrate --dry-run` / `export-public`。
