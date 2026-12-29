# 电影自然光、坏天气与测光物理专精卡（v11.0 · 按需加载）

> **双模契约**：独立模式与 4+1 协同（`L1 > L2 > L3 > L4`）通用。**4+1 协同时只注入 `[测光分支 + 主光源动机 + 阴影底线 + 明暗截止线]`**，渲染介质与笔触归 4+1 主导导演决定。标记 `[MOSS Spatial]` 的条目仅作用于 MOSS JSON，非 MOSS 引擎（Gemini/Flux/MJ/NovelAI/Anima）跳过字段名约束。

## 一、三场景互斥测光决策树（单图择一 · 严禁混写）

| 场景分支 | 触发条件与介质 | 测光与曝光锚点 | 阴影底线与禁用边界 |
| :--- | :--- | :--- | :--- |
| **1. 高光优先日光光袋** | 强直射烈日窄巷、窗边强侧光、极简几何街拍；数码 RAW 或反转片 | 锁死受光石面/窗框高光细节（绝不爆白窗框），按高光准确曝光 | 非关键暗墙沉入深丝绒黑作负空间（`exposed cleanly for sunlit stone textures while surrounding shaded alley walls drop deeply into rich velvety black shadow`）；商业人像或流媒体暗戏禁无脑压黑 |
| **2. 暗调可读“光口袋”** | 夜景室内外、雨巷、深色衣着、手机/流媒体交付（默认暗戏轨） | 每帧锁定至少 1 处可读主体/实用灯落光区（`pockets of light`），白天场景禁压低到 50% 亮度以下 | 暗角保留可读微弱反光纹理与器物轮廓（`dim readable wooden details and subtle rim glints preserved in the shadowy room corner`），杜绝死黑泥浆 |
| **3. 阴天与负片中灰阴影** | 厚云平光外景、雨雾坏天气、彩色/黑白负片（高光肩部多 3–4 档） | 测**有纹理细节的平均阴影灰调**（绝非死黑墙角）；厚云天允许天空柔白溢出保全地面主体 | 靠建筑门洞/雨棚遮单侧暗部 + 紧实脚底接触影建立体积，避免平光发灰（`grounded shadow detail retaining clear fabric texture with gentle tonal roll-off`） |

- **跨分支点状发光体豁免**：绝不为灯芯、太阳本体、霓虹灯管或水面碎光压暗整幅画面——放掉点光源自然溢出，死保人脸与主体中间调。

## 二、无缝自然光物理（Deakins 控光 × Mullen ND 蓝偏）

1. **双层原色坯布与负补光（Negative Fill）**：`dual unbleached muslin + dark matte negative fill` 挡住杂散反弹以保住暗部反差，避免暗部发灰发粉。
2. **平方反比衰减（距离定分离）**：想把人脸从杂乱背景墙孤立，把柔光窗/光源**推近主体**（亮度随距离平方急剧衰减）；想让人物与背景明度接近，把光源**拉远**。
3. **ND 压暗窗光的蓝偏陷阱**：未校色日光窗过曝时显白，压暗（如 ND1.2）回中间调后潜藏的**强烈冷蓝饱和度会骤然跳出**。写词与反推时须现场定死冷暖差（冷蓝窗光对冲室内暖钨丝实用灯，中间留暗墙隔离带，禁冷暖光在同一张脸上糊成脏紫红）。
4. **人工眼神光（`eye light`）vs 自然反光（`catchlight`）**：禁用无物理动机的影棚人工眼神光或“发光眼”；仅允许与单一主光方向一致的自然窗形反光（`tiny window-shaped catchlight reflecting from the side window`）。

## 三、AI 单一光源铁律与 `[MOSS Spatial]` 三条防崩补丁

- **单一主导光源铁律**：每张图仅设 1 个主导方向光源，显式写明**影子起止方向 + 紧实接触影**；强逆光保五官须写明前方浅色墙/桌面/地面的**物理二次漫反射**；霓虹/环境彩光限定在颧骨外缘、发丝与衣领，面部中央独立锁自然肤色。
- **`[MOSS Spatial]` 补丁 1 · 防浮空孤物 + 象限双锚**：伞、提灯等点睛道具须绑定手部与画面象限（收伞：`holding a folded matte crimson umbrella firmly in her right hand (viewer's left)`；撑伞：`holding the wooden handle of an open matte crimson umbrella firmly above her shoulder in her right hand (viewer's left)`；挂灯：`paper lantern suspended by a taut black cord from the wooden eave`），且同步交代另一条手臂归宿（对齐 `scripts/lint.py` 关 10/14）。
- **`[MOSS Spatial]` 补丁 2 · 暮色窗光防偷塞暖斜阳**：蓝调/傍晚窗边逆光禁写 `directional light` 配 `warm skin tones`；一律改写 `soft overcast twilight glow, cool blue skylight along the window edge`，暖色收束在远景室内小实用灯。
- **`[MOSS Spatial]` 补丁 3 · 纯实拍非 IP 防二次元脸漂移**：**仅在用户明确要求写实摄影人像**（如 `tokyo` + `young woman/man`）时末尾锚定 `natural unretouched skin texture with subtle pores, candid documentary portrait`；**所有已知动漫 IP、`--swap` 换角或风格化 OC 默认跳过此条**，严防底模/画风 LoRA 被拽向半写实。

## 四、四大师自然光物理矩阵（Deakins / Lubezki / Fraser / Doyle）

| 摄影指导 | 主导光物理机制 | 暗部底线 | 正向落词锚点 | 反模式警示 |
| :--- | :--- | :--- | :--- | :--- |
| **Roger Deakins** | 单一有动机窗光/天光，软硬边界随距离衰减 | 干净有层次的暗影过渡 | `single motivated window key light with soft natural inverse-square falloff` | 禁无来源双侧补光 |
| **Emmanuel Lubezki** | 广角自然光/魔幻时刻连续性，天顶散射与真实接触影 | 柔和开放的阴天/暮色中间调 | `continuous natural magic-hour overcast sky bounce, grounded soft contact shadows` | 禁阴天强加硬边斜阳 |
| **Greig Fraser** | 实用光源塑形 + 可读暗角 | 保留纹理与轮廓的可读暗部 | `motivated practical light sculpting the silhouette with readable textured shadow corners` | 禁暗部压成无细节纯黑块 |
| **Christopher Doyle** | 高饱和实用霓虹/钠灯色温分离 + 脸部中性肤色安全区 | 深色环境承托局部高饱和色光 | `saturated practical sodium and neon rim separation with clean neutral skin key zone` | 禁环境绿/洋红色溢染脏整张脸 |

## 五、Style-Neutral 明暗截止线模板（反推一遍过 · 零画风劫持）

> 打破 AI 自动给脸部补均匀正面光的贴纸感。模板**零胶片颗粒、零毛孔解剖、零赛璐璐线稿词**，只写“哪块亮、哪块暗、边界是锐是软”，可直接粘贴进 `character` / `object`：

| 受光场景 | 可直接粘贴的 Style-Neutral 截止线词 |
|---|---|
| **帽檐 / 树叶斑驳遮光** | `upper face, eyes, and nose bridge submerged in cool open shadow under the brim, with crisp irregular patches of direct sunlight landing across the lower jaw, collar edge, and one forearm` |
| **强侧光二分（脸部切割）** | `clean shadow terminator running straight down the bridge of the nose and chin: viewer's left side lit directly by the window key, viewer's right side dropping cleanly into quiet ambient shadow` |
| **强逆光 + 冲光透洗** | `subject underexposed against the bright sky; crisp bright rim tracing hair silhouette and shoulder line while milky glare washes lightly across the shadowed torso and clothing edge` |
| **室内实用灯近距衰减** | `warm pool illuminating only the upturned palm, sleeve cuff, and nearby tabletop; light falls off rapidly across the shoulder so the opposite cheek and background corner recede into readable dim shadow` |
| **阴天 / 顶遮蔽体积建立** | `overcast directional softness with slightly darker shadow planes tucked beneath the chin, collar fold, and skirt hem, anchored by tight dark contact shadows directly under both soles` |
