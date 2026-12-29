# 东亚当代「实拍摄影 × 空间排版」专精卡（v11.0 · 按需加载）

> 面向中日韩电影主视觉、独立专辑封套、展览海报与文学书封（独立与 L1 协同通用）。独立创作先按 `references/genre-playbooks.md` 簇 D **五步思维链**从情绪动词与姿态切出负空间，再用本卡作**物理落位与 MOSS 防崩参考**（非开局招式菜单）。MOSS 轨所有文字/海报强制走 Spatial Layout JSON（底层坐标、16px/32px、`\n`、右缘留白与 `18%–30%` 肩压字数学以 `references/moss-layout.md` 为 SSOT）；非 MOSS 引擎走 `references/multi-engine-guide.md`。

## 一、M1 极简东亚 vs M2 高密度拼贴双模决策表

| 维度 | M1 极简东亚实拍海报 | M2 高密度潮流 / 拼贴 / Zine |
| :--- | :--- | :--- |
| **`summary.canvas`** | `"single"` | `"collage"` 或 `"multi_panel"` |
| **3D 视锥预演** | **Tier A 强制**（`frustum_preview.py` + `3d.png` 验收） | **Tier B 豁免**（`< 3` 人直通 2D Spatial） |
| **画幅建议（S/M/L 32px 对齐）** | **S/M 档**：单大字轻海报 `832x1248`/`896x1152`；复杂构图 `960x1440`/`1024x1280` | **L 档（1.6M–2.0M px）**：`1024x1536`–`1152x1536`+ 保微字/双语清晰 |
| **文字组数** | 1 组主标（+ 可选 1 组极短副标） | 3–6 组显式 `label="text"`（多行用 `\n`） |
| **装饰图形面积** | 建议 **0%–18%**，至多 1 处（须服务核心动词，无需要则零装饰） | 豁免（允多层撕纸/半调网点/贴纸） |
| **留白封口句** | 句尾加 `leaving the rest of the paper bare` | **禁用**（会毁掉拼贴密度） |

## 二、纸纹容器与常见负空间落位参考（按底图顺势生长，非死网格模板）

- **三大纸基落词（纯平面纸质海报按需锚定 1 项作单一物理媒介；实景街头海报可直接把文字落于真实载体表面；小字/微字禁写 `newsprint`，改用无涂布哑光纸或灰纤维卡纸）**：
  - **青瓷帘纹抄纸**：`pale celadon laid paper with subtle horizontal chain lines and cotton tooth`
  - **未漂白原生棉纸**：`warm unbleached cotton rag paper with faint visible cellulose fibers and matte ink absorption`
  - **平版未涂布哑光纸**：`standard uncoated matte offset paper with subtle fine ink grain`
- **三套常见负空间落位参考（仅在底图姿态已切出对应留白时顺势取用，勿先画死网格再塞人）**：
  1. **偏轴纵栏（Off-Axis Column）**：主体落在右下 35% 宽区，主标题沿左侧 12%–22% 纵栏排布，左上象限为纯净纸纹留白。
  2. **底压微主体（Bottom-Weighted Micro-Subject）**：人物缩至 `<= 22%` 画高定锚在底部 18% 地平线上，超大扁平主标横跨中上部 35%–55% 敞开纸面。
  3. **对角力矩配重（Diagonal Counter-Weight）**：主标题 15°–35° 轻斜落在一角，对角仅用 1 枚极小日期/索引标（`<= 5%` 宽）平衡力矩。
- **字号层级与边缘油墨吸收**：常规建议主标与副标/日期框高度比约 **4:1–7:1**（防均等字号传单感；概念刻意做档案/宣言等高排字时可豁免）；双语并置用同一油墨色或 1–2px 细线捆绑；纯平面纸质按纸基配边缘吸收词（帘纹纸 → `gentle letterpress deboss edges`，棉纸 → `slight analog ink bleed into cellulose fibers`，哑光纸 → `crisp flat ink grain with zero gloss`）。

## 三、常见 Z 轴字图物理碰撞与克制介入参考（按概念取舍，非封闭清单）

| 碰撞方式（示例） | 物理层序（后 → 前） | 物理描写要点与面部安全区 |
| :--- | :--- | :--- |
| **1. 前景人物压大字** | 纸面/远景 → 中景大字（占高 25%–55%）→ 清晰前景人物 | `text × character` 重叠 `18%–30%`，面部保护区（上部 `28% ×` 中段 `50%`）严格 **`0.00%`** |
| **2. 地平线/水面融入** | 远景天空/水面 → 贴合地平线大字 → 主体/道具 | 字母吸收局部颗粒、微弱水波折射或真实投影接触 |
| **3. 中轴竖排穿插** | 哑光纸面 → 单列竖排大字贯通中轴 → 侧脸/背影 | 仅限中日韩竖排或极短竖标（MOSS 单列竖排中文宜 **`<= 5` 字**防吞字），与侧影形成静动张力 |
| **4. 分镜网格跨格压印** | 细实线切分同场景多帧 → 大字跨缝压印 | 细线锁时间流逝，严禁分格线切穿眼睛 |

- **M1 克制平面介入示例（0–1 项、建议 5%–18%，须从主题动词长出；严禁斩脸）**：① 单色 1–2px 虚实取景框（框手/道具/肩外缘）；② 单一矩形局部像素马赛克（仅压背景/次要衣料）；③ 单色稚拙蜡笔/马克笔涂鸦（沿肩侧或纸边）；④ 高反差黑白实拍 + 单一扁平彩块（仅染衣裙或手持物）。

## 四、反默认字库、禁词替换与 MOSS 防崩红线

- **禁写商业字库名（Gate 4 拦截）**：禁 `Helvetica`、`Garamond`、`Futura`、`Didot`、`Bodoni`、`Times New Roman`、`Noto Serif` → 改写视觉结构词：`high-contrast bracketed editorial serif`、`tall condensed geometric sans`、`bold imperfect hand-stamped charcoal ink`、`hand-brushed matte ink lettering`。
- **高危乱码词禁令**：
  - **禁 `japanese film poster` / `japanese movie poster` 连写**（MOSS 会顶部脑补 3 行假字演职员表；改用具体实拍场景 + 素净天空/纸面容器 + 独立 `text` BBox）。
  - **禁高乱码密度词**：`newsprint`、`newspaper`、`magazine layout`、`credits`、`copy`、`subtext`、`fine print`、`colophon`、`photocopied stub`、`photocopied scrap`、`spiked lettering`。
- **Switch A 无字海报唯一豁免**：海报完全不要任何文字时，句尾放行 `clean graphic composition with no text, no credits, no logos`。
- **实拍非 IP 防二次元脸漂移**：仅纯实拍人像且含 `tokyo` + `young woman/man` 时补 `natural unretouched skin texture with subtle pores, candid documentary portrait`（已知动漫 IP / `--swap` 跳过）。
- 拱形/满版镂空窗（`<= 5` 非空字符）与平面油墨锁见 `references/kinetic-type-poster.md`。
