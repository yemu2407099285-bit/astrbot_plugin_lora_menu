---
name: prompt-craft
description: AI 绘画多引擎工程后端（v11.0）。MOSS-Image 全链路（含字/海报强制 Spatial JSON、S/M/L 32px 画幅、去画风反推、3D 视锥、归档微创、避坑、批量）+ 轻量五引擎格式转换与独立小 Skill 扩展钩子。协同 4+1 退让后端（不占名额）；独立启内置导演与 6 簇引导。跳过电商/UI/CAD/医学/VI/二维码。
---
# prompt-craft v11.0

**核心契约（引导性原则，硬门禁仅限 §1.3）**：
- **按需加载 `≤ 3` 篇**：超限裁切——① `海报+IP`：留 `references/moss-layout.md` + `references/anime-ip-pack.md` + 1 专精卡；② `--swap`+IP+微观：留 `references/moss-layout.md` + `references/reverse-engineer.md` + `references/micro-anatomy.md`（IP 优先查 `user:danbooru-db`，审图延至出图后）。
- **前台交付**：仅交大白话成品 + 1 句引导（十指结印等上限可提示切 ControlNet/图生图）。
- **首轮质感**：单/批首轮拉满质感与物理锚点。

> **4+1 双向交接与路由追踪**：
> - **协同（4+1 激活）**：创意归 4+1（`L1 > L2 > L3 > L4`，并发 `≤ 2`，不占名额）；跳过 `references/director-core.md`/`references/aesthetic-craft.md`/`references/directing-tensions.md`，保留 `references/east-asian-poster.md`/`references/kinetic-type-poster.md`/`references/cinematic-lighting.md`，直跳 §1.3。
> - **独立（无 4+1 或盲抽/管库）**：走 §1.1–1.3 按需启兜底卡（双层骨架库可按四维自动召回）。
> - **`[ROUTE TRACE]`（默认静默）**：仅 `路由追踪`/`路由调试`/`debug routing`/`--trace` 时置顶输出 `≤ 6` 行。

## 1. 执行流与检查点（硬门禁仅限 §1.3）

1. **首次建档 · 引导对齐 × 沙漏立骨（独立模式）**：
   - **首次启用与主动推卡片**：检测到新用户无个人审美档（或点名“怎么用/做审美问卷/重测审美”）时，按需读 `references/onboarding-aesthetic.md` 发 3 行上手指南并主动推 3 轮×3 题 9 维审美卡片（带明确生图任务直来时先完活再轻邀）；所有互动引导在支持卡片工具的环境一律**主动调用选择卡片**，纯文本环境自动降级为极简编号选项。
   - **两轮互动卡片（双气口点火 · 创意阶段禁拿“怕翻车”当刹车）**：从零创作且未给满画面时 → **第 1 轮**只定心动瞬间与角色（混搭**呼吸感抓拍**与**白日梦概念**两种气口，占满 5 项有体温的具体画面、不提前框死机位光色，多图开多选、无标签且去画风）；**第 2 轮**围绕已选瞬间现生 4 种果断景别/体感机位与 4 种极端主色光影偏爱（详 `references/director-core.md` §一）。
   - **选后 5 行便签（2 收窄 → 2 回填 → 1 排雷，用完即弃）**：收完两轮卡片后、动笔写词前，严格按序现生 5 行一次性便签：① 最偏爱的那半秒砍杂物 → ② 顺势放法 → ③ 1–2 个托戏衬托物、生活毛边与姿态重心 → ④ 明暗立面禁平光 → ⑤ 物理排雷与双向景别裁剪（藏灯 / 防穿模简手部且纯背影禁胸前词 / 远景砍瞳色、近景砍腰下 / 前后景三维与光影焊死 / 远景小道具锁尺寸且干场景禁水波词）；MOSS 单/批均默认按批量节点格式（`### Title | WxH` + 单行 JSON）交付（详 `references/director-core.md` §一）。
   - **跳过直出**：有参考图/三项齐/要求直出时，按 `references/director-core.md` **沙漏三步**成稿，**默认 100% 去画风**（画中画局部放行）、光源藏画外；可按需用 `bank_manage.py recall` 按情绪/构图/角度/光照捞参考。
   - **检查点**：引擎已定（默认 `MOSS-Image`）；已对齐或直出。
2. **加载底座（独立）**：读 `references/director-core.md` + `references/genre-playbooks.md` 1 簇或 `references/directing-tensions.md`；海报避占位小字；微调只改目标句。
   - **检查点**：参考卡 `≤ 3` 篇；MOSS/自然语言轨避空洞画风前缀与 `best quality/masterpiece`。
3. **按引擎硬隔离分轨交付**：
   - **硬隔离红线**：「零 `"`/单行/`≤ 130 words` Light/MOSS 门禁/16px JSON」**仅限 MOSS-Image**。**止损**：门禁非 0 最多返修 2 轮（Tier B→A），仍 FAIL 停机报告。
   - **3a. `MOSS-Light`（纯无字、无平面元素且无反先验强定位）**：`scripts/lint.py --mode light` 与 `scripts/deliver_prompt.py --mode light` 均退出码 `0` 输出 `[GATE PASS · LIGHT]`；单行、零 `"`、`≤ 130 words`。
   - **3b. `MOSS-Spatial` / `MOSS-TierA-3D`（多人、文字/海报、`--swap`、反先验微动作/强位置控制）**：
     - **加载（`≤ 3` 篇）**：必读 `references/moss-layout.md`；反推/`--swap` 读 `references/reverse-engineer.md`；特写表情/手脚按需读 `references/micro-anatomy.md`；涉 IP 读 `references/anime-ip-pack.md`（超限按顶部裁切；审图再读 `references/critique-and-rules.md`）。
     - **反推**：**100% 去画风**——三处零画风/媒介词（复刻传 `--intent keep_style`；画中画见 `references/reverse-engineer.md` §二.1）；锁四大物理支柱。
     - **画幅/3D**：16px 硬底；S/M/L 32px（含 `3x3`–`3x7`）及 Tier A/B 以 `references/moss-layout.md` §一–§二 为准；微创加 `--lock-against <orig.json>`。
     - **硬门禁**：`scripts/lint.py` 与 `scripts/deliver_prompt.py --mode spatial` 均退出码 `0` 输出 `[GATE PASS]`；Tier A 已视觉验收 `3d.png`（前景占画高偏差 `<= 15%` 且顶部无裁切）。
   - **3c. MOSS 批量与差分返修（4–10 张）**：`scripts/batch_deliver.py` 退出码 `0`（ASCII `### Title | WxH` 头、同批统一模式/分辨率、零 `"`、零硬换行）；局部返修经 `scripts/draft_archive.py find` + `--fix-ids`。
   - **3d. 无脚本降级**：① 零未转义 `"`；② 外层单行（`items[].text` 允 `\n`）；③ `summary.meta` 自然语言；④ 正向禁 `no/without/don't`（无字海报尾豁免 `clean graphic composition with no text, no credits, no logos`）；⑤ 含字/海报必 16px Spatial JSON。
   - **3e. 非 MOSS 五引擎（轻量格式转换）**：读 `references/multi-engine-guide.md`（IP 查 `user:danbooru-db` 按轨转写；若已装对应引擎独立小 Skill 则优先交其处理）。**硬门禁**：零 MOSS 泄漏/脚本/16px JSON（可用 `scripts/non_moss_check.py` 快检）。
   - **存库（仅用户确认过关 + 全 PASS 且 `>= 8.0` 后）**：`scripts/bank_manage.py desensitize` → `add` 写入 `references/user_bank.json`（退出码 `0`）。

## 2. 隐形路由表（自然语言 → 后台轨道，禁让用户敲 CLI）

| 用户自然语言口令 | 后台轨道 / 动作（CLI 见 §4，参考卡见 §3） |
|---|---|
| 纯无字常规单图（未点名引擎、无反先验强定位） | 3a MOSS Light（默认 S 档 `~1.0M px`） |
| 点名 Gemini / Flux / Midjourney / NovelAI / Anima | 3e 五引擎轻量格式转换（跳过 MOSS 门禁） |
| 贴图反推 / 单张或批量换角（4–10 张） | 3b/3c MOSS Spatial（`--swap` 去画风默认 + 四大物理对齐 + 归档） |
| “第 2、4 张崩了，其他别动” | 归档回溯 + `--lock-against` + 批量 `--fix-ids 2,4` |
| “盲抽灵感” / “找构图参考” / “过关存库” | 四维召回（`recall`）/ 盲抽 / 脱敏入库 |
| “实验模式 / 摸上限” / “多格漫画” | 透传 `--lab` / `--intent manga`（L 档画幅） |
| 含文字 / 东亚实拍海报 / 潮流大字 / 平面元素 | MOSS 强制 3b Tier-A 3D 预演 + Spatial；非 MOSS 走 3e |
| 首次使用 / “怎么用” / “做审美问卷/重测审美” | 按需读 `references/onboarding-aesthetic.md`，发上手指南并主动推 9 维审美卡片 |
| 路由追踪元指令 | 见顶部 `[ROUTE TRACE]` 契约 |

## 3. 条件触发参考卡

| 触发条件 | 读取模块 |
|---|---|
| 独立兜底：从零写词 / 6 大簇题材 / 题材张力 / 材质质感 | `references/director-core.md` / `references/genre-playbooks.md` / `references/directing-tensions.md` / `references/aesthetic-craft.md` |
| 实战三专精（独立与 4+1 通用）：东亚海报 / 潮流大字 / 电影自然光 | `references/east-asian-poster.md` / `references/kinetic-type-poster.md` / `references/cinematic-lighting.md` |
| 5 档 27 镜透视强度阶梯 / 骨架库与四维智能召回 | `references/perspectives-27.md` / `references/structure-bank.md` |
| MOSS 空间 JSON / S-M-L 与多格画幅 SSOT / Tier A-B 路由 | `references/moss-layout.md` |
| 五引擎轻量格式转换与独立小 Skill 钩子 | `references/multi-engine-guide.md` |
| 贴图反推 / 换角（`--swap`） | `references/reverse-engineer.md` + `references/moss-layout.md` |
| 特写表情 / 手势持物 / 脚趾袜材微观控制（按需加载） | `references/micro-anatomy.md` |
| 二次元/游戏 IP 核验 / 多格漫画 / 审图分诊 | `references/anime-ip-pack.md` / `references/manga-and-storyboard.md` / `references/critique-and-rules.md` |
| 新手首次启用 / 9 维个人审美建档与主动推卡协议 | `references/onboarding-aesthetic.md` |

## 4. 后台 CLI 契约（加 `-B`；低频脚本详参 `--help`，更新跑 `health_check.py` 验 0 FAIL）
```bash
python3 -B scripts/lint.py draft.json [--mode {auto,light,spatial}] [--frustum layout.json] [--swap] [--intent INTENT] [--lab]
python3 -B scripts/frustum_preview.py --spec scene_3d.json --out 3d.png --out-json layout.json
python3 -B scripts/deliver_prompt.py draft.json --mode {light,spatial} [--swap --intent INTENT --frustum-json layout.json --preview prev.png --lock-against orig.json] --output out.txt
python3 -B scripts/batch_deliver.py <inputs...> [--from-archive ID] [--mode {auto,light,spatial}] [--swap] [--fix-ids 1,3-5] [--output FILE]
# 低频工具（全参见 --help）：scripts/draft_archive.py | scripts/pitfall_ledger.py | scripts/ignite_roll.py (--collide/--exclude-tag)
# 骨架库与快检：scripts/bank_manage.py <recall|stats|validate|add|desensitize|migrate> | scripts/non_moss_check.py --engine {anima,novelai,gemini,flux,mj} | scripts/health_check.py
```
