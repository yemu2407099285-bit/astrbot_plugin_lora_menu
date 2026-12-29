# 多引擎极简格式转换表（Multi-Engine Guide · v11.0）

> **定位**：本 Skill 以 **MOSS-Image** 为核心重工业后端；其余 5 引擎在本卡仅做**一句话格式转换与防炸底线**（**硬隔离**：零 MOSS 单行/零 `"`/16px JSON 规则泄漏，不调 MOSS 门禁脚本）。若单一引擎未来需深度工作流（规则 `> ~1.5KB`），拆为独立小 Skill 并在此挂路由指针。

## 一、一句话格式转换总表

| 引擎 | 核心格式与字数 | 必守防炸底线 | 改图/多角色抓手 |
|---|---|---|---|
| **Gemini / Nano Banana** | 自然英文段落，场景/光影/主体连写 | 保留精确文字双引号 `"TEXT"`；禁 MOSS JSON | 改图首句锁边界：`Keep the original ... exactly unchanged; replace only ...` |
| **Flux（Pro / Dev / Kontext）** | 80–160 词英文摄影/美术自然语言 | 保留 `"TEXT"`；**严禁** `masterpiece / 8k / best quality` | Kontext 写编辑指令 + keep-list，禁重写未改区域 |
| **Midjourney v6 / v7** | 40–90 词短语 + 尾部参数（`--ar --s --raw`） | 保留 `"TEXT"`；`--no` 放尾部；勿堆砌长从句 | `--sref` 锁影调 + `--cref --cw 80`（v6）/ v7 角色参考 |
| **NovelAI v4.5 / v5** | `[Base Prompt]` + `[Character 1..N]` + `[UC]` | **禁 `{}`/`[]` 权重括号**，一律用 `1.2::词::`（`::` 必须成对）；必须带 `[UC]` | 多人用 5×5 位置 + **角色互斥 UC 防火墙**（将 B 的发服写入 A 的 UC） |
| **Anima（Qwen3 0.6B+2B）** | 短 Danbooru 标签 + 1 句简短自然语言尾句 | **严禁 `BREAK`**；正向上限 `≤ 200 tokens`（硬上限 `300`）；尾句勿重复角色名；Base 留 `score_7` / `score_1..3`，Aesthetic/Turbo 删净 `score_*` | 单人 img2img（denoise 0.45–0.65）；多人用 `Attention Couple` / `Regional Conditioning` |

## 二、角色特征核验与防串台原则

- **IP 角色特征唯一来源**：涉及二次元/游戏角色时，一律先查 `user:danbooru-db` 核验发色、瞳色、泪痣、耳翼、光环等硬特征，绝不凭记忆编造。
- **跨轨翻译铁律**：查出的英文 Danbooru 标准 tag——喂给 **Anima / NovelAI** 可直接使用（转义括号如 `name \(series\)`）；喂给 **MOSS / Gemini / Flux** 时**必须转写成自然语言物理描写**，并剔除 `anime`、`cel-shaded` 等画风词。
- **轻量静态快检**：生成非 MOSS 提示词后，可按需运行 `scripts/non_moss_check.py --engine {anima,novelai,gemini,flux,mj}` 拦截 MOSS 字段泄漏与 Anima/NovelAI 语法硬伤。

> **独立小 Skill 扩展钩子**：若用户已安装对应引擎的专项小 Skill，直接交由该小 Skill 主导引擎细节，本卡仅提供导演构图与 `danbooru-db` 角色核验衔接。
