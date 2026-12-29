# 微观肢体与神态控制卡（Micro-Anatomy · v11.0）

> **按需加载门控**：**仅**在满足以下任一条件时加载（否则跳过以省约 30% 反推上下文）：① 极端/特写表情；② 特写手势、不对称持物或复杂十指结印；③ 赤足、透肤丝袜或厚袜等可见足部手性/趾廓姿态。常规景别与四大物理支柱仍见 `references/reverse-engineer.md` §三。

## 通用心法（≤ 35w 子句律）

- **单图特写**：坚持 **强原型前置 + 正确手性/朝向 + 精简高密度子句（单部位控制子句约 `<= 35 words`，不挤压 `references/reverse-engineer.md` §三 光照/阴影支柱）**，远胜 80 词解剖或穿环绕口令。
- **高密多格（`>= 9` 格，含 `3x7` 21 格表情表）**：单格总长控制在 `~25–35 words`（`references/moss-layout.md` §三.2），其中微观表情增量压到 **`~10–15 words`**（3 项原样外观锚点 + 四标尺核心变化 + 简短影调提示），避免 21 格叠加膨胀触发截断或跨格串味；若单格同时需要极端表情与复杂持物手势，拆为两张 9–12 格表。

## 一、表情复刻（Expressions）

- **刘海选角规则（Bangs Rule）**：极端表情特写抽角时，尽量避开 `hair over one eye`（遮单眼厚刘海）、眼罩或面具角色，免得角色先验盖死半张脸表情与眼窝影；若用户明确指定了厚刘海角色，在“物理拨开/挑起刘海露眉角”与“按 `references/reverse-engineer.md` §三(c) 删去被遮眼部词”间**择一，不混写**。
- **贴着像素依次看四把标尺（不靠梗名/角色名脑补）**：
  1. **头占比与裁切**：量头占画高比与各边裁切位；
  2. **眉形夹角**：区分委屈/尴尬 `/\` 与愤怒/傲慢 `\/`；
  3. **眼裂开合度、干湿与露眼白侧**：无泪时补 `dry-eyed`；结合瞳孔落点写“观众左侧露眼白”（比单写“向右看”稳得多）；
  4. **嘴缝厚度与张力影**：读嘴角拉扯纹与下唇凹影。
- **情绪串味回查与正向张力词表（含哭戏/阿格尼强笑防漂移）**：
  - **委屈强笑（Agni-style）**：避开 `furrowed / pinched / grimace / wide open`（易翻成暴怒眉），改用正向张力词：`inner brows drawn upward and together, tight horizontal lip corners pulled wide exposing upper teeth, tense cheek folds`。
  - **尴尬八字眉**：避开 `disdain / disgusted`（易翻成傲慢倒八字）。
  - **强忍无泪**：避开 `crying`（会召出泪珠），显式补 `dry-eyed`。
  - **阴郁紧绷与甜系 IP 脱甜**：避开 `bright high-key white light`（防漂白阴影）；给甜美/偶像向 IP 换极端表情时收掉泪光高光与甜美腮红。

## 二、手势与持物（Hands & Grips）

- **三轴手性自检**：拿不准左右手时按 **`掌心/手背朝向 × 指尖/手腕方位 × 拇指所在侧`** 对着自己手比划核对：
  - 掌心朝镜 + 手腕在观众右侧 + 拇指在上 = **左手**；
  - 手腕与拇指同侧不变、改为手背朝镜 = **右手**。
- **不对称道具锚点（以剪刀为例）**：顺手锁清**拇指环**、**食中指环**与**刀刃叠压面**。
- **动作原型 + 精简接触面**：先写自然动作原型（如 `operating open scissors in a natural cutting grip`），再补手腕入画方位与 1–2 个关键指-物接触面（哪指进孔 / 抵杯壁哪侧 / 夹哪根筷子），**不堆 80 词逐指绕环说明书**。
- **纯文本物理上限（诚实止损）**：
  - 带外部物体锚点的持物（剪刀/水杯/书/筷子/掌机）与简单开放双手势纯文本命中率可达 **90–100%**。
  - **无外部锚点的复杂十指自穿插编织**（如九字护身法 / Kuji-in / 复杂忍者结印）触达纯文生图物理上限。遇此结构直接用白话建议切 **Canny / Depth / OpenPose-Hand ControlNet 或局部图生图**（若同图混有可行持物与结印，先交付可行部分并标明结印需 ControlNet 精修），不靠堆文字空转。

## 三、脚趾与足部姿态（Feet, Toes & Legwear）

- **足面与内侧大脚趾手性锚定（与是否分趾解耦）**：先明写可见足面（`sole facing viewer` / `top instep facing viewer` / `medial arch profile`），再把**每只脚的解剖内侧大脚趾/足弓弧度**单独锚定（并行双脚可写 `big toes on inner facing edges`；交叉/侧身按各脚足弓内侧指认）——此手性锚点与是否画分趾**严格解耦**，防双左脚。
- **单只脚袜材四档不透明度（支持左右脚不对称混搭，厚袜防五指袜）**：
  1. **赤足**：正常写足面、内侧大脚趾与 `five neat toes`。
  2. **超薄透肤丝袜（~20D）**：可写隐约五趾轮廓与加厚脚尖（`20-denier sheer pantyhose with darker reinforced toe caps`）。
  3. **中厚半透连裤袜（30–60D）**：写柔和融合的趾影与撑亮脚跟/脚背（`faint blended toe shadow, stretched lighter heel and instep`）。
  4. **厚不透光棉袜 / 针织长袜**：**严禁**写 `five individual toes` 或逐趾分开描述，改写 `smooth single rounded knit sock toe box`（单一平滑圆头袜尖），防长出五指袜轮廓。
