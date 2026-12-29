# 贴图反推与换角工程规范（Reverse-Engineer · v11.0）

> 默认走 MOSS Spatial（非 MOSS 改图换角走 `references/multi-engine-guide.md`；IP 角色按需加读 `references/anime-ip-pack.md`）。

## 一、3D 视锥预演与回溯增量（完整路由见 `references/moss-layout.md` §一，CLI 见 `SKILL.md` §4）

- **Tier A 验收增量**：跑完 `frustum_preview.py` 后肉眼验收 `3d.png`（前景主体占画高偏差 `<= 15%` 且顶部延展物无裁切），再过 `deliver_prompt.py --mode spatial --swap --frustum-json layout.json`（校验 3D 指纹与 `IoU >= 0.55`）。
- **Tier B 与升级熔断**：常规单人或批量连发中，若夹杂 1–2 张强遮挡/极端透视则仅那几张切 Tier A；Tier B 首轮若主体压扁、遮挡错乱或透视漂移，局部返修立即升级 Tier A 补跑 3D 锁坐标。
- **崩图回溯顺序**：`draft_archive.py find` → `draft_archive.py lock-diff --strict` → `batch_deliver.py --fix-ids`。

## 二、100% 去画风默认（Style-Free Default）与坐标换算

### 1. 100% Style-Free Default（默认零画风词 · 全 Skill 禁词 SSOT）
- **核心原则**：反推/`--swap` 默认把画风、笔触、颗粒与影调风格 **100% 交还本地底模与 LoRA**。`summary.caption`、`summary.meta` 与 `items[].caption` 三处**一律 0 画风/媒介词**，只写物理构图、光照、站位姿态、空间层序、材质与身份特征。
- **全字段硬禁词类**：画风/流派（`anime style` / `manga style` / `art movement`）、媒介与胶片（`photograph` / `photography` / `35mm` / `analog film` / `film grain` / `cinematic still`）、插画与绘画（`illustration` / `digital painting` / `oil painting` / `watercolor` / `gouache` / `painterly` / `brushstrokes`）、赛璐璐与线稿（`cel-shaded` / `ink linework` / `lineart` / `flat color fills` / `game key visual`）、3D/写实渲染词（`photorealistic` / `3d render` / `pores` / `dewy skin`）。
- **放行边界**：仅当用户**显式要求连画风/媒介一起复刻**时传 `--intent keep_style`（原图自带颗粒/笔触不自动豁免）；若画面物理内部嵌有异质画中画媒介（如写实场景里的 1-bit/8-bit 像素屏），仅在该物体边界内局部描述屏幕像素特征，不污染全局。
- **准空间落点词**：允许用于锚定明暗截止线（不带肤质/画风修饰），例：`shadow cutoff across brow, cheek, nose ridge, jaw, forearms, and skirt`。

### 2. 坐标与比例换算（S/M/L 画幅表见 `references/moss-layout.md` §二）
- 常规 1–2 主体优先 S 档 `~1.0M px`，按复杂度再升 M/L 档。所有百分比坐标按 `round(pct * dim / 16) * 16` 换算并钳位至 `[0, dim]`；站立人物框比保持 `1:2.2`–`1:2.8` 防压扁。

## 三、四大硬物理对齐支柱（动笔前逐项核对）

### (a) 光照对齐（Lighting Alignment · 进阶见 `references/cinematic-lighting.md`）
- **主光方位与光质**：以 `viewer's left/right/top` 钉死唯一主导光源方向及硬直射/柔散射光质（避免凭空叠冲突第二主光）。
- **明暗截止线精确落点**：直写每条 `character`/`object`（不只在 `summary` 写光照），指明脸/身/物面的明暗分界（如 `shadow cutoff across brow, nose ridge, left cheek, torso, and skirt`）。
- **投射阴影方向**：写清人物、道具与地面的 `cast shadow` 延伸象限，落地部位锁紧贴 `tight contact shadow`。
- **逆光/冲光/过曝**：如实直写物理曝光现象（`blown-out overexposed white sky`、`veiling glare`、`underexposed backlit subject`、`crushed dark doorway frame`）；强逆光补 `milky veiling glare washing across face and clothes` 破贴纸感；主动复刻冲光/过曝传 `--intent blown,leak`。
- **色温一致性**：冷调阴雨/蓝调走统一冷漫射，无实景暖灯不给受光面叠暖直射；软质面料避写 `pleated/stiff`，几何配饰不泛写 `geometric`。

### (b) 构图对齐（Composition Alignment）
- **景别与画高占比**：明确主体占画高 `%`、裁切起止高度（`y≈?%..?%`）；全画幅需完整入画的高耸头饰/冠冕/顶部附件预留 `y0 >= max(16, round(0.12*H/16)*16)`（多格参考表小单格则预留 `16–32px` 顶部净空）。
- **机位俯仰/横滚与地平线**：记录仰视/平视/俯视（pitch）、倾斜角（roll）与地平线位置（高/中/低及斜向）。
- **边缘裁切与可见透视形变**：逐边确认画框裁切位；强透视**不只写焦段数字或写死 `N-head`**，改写可见弧弯/汇聚/`foreshortened`，仅对真正贴镜部位用放大词。

### (c) 主体位置与姿态对齐（Subject Position & Pose Alignment）
- **重心与 BBox 坐标**：记录主体水平重心（`x≈?%`）及 16px 对齐 BBox；`>= 3` 主体自然群像写明顶边高低错落、远景缩小与地形裁切线（`canvas="multi_panel"` 均分表情/参考格表豁免）。
- **躯干 vs 头部/视线解耦**：分别写明躯干朝向、头部朝向与视线落点（例：`body facing viewer's left, head 3/4 to viewer's right, pupils pinned to viewer's left corner`，避免默认头眼同向或含糊写 `looking sideways`）。
- **露脸与遮挡取舍**：常规露脸交代眉眼、瞳孔与唇口（遇特写表情、不对称持物/结印或赤足/丝袜/厚袜姿态按需加读 `references/micro-anatomy.md`，常规全身跳过以省上下文）；被遮部位**删光瞳色/眉眼/微笑词**，不为露脸掰正姿态。
- **左右臂矢量与接触点（双锚）**：每臂单独成句、分号隔开，同时写明解剖左右 + 画面象限 + `起点 → 肘折 → 末端落点`（如 `right arm (viewer's left) resting on the railing; left arm (viewer's right) holding the bag strap`），避免含糊写 `both hands / one hand` 或悬空 `open palm in midair`。同步锁双脚/底座落点、长柄道具首尾路径与非对称载具双端。

### (d) 空间层序对齐（Spatial Layering Alignment）
- **前/后景秩序**：理清画面由远及近的遮挡层级，写入 JSON 时按 `bg → fg` 排列且 `z_layer` 仅用 `"bg"` 或 `"fg"`（详见 `references/moss-layout.md` §三；肩压字 `text` 框先于主体声明）。
- **光学与多层遮挡拓扑**：
  - **玻璃/橱窗四层**：① 机位在玻璃外 → ② 玻璃表层反射+窗框+贴玻不透明贴纸/海报（最前）→ ③ 偏暗室内 → ④ 室内主体（BBox 与外层贴纸错开）。
  - **镜面**：锁歪头角度 + 倒影 + 贴镜前景遮挡。
  - **敞开门/框**：锁开门朝向（如 `pulled open inward into the hallway`）。
  - **多主体遮挡**：逐对写明“谁压谁”；超现实挖洞/错觉先用 1 句确认语义。

## 四、微观肢体与神态控制（已外置）

> 仅在特写/极端表情、手势持物/结印或赤足/丝袜/厚袜足部姿态时按需加读 `references/micro-anatomy.md`。

## 五、防翻车通用细则

1. **独立拆框与封口锁**：单把贯通长武器/长道具、2D 平面特效叠层、关键交互道具（相机/伞/提灯/乐器/剪刀/大杯等）、肩压字、超广角切边前景物及 `>= 3` 名不同主体**各自建独立 BBox**并双向互锁；斜岸线/错落物不用单一水平通栏框。画边切入肢体/路人局部补单数锁 + 切入边缘 + 腕/踝截断边界 + 指位接触。
2. **文字改写与正向去水印**：可读文字按目标语境改写，独立 `text` 框内用 `'...'`，多行字用 `\n` 锁行数，右缘留余量（见 `references/moss-layout.md` §三.2）。原图水印/角标直接跳过不写，用正向词锁净边（`clean unbranded full-bleed frame with unobstructed bare corners`），不写 `zero watermark` / `no artist signature`。
3. **多格 / 双联 / 拼贴（配合 `--intent manga` 或 `storyboard`）**：每格建独立 `object` 容器框（`z_layer: "bg"`），格间留 **`16px` 或 `32px`**（严格 16px 倍数）gutter；跨格逐字复写一致的 3 项外观锚点（不写 `same character as left panel`）；相邻格至少声明 1 项显式变量变化。
4. **色盘与核心物理钩子**：按原图氛围择用 `60-30-10` 或 `80/20 哑光律`（见 `references/director-core.md` §二.3，正文不写百分比或 `#` 色号），并用带色相实词点出让构图成立的 1 个核心物理钩子（如雨伞斜影切脸、门缝透光）。
5. **已知动漫/游戏 IP 换角**：按需加载 `references/anime-ip-pack.md` 执行词库核验、顺发型选角、非人类特征防歪与 `summary` 零 IP 专词。

## 六、编译前精简自查与入库闭环

- [ ] **100% Style-Free**：三处字段零画风/媒介词（除非 `--intent keep_style`，画中画异质媒介仅限局部边界内）
- [ ] **四大支柱**：(a) 主光+逐框明暗截止线+投射阴影；(b) 景别/俯仰/裁切/透视；(c) 重心+头眼解耦+双锚臂矢量；(d) `bg→fg` 拓扑（特写/手脚另过 `references/micro-anatomy.md`）
- [ ] **几何与交付格式**：符合 `moss-layout.md` S/M/L 与 16px/32px 规范、ASCII `### 标题 | WxH` + 单行 JSON（自动门禁见 `SKILL.md` §4）
- [ ] **审图与入库**：出图后对照四大支柱 + `references/critique-and-rules.md` V1–V6 与止损协议；**仅在用户确认过关 + 全 PASS 且 `>= 8.0` 后**经 `bank_manage.py desensitize` → `add` 写入 `references/user_bank.json`

## 附录：纯风格提取（禁与构图反推混用）

仅当用户明确只要「画风配方」且**不复刻构图**时，剥离人物/文字/物件名词，仅提炼 `[Medium & Texture]` + `[Linework & Rendering]` + `[Lighting & Value Key]` + `[Color Palette]`。
