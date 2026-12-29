# MOSS-Image 空间布局与 ComfyUI 批量工程规范（v11.0）

> 专供 **MOSS-Image** 后端（Gemini/Flux/MJ/NovelAI/Anima 走 `references/multi-engine-guide.md`）。本卡为 **S/M/L 画幅、多格甜点与 Tier A/B 路由的唯一基准（SSOT）**。

## 一、MOSS 三轨分级路由

| 维度 | Light 轨（纯文本） | Spatial 轨 · Tier B（2D 空间草稿） | Spatial 轨 · Tier A（3D 视锥预演） |
|---|---|---|---|
| **适用题材** | **纯无字、无平面元素且无反先验强定位**的常规单主体/氛围图 | 单主体常规反推、**反先验微动作/强位置控制**（如舌尖贴鼻尖、手扯额头、部件精准落点——单人无字也禁降 Light，须拆前景框钉死）、`canvas="collage"`/`multi_panel`（`<3` 人）拼贴/参考表、常规批量连发 | **M1 实景海报/文字排版**、Z 轴肩压字、细线框、顶部延展配饰留白、多人强遮挡、极端俯仰透视或 `>=3` 人非平排站位 |
| **执行工具** | `deliver_prompt.py --mode light` | `deliver_prompt.py --mode spatial` / `batch_deliver.py` | `frustum_preview.py`（视觉验收 `3d.png`）→ `deliver_prompt.py --mode spatial --frustum-json layout.json` |
| **长度/画幅预算** | **`≤ 130 words`（推荐 65–120 词，超 130 词 Gate 1 硬 FAIL）** | 默认 **S 档 `~1.0M px`**；M1/3 人/常规拼贴（`2x3`、`3x3`）用 **M 档**；小字双语/4+ 人/高密多格（`3x5`–`3x7`）升 **L 档**（见 §二） | 同左（加 `IoU >= 0.55` 与前景主体占画高偏差 `<= 15%`） |

## 二、S / M / L 三档 32px 对齐画幅表（SSOT）

> **16px 硬底线 vs 32px 推荐网格**：代码硬门禁要求画幅与所有 BBox 坐标严格为 **`16` 的倍数**；实际选型优先用下表 **32px 倍数画幅**，确保 `abs_centralized` 的中心原点 `W/2, H/2` 也落在 16px 网格上。简单图优先留在 S 档以省算力，按字号密度、人数或分格清晰度按需升档。

| 档位 | 目标像素 | 适用场景 | 32px 对齐推荐尺寸（`WxH`） |
|---|---|---|---|
| **S 档（默认）** | `~1.0M px` | 单人/双人简单构图、常规反推/换角、无字氛围图、特写/半身 | 1:1 `1024x1024` · 2:3 `832x1248` · 3:4 `896x1152` · 4:5 `896x1120` · 3:2 `1248x832` · 16:9 `1344x768` · 9:16 `768x1344` |
| **M 档（中复杂度）** | `~1.3M–1.5M px` | M1 大标题实拍海报、3 人同框、复杂全景全身、轻中度分格拼贴 | 2:3 `960x1440` · 4:5 `1024x1280` · 4:3 `1280x960` · 3:2 `1440x960` · 拼贴 `3x3` `1152x1152` · `2x3` `896x1536` · `3x5`（15格）`960x1600` |
| **L 档（高密度按需）** | `~1.6M–2.0M px` | ① M2 多组小字/双语拼贴、多格漫画/参考表；② 4+ 人全身同框（独立要求 `~1.8M px+`，方画幅优先 `>= 1344x1344`） | M2/多格：2:3 `1024x1536` · 3:4 `1088x1440` / `1152x1536` · 四格竖条 `832x1664` · `3x7` 上限（21格）`928x2144`；4+人/高清 `3x3`：1:1 `1344x1344`+ |

> **多格拼贴/参考表实测甜点（`canvas="collage"` / `"multi_panel"`）**：实测推荐 `3x3`（`1152x1152` 或 `1344x1344`）、`2x3`（`896x1536`）、`3x5` 15格（`960x1600`）；已验证单页上限为 **`3x7` 21格（`928x2144`：`288x288px` 单格 + `16px` 内外间距，全网格 16px 对齐，单格顶部净空 `16–32px`）**——单角色 21 格表情表直接走 **Tier B + 21 个扁平 `character` 框**（不套 42 框）；若需更高清大特写或同格兼顾复杂手势，拆为两张 9–12 格表。

## 三、MOSS 官方 Spatial Layout JSON 规范

### 1. 草稿输入白名单与编译流（`abs` + `xyxy` → 官方 `abs_centralized` + `yxyx`）
- **根字段（精确 6 键）**：`width` / `height`（16 倍数，推荐 32 倍数）、`bbox_coord_space`（草稿填 `"abs"`，`compile_prompt.py` 编译输出为 `"abs_centralized"`）、`bbox_format`（草稿填 `"xyxy"`，编译输出为 `"yxyx"`）、`summary`、`items`。
- **`summary` 字段**：`caption`（纯自然语言，无双引号/换行）、可选 `meta`（**纯自然语言短标签**如 `["overcast street", "medium shot"]`，**严禁蛇形/工程黑话**如 `z_depth` / `texture_sync`）、可选 `canvas`（仅 `"single"` / `"collage"` / `"multi_panel"`，省略默认单图；多格漫画/分镜同步传 `--intent manga` 或 `storyboard`）、可选 `palette`。
- **`items[]` 字段（无 `id` 键）**：必填 `label`（仅 `"character"` / `"object"` / `"text"`）、`bbox`（草稿用左上角起算 `[x1, y1, x2, y2]`，编译自动转为以画布中心 `(W/2, H/2)` 为原点的 `[y1, x1, y2, x2]`）、`caption`（直写本框明暗截止线与受光态）；按需补 `z_layer`（**仅 `"bg"` 或 `"fg"`**，不接受 `"mid"`）、`text`（`label="text"` 必填，多行用 JSON `\n`）、`tags`、`palette`。

```json
{
  "width": 960,
  "height": 1440,
  "bbox_coord_space": "abs",
  "bbox_format": "xyxy",
  "summary": {"caption": "Overcast coastal editorial poster with a lone figure walking along damp concrete steps beneath bold serif lettering.", "meta": ["editorial poster", "overcast daylight"], "canvas": "single"},
  "items": [
    {"label": "text", "bbox": [160, 32, 800, 288], "caption": "Oversized charcoal serif display title centered in the upper open sky.", "text": "SUMMER\nTIDE"},
    {"label": "character", "bbox": [288, 464, 672, 1344], "caption": "Young traveler in slate trench coat walking down wet concrete steps, soft overcast shadow tucked beneath chin and collar, tight contact shadow under shoes."}
  ]
}
```

### 2. 四条硬几何与排版铁律
- **字符与换行**：字符串内部**严禁 `\"` 或弯双引号**（改用英文单引号 `'...'`）；外层 JSON 严格单行禁硬换行（仅 `items[].text` 允 `\n` 表示换行）。
- **文字边距与肩压字**：靠右宽标题右侧预留 `>= 8%–12%` 余量（或 `x2 <= W - 32`）；肩压字时 `text` 框须在 `items[]` 中先于 `character` 声明，遮挡区占字高 `18%–30%` 且面部 `0.00%` 无遮挡。
- **Z 轴数组顺序与多格拆框**：`items[]` 严格按由远及近（`bg` → `fg`）排列，3 人以上或长道具各自拆独立 BBox 防克隆。多格参考表每格独立 BBox，单格 caption 精简至 **`~25–35 words`**（`>= 9` 格表微观表情增量占 `~10–15 words`）并逐格**原样复用 3 项外观锚点**（防跨格漂移与提示词膨胀）。
- **3D 视锥量化验收（Tier A）**：`frustum_preview.py` 输出 `3d.png` 后必须**肉眼验收**，确认前景主体占画高偏差 `<= 15%` 且顶部延展物无裁切，再进入编译。

## 四、ComfyUI 批量交付与局部返修

完整 CLI 契约见 `SKILL.md` §4；批量交付以 ASCII `### Title | WxH` 分隔且同批禁混排纯文本与 JSON，局部返修用 `--fix-ids 2,4` 仅重跑指定序号、其余原样保留。
