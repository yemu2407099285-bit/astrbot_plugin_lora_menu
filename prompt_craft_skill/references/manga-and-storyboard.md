# 漫画分镜与连续镜头规范（Manga & Storyboard · v11.0）

> 专用于单页多格漫画、双联/四格、连续分镜脚本与跨格一致性控制（MOSS 轨编译必传 `--intent manga` 或 `storyboard`）。

## 一、MOSS Layout 多格布局与破格规则（消除叠框冲突）

- **画幅推荐（M/L 档 · 32px 对齐）**：双联横/竖走 **M 档**（`1024x1280` / `1280x960`）；多格竖版漫画页走 **L 档**（`1024x1536` / `1088x1440`）；四格竖条 `832x1664`。
- **标准格边界（零重叠 + `24–32px` Gutter）**：在 `summary.caption` 首句锁定媒介与排布（如 `Black-and-white Japanese manga page on off-white paper with crisp 2pt black ink panel borders and clean white gutters`），每格建独立 `object` 容器框（`z_layer: "bg"`），格间留 **`24–32px`**（16px 对齐）净白/实色 gutter，**相邻标准分镜格 BBox 严禁重叠**；各格人物 `character` BBox 严格收在所属格内。
- **破格出框（Pop-Out，与标准零重叠解耦）**：需要人物手、武器或头发冲出黑框压在白边上时，**保持底层 panel 容器 BBox 互不重叠**，仅在 `summary.caption` 写明跨槽动作（`panel 3 breaks its top-right border as the outstretched hand overlaps the white gutter`），必要时为冲出格外的局部肢体/道具单独建一个前景 `object` 框（`z_layer: "fg"`）并过 `lint.py` 校验，避免两格容器互吞。
- **气泡与网点**：气泡内文字极简（1–3 词英文或 `!?`、`...`），长对白写 `empty clean white speech bubble` 留给后期嵌字；黑白日漫用 `screentone shading`、`sharp speed lines converging toward the focal point`、`solid black ink fill` 保持干脆对比。

## 二、强制连续性锁块（Continuity Lock · 跨格逐字复写）

并行 BBox 注意力下**严禁写 `same character as panel 1`**——写词前先冻结以下 4 项并在每一格逐字复写：
1. **核验身份 3 锚点**：锁定 `[发型发色/外观轮廓 + 标志配饰/服饰 + 关键视觉特征]` 逐格原样复用，禁同义改写（若为动漫/游戏 IP 角色，按 `references/anime-ip-pack.md` 先查 `user:danbooru-db` 核验）。
2. **服装与战损状态**：衣领/袖口/饰品及湿渍、划痕、披风破损状态跨格保持一致。
3. **持物手性与 180° 轴线**：第一格右手持杯面向画右，后续切特写须延续右手与画右矢量，严禁无动机越轴。
4. **共享主光与色盘轴**：同一场戏共享统一光源方向与色温色盘（除非刻意表现时间推移或昼夜反转）。

## 三、双联与四格节奏模板（显式阅读顺序：`LTR` / `RTL` / `top-to-bottom`）

- **双联对比（2-Panel Diptych · `top-to-bottom` 或 `LTR`）**：
  - `Panel 1（建立/静势）`：中景或远景建立空间、天气与初始微表情；
  - `Panel 2（反转/近景反应）`：切近景或特写，保留 4 项连续性锁，仅切换 1–2 项受控变量（微表情三元组 / 手势落点 / 视线方向）。
- **经典四格（4-Panel Beat · `top-to-bottom` 竖条或 `2x2` `LTR`/`RTL`）**：
  - `Panel 1（起 · Establish）`：远/中景交代环境与人物站位；
  - `Panel 2（承 · Advance）`：中近景推进动作或对话张力；
  - `Panel 3（转 · Focus）`：手部/眼神/关键道具特写制造悬念或转折；
  - `Panel 4（合 · Payoff）`：拉远或大留白定格余韵/反差冷幽默。

### 跨格防漂移 4 项速查
- [ ] 阅读顺序（`LTR` / `RTL` / `top-to-bottom`）已在 `summary` 写明，且格间 gutter `24–32px` 互不重叠；
- [ ] 同角色 3 锚点与服装状态在每一格 `caption` 逐字一致，零 `same character` 偷懒写法；
- [ ] 道具手性与 180° 朝向跨格连贯，相邻格至少有 1 项清晰景别或表情变化；
- [ ] 编译命令已带 `--intent manga`。

## 四、非 MOSS 多格适配速查（详情见 `references/multi-engine-guide.md`）

- **Gemini / Flux**：单段自然语言按阅读顺序显式编号 `Top panel:` / `Bottom panel:`（或 `Upper-left panel:`），每格复写角色 3 锚点与白色 gutter，气泡短词用英文双引号 `"..."`。
- **NovelAI / Anima**：优先按单格分图生成再拼页（防止单页多格互相克隆串脸）；若单张双联，NovelAI 用 `2koma` + 角色位置分格，Anima 严控 ≤200 token 且禁 `BREAK`。
