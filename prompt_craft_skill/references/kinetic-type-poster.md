# Kinetic Type Poster v11.0 · 大字场域 × 镜头咬合潮流海报（按需加载）

> **画幅分级**：单主标题潮流海报默认走 S/M 档（`832x1248` / `960x1440`），仅密集微字/多框拼贴升 L 档（`1024x1536`+），详见 `references/moss-layout.md` §二。

> 触发条件：潮流大字海报、音乐节/街头/运动/实验展览主视觉、拱形/满版/斜切/跨框大字排版（独立与 L1 协同通用）。独立创作先按 `references/genre-playbooks.md` 簇 D **五步思维链**从核心动词与肢体/空间切出负空间，再用本卡作 **MOSS 物理落位与油墨防崩参考**（非开局招式菜单）。MOSS 轨强制 `--mode spatial`（16px/32px 坐标、`\n` 多行、右缘留白与 `18%–30%` 肩压字数学以 `references/moss-layout.md` 为 SSOT）；非 MOSS 引擎走 `references/multi-engine-guide.md`。

## 一、常见大字物理咬合参考（依底图负空间顺势落位，非必选清单）

| 碰撞方式（示例） | `items[]` 层序（后 → 前） | BBox 策略与 MOSS 落词锚点 | 典型翻车与防线 |
| :--- | :--- | :--- | :--- |
| **1. 拱形包裹** (Arch Wrap) | `text`（拱形主标）→ `character` | 顶 1/3 宽幅 `text` 框包裹头顶；`inflated warped retro display lettering curving tightly around the upper silhouette, flat 2D screen-printed matte ink bonded to the poster plane, uniform graphic fill` | 防漂移成 3D 金属拱门立牌；禁写 `sculptural chrome` 或否定句 |
| **2. 地平线夹心** (Horizon Sandwich) | `text`（地平线巨字）→ `character` | 巨字横贯地平线与天空交界，前景人物/山脊压住字底 18%–28%（面部保护区 `0.00%`）；`massive condensed display typography anchored like flat architectural graphic planes` | 防文字浮在天空最顶层失去纵深 |
| **3. 对角动作压字** (Diagonal Action) | `text`（错位双词）→ `object`（滑板/道具）→ `character` | 主标题拆两块对角倾斜大字，动态道具拆独立 `object` 框压在 `text` 笔画前方；`massive tilted condensed display typography anchored like flat architectural graphic planes` | 站/跃姿人物框宽收至 `w/h <= 0.78`，道具必拆独立 `object` 框 |
| **4. 满版大字镂空窗** (Full-Bleed Stencil) | `character`（中央窗口）→ `text`（满版遮罩） | **严格 `<= 5` 非空字符**（如 `LINE 4` / `EXIT` / `NOON`）；人物放中央负空间窗口与实心笔画零重叠；`bold geometric block display letters acting as a flat graphic stencil frame, crisp hard-edged ink contrast` | 大面积重叠时 MOSS 偏向将人物画在字前，须靠中央负空间开窗 + 双端写明开窗关系 |
| **5. 跨框破边** (Break-Frame Type) | `object`（纸带/色块）→ `text` → `character` | 大字刻意出血或跨过腰封边界；`asymmetric cropped editorial layout breaking rigid grid margins, raw off-center balance`；刻意破边写明 `cropped at right edge`，非破边靠右大字按 `references/moss-layout.md` 留 `>= 8%–12%` 右缘余量 | 禁无文案占位碎字；M2 拼贴（L 档 `1.6M–2.0M px`）允 3–6 组显式实词 `text` 框（多行用 `\n`） |

## 二、潮流大字独占硬红线

1. **镂空满版字 `<= 5` 非空字符**：超出极易吞字（如 `EXIT 04` → `ETD4`）。
2. **纯平面印刷油墨锁（仅 2D 平面字适用）**：预期为 2D 拱形/充气/潮流大字时，必在 `text` 项锁 `flat 2D screen-printed matte ink bonded to the poster plane, uniform graphic fill`，防漂移成金属立体字；若概念刻意做物理立体字/装置字，则按概念豁免。
3. **字号层级与右缘防截断**：常规建议主标与副标高度比约 **4:1–7:1**（刻意等高档案/宣言排版除外）；多行展示字在 `items[].text` 用 `\n` 控行；非出血靠右宽标题须保持 `x2 <= W - 32` 或右侧留 `>= 8%–12%` 余量。

> 东亚极简留白/M1 vs M2 双模表见 `references/east-asian-poster.md`；底层 16px/32px 坐标、`\n` 规范与肩压字 `18%–30%`（面部 `0.00%`）数学见 `references/moss-layout.md`；重度介质角色同桶锁见 `scripts/lint.py` 关 9b。
