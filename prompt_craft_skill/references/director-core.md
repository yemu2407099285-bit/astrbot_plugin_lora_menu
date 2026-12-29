# 原生导演核心底座（Director Core v11.0）

> 仅从零独立创作（4+1 协同跳过；反推/换角以 `references/reverse-engineer.md` 为准）。引导项服从张力、物理自洽与主体可读性。

## 一、沙漏三步创作流（宽 → 窄 → 宽）× 导演引导

- **从零创意引导卡片（两轮递进：第 1 轮定题材走向 → 第 2 轮围绕已选题材定视觉）**：
  - **四步创作思维链**：① 先抓核心情绪/动词冲突 → ② **狠心划掉第一直觉（反顺拐）** → ③ 由语义长出物理/光学规则，**全图只押一个绝对统治锚点** → ④ 用真实姿态、空间容器与物件切出留白和物理碰撞。
  - **两轮卡片打法（双气口点火 · 创意阶段禁拿“怕翻车”当刹车）**：出卡前可借 `ignite_roll.py` 或 `bank_manage.py recall` 破壁避开大路货。**第 1 轮（定心动瞬间与角色）**：第 1 题占满 5 项有体温的画面瞬间（混搭**呼吸感抓拍气口**——天气/风/克制大色块/真实毛边，与**白日梦概念气口**——物件嫁接/镜面与撕纸传送门/尺度错位/容器内窥/多格切片；多图开多选、无标签、100% 去画风且不提前框死机位光色），第 2 题定角色；**第 2 轮（定机位体感与光色偏爱）**：围绕已选瞬间现生 4 种果断景别/体感机位（大环境配小人、贴脸近景、极陡俯仰或容器内窥，告别默认平视）+ 4 种敢压暗或过曝的 1–2 主色光影偏爱。
  - **跨域对撞触发器（每项拧 1–2 轴，100% 去画风，禁风格/胶片/相机品牌/笔触/3D 渲染词）**：
    - **跨题材（容器×行为）**：反常物理空间装事件（极简混凝土/空菜场/老电梯 × 高张力或日常）。
    - **跨光学（机位×物理）**：光学错位机位（隔雨玻璃/门缝脏框/镜影/贴地广角/微缩俯拍）。
    - **跨情绪光色（时段×事态）**：反直觉光色对冲（烈日冷影/晴空孤寂/冷荧光配温热动作；盲抽 `ignite_roll.py --lane matrix --collide`）。
  - **选后 5 行便签（2 收窄 → 2 回填 → 1 排雷，用完即弃不污染全局规则）**：收完两轮卡片、动笔写词前，严格按以下顺序现生 5 行一次性便签并逐条兑现：
    1. **收窄 · 最偏爱的那半秒**：先锚定全图眼睛最舍不得移开的情绪中心或图形关系，其余元素退后让路，砍掉无关套路杂物；
    2. **收窄 · 顺势放法**：服从点子本身定机位、画幅与留白（该正中对称就正中、该大留白就留白，绝不为了“防公式”硬加脏框或斜角；单点子无多框硬锁优先单框轻轨防割裂）；
    3. **回填 · 1–2 个托戏衬托物、生活毛边与姿态重心**：补 1–2 个托戏锚点与真实毛边（微乱碎发、皱衣角、枯叶、掉漆，禁无菌样板间），并写实骨盆/腿脚重心与正在发生的微动作（路人并入环境不拆 `character` 框）；
    4. **回填 · 明暗立面与光比**：写明暗部压在哪、亮光切在哪，绝不写均匀平光，把人物立体感托出来；
    5. **自检 · 物理排雷与双向景别裁剪**：① **藏灯**——非核心戏眼光源一律藏画外，绝不把 `bulb / lamp` 画进头顶抢戏；② **防穿模 + 简手部 + 纯背影锁**——贴近遮挡物写死前后层级，左右手不塞冲突道具且显式绑定左右臂落点；锁纯背影时删净一切胸前动作词（如攥肩带）防翻面；③ **双向景别裁剪**——远景/侧背/剪影**砍掉瞳色微表情**，近景/特写**砍掉腰以下部位词且人物框贴死下沿**；④ **前后景三维焊死**——窗框/百叶窗/门洞切片时，前景框必与室外视角同向俯仰、室外人物拉远至真实距离，并写明室外强光咬边与环境反光串色（治“像 P 上去的”）；⑤ **远景小道具防膨胀 + 材质词防串场**——远景小道具锁死物理尺寸（如拳头大小）并克制微观特效词防胀成巨物；干场景禁写水波/焦散/倒影等涉水光效词。
- **默认去画风与局部媒介放行（局部封口、全局净空）**：
  - 常规默认 **100% 去画风**（交还底模/LoRA）；若含异质画中画/特殊材质（如**写实恐怖中 1-bit 黑白像素屏**、8-bit 屏、印刷纸面、纸扎），**仅在物体边界内写媒介特征**并写光色/质感反打，禁溢出全局。
  - 光源常藏画外；独处减前景路人，市井/追逐带入虚化人群与道具。
- **五条可迁移导演引导（细节按题材查 `references/genre-playbooks.md` 对应 1 簇）**：
  1. **大尺度平衡**：远景铺环境守住人形剪影与动作线；近景吃透视压缩与遮挡，不混用机位逻辑。
  2. **纵深与体量**：悬疑靠暗部纵深退路；巨构压迫靠细密参照与通透通道；窒息感收紧墙距（簇 B/C/F）。
  3. **物理矢量与形体自洽**：格挡分流、流体/器物形体与高速环境连锁反应服从真实物理因果（详查 `genre-playbooks.md` 簇 B/E）。
  4. **海报五步链**：① 情绪冲突/动词 → ② 姿态或空间切负空间 → ③ 单一统治锚点 → ④ 文字入负空间并与肢体/媒介碰撞 → ⑤ 极细收口（簇 D、`east-asian-poster.md`/`kinetic-type-poster.md`；无文案留白/确认，禁占位假字）。
  5. **6 大簇联想**：按题材查 `references/genre-playbooks.md` 对应 1 节（A–F）。
- **三步沙漏法（宽 → 窄 → 再宽）**：
  1. **宽 · 完整生态**：从情绪定人、活空间、中途/余波/贴镜瞬间与前史道具。
  2. **窄 · 三层纵深 × 黑白灰立骨**：收敛成主导骨架——前景（FG）是否需要压暗跨层遮挡（Dirty Frame）？中景（MG）焦点的明暗落点在哪？后景（BG）是需要**纵深透气口**借**空气透视**拉开距离，还是刻意压近制造封闭压迫？
  3. **再宽 · 分层回填**：按明度区挂回质感（Spatial JSON 由 `summary` 立骨、`items[]` 细化）。
- **四步动作因果链**：诱因微表情（反差冷淡除外）→ 肢体力矢量 → 随身物/流体/微粒连锁 → 放大力道的机位定格点。
- **升维五杆（选 2–3）**：微张力（悬停/失衡/贴镜）/ 意外机位（隔层/折射/低贴）/ 前史残痕 / 冷暖材质对冲 / 剪影切光。
- **反废词**：避 `best quality/masterpiece/8k/vibrant/detailed/intricate`（MOSS 禁词见 `references/reverse-engineer.md` §二.1）；抽象情绪（`sad/dramatic/cinematic`）改可见动作/光影/物件；雨夜非赛博用钠灯/便利店荧光。
- **参考英文写词线序（按主导要素可调整前置）**：`机位与镜头光学（可选物理载体） → 主体动作与姿态 → 空间层序与遮挡 → 物理主光与空气微粒 → 材质与收尾`。

### 可选物理载体速查表（仅限用户明确要求载体质感，MOSS 须传 `--intent keep_style`；默认 Style-Free、`--swap` 与 1 轮引导卡片选项严禁拉入本表词汇）

| 质感方向 | 高胜率英文物理载体词（禁写相机或胶片品牌名） |
|---|---|
| **35mm 日常彩负** | `35mm analog color negative film, fine organic grain, warm muted tones, lifted matte shadows` |
| **高感 3200 夜景抓拍** | `high-ISO 3200 night film, coarse gritty grain, soft highlight halation, crushed slate shadows` |
| **机顶硬直闪纪实** | `harsh direct on-camera flash photography, crisp cast shadows, rapid background falloff` |
| **16mm 怀旧电影** | `16mm cinema film still, slightly soft optical focus, warm halation along bright edges, visible grain` |
| **无涂布纸 / 干笔印刷** | `uncoated matte art-paper print, subtle paper tooth, muted pigment ink, dry-brush tonal roll-off` |
| **哑光粗陶 / 石膏质感** | `matte chalky plaster and unglazed stoneware finish, soft tactile surface grain, restrained diffused bounce` |

## 二、三条底层画理

1. **正向占白 + 距离衰减**：净空/雾/素墙/暗影留呼吸区；**前景压暗简括、中景精雕、远景雾化降对比**（主体 <1/3 改靠剪影动作线，省微表情/手指词）。
2. **明暗二分 + 三层灰阶**：亮部与暗部各归阵营，前、中、后三层明度拉开阶梯，根治均亮发平。
3. **色彩反差双轨（择一，正文禁百分比与 `#` 色号）**：
   - **选项 A · 高反差戏眼（60-30-10）**：大面积低饱和环境灰底盘 + 主体中等明度色块 + 全画仅留 **1 处高饱和戏眼**；暗部随环境冷暖偏移。
   - **选项 B · 低饱和哑光纪实（80/20 哑光律）**：全画压低饱和，以褪色灰调哑光色盘铺底，仅留 **1 处克制哑光点缀色**，暗部微拉灰（`lifted matte blacks`）。

## 三、电影光影速查配方表（自然语言直译，不写角度与 K 值）

四段句法接在后段（漫射/阴天省略 `key light`；已含方向或反差词勿复读）：
`[主光/环境预设]; [可选：色温 + 软硬 + 方位 key light / rim light]. [光比反差]. [1–2 个氛围/表面光效词].`

| 意图类别 | 高胜率光影预设 | 补光 / 色温 / 方位词（按槽选配） |
|---|---|---|
| **立体人像** | `Rembrandt lighting` / `split lighting` / `window sidelight` | `front-left high above` / `hard` / `soft diffused` |
| **自然日常** | `golden hour backlight` / `overcast diffused daylight` / `dappled shade` | `warm amber` / `cool overcast slate` / `low side-back` |
| **夜景情绪** | `blue hour twilight` / `single warm wall sconce` / `wet sodium streetlamp bounce` | `deep cobalt ambient fill` / `warm tungsten key` / `cool storefront fluorescent fill` |
| **戏剧反差** | `low-key lighting` / `narrow overhead shaft` / `strong silhouette backlight` | `background three stops darker` / `crisp rim light` |

- **光比反差 3 档**：强暗调（`deep chiaroscuro contrast`）/ 中反差（`defined natural shadows`）/ 高调柔光（`bright airy low-contrast, retaining crisp dark focal anchors`）。
- **表面光效（按需点 1–2 个，宁少勿杂）**：`volumetric light rays`、`subtle atmospheric haze`、`wet pavement reflections`、`soft highlight bloom`、`rising steam wisps`、`fine drifting dust specks`、`window-frame shadow bars`、`specular rim glint`。

## 四、角色外貌/服装分离与 3 档去贴纸平衡

- **外貌与原设服解耦**：拆成「纯外貌」与「原设服」；除非用户要求保留原设服，日常或跨风格场景优先只带纯外貌换穿契合场景的松弛便服。
- **3 档平衡（默认 L2；仅从零创作，反推/换角不改原图占比朝向）**：L1 电影（去全名留物理 3 锚）/ L2 平衡（强环境占位+后置去前缀单名）/ L3 认人（留全名+侧背/遮挡/吃暗影反立绘锁）。
- **防歪锁**：高耸顶部物（帽/冠/翼/尖顶）留净空（Spatial `y0 >= max(16, round(0.12*H/16)*16)`）；多主体锁主色/轮廓防串色；小附着写物理接触点。
