---
name: prompt-craft
description: "任何「把想画的东西写成提示词」的任务都从这里进：先定七维（瞬间→明度→光→空间→色彩→材质→收尾），再按目标模型翻译成可编译的写法，最后过十三道自检。完整包含九期进阶工程：先验解绑、大动态格斗、双人战术对峙、介质与物理光学、战损物理与机能装束、双色温分裂、21:9与极端机位、多格漫画分镜、无人空景与尺度标定。另含 MOSS 分格页引擎（页面 JSON、bbox 分格、角色卡 base+variants、跨页一致性校验、13,488 条 R18 语料与 scene-roll 一键编排），以及私人题材卡库（G-01/G-02…）、私人角色卡库（characters/）、满版多格封面配方（L1–L7）与脑洞构图对比。约定触发口令：①「构思」（后面接画面内容，即按本 skill 写提示词）；②「反推」（发图说「反推」或补充角色名再次反推时，即直接加载本 skill，按 references/reverse-engineer.md 输出完整可复制的英文提示词，严禁用中文口语概括代替；默认出 MOSS Layout/Caption 或按用户指定模型输出）；③「反推layout格式」/「反推layout」（发图说这个口令时，严格按 references/layout.md 输出包含 width、height、bbox_coord_space:'abs'、bbox_format:'xyxy'、summary、items 的完整 Layout JSON，并走 align_bboxes/lint 校验）；④「反推角色换成 xxx」（如「反推角色换成初音」等，同时按 references/reverse-engineer.md 与 references/reverse-patterns.md 复刻原图构图、光影与尺寸并替换角色）；⑤点名题材卡编号（如「用 G-02」「按 G-01 画」）、私人角色卡或封面布局（L1–L7）时，必须先读取对应的 references/genres.md / references/characters/ / references/cover-magazine-layout.md 再写词或出图。此外，当用户要写/改/升级图像提示词（MOSS / Anima / NAI / Krea 2 / Midjourney / SD / Flux / 即梦 / 可灵），说「这张图好单调/平庸/AI 味/没设计感」，问审美提升、构图、打光、配色、氛围、电影感、摄影感，贴参考图要「学这个风格」「复刻这张」，或贴回出图说「不对/不像/机位错了」时也加载。核心原则：先测再写、写完自检、出图验收，规则是诊断工具不是模板。"
---

# 提示词工坊（prompt-craft）

> 这是**唯一的入口**。决定「画什么、怎么画、写成什么」的那部分在本文档 + `references/`；
> 决定「MOSS 这一台机器会怎么执行」的实测规则在 `references/moss-rules.md` 与 `references/casebook.md`；
> 决定「像不像艺术」的那部分在 `references/aesthetic.md`。
>
> **路径约定**：本 SKILL.md 与 `references/`、`scripts/` 在同一目录。
> 下文提到的 references 与 scripts 路径，都相对本文件所在目录——先取本文件的实际绝对路径，把末段 `SKILL.md` 换成要读或要跑的文件名，再动手。

---

## 本机环境（Windows，读一次就够）

**解释器**：本机只有 `python`（Python 3.14.7）。**`python3` 是 Microsoft Store 的存根，跑起来静默无输出、不报错**——本文件与 `references/` 里所有写着 `python3` 的命令行，本机一律把 `python3` 换成 `python` 打。

```bash
cd "<prompt-craft-skill-dir>"   # 脚本按相对路径引用，先切到技能根目录
python scripts/lint.py draft.json
```

**依赖**：Pillow 13.0.0、numpy 2.5.5 已装好，不用再装。其余 11 个脚本纯本地，只吃这两个。

**数据（已就位，不用再下）**：`scripts/.lexicon/` 里已有——词表索引 **893 条 / 4 部法典**、`nai45_community_pack.json`（**v45 社区图包 6862 条，17MB**）。`lexicon.py` 和 `corpus.py` 直接能查。

**两个缺口**（不影响写稿主链，遇到就跳过，别反复试）：

| 项 | 缺什么 | 说明 |
|---|---|---|
| `look.py` | `GEMINI_API_KEY` | 本机 `~/.dsh/.credentials.yaml` 里没有这个键。要它当第二双眼睛得先补 key；没 key 就自己看图 |
| `nai5_community_pack.json` | 下不来 | 站点不支持 Range/HEAD（`403 Forbidden`），只能整文件 GET，而整文件 GET 两次都在 11MB / 16.5MB 处被掐（`IncompleteRead`，差 8.8MB）。`corpus.py` 拿已下好的 v45 包就够跑统计，别为这个耗时间 |

**中文标签在 `preview.py` 里渲染成方块**：缺中文字体时自动降级，只影响标签字形，不影响框的位置和占比。

**草稿 JSON 的实测坑**：`summary` 只接受 `['canvas', 'caption', 'meta', 'palette']` 四个键。`references/layout.md` 的示例里写了一个 `rationale`——照抄会直接报 `Error: summary: unknown fields ['rationale']`。要写理由就写进 `caption`，别单开键。

---

## 三十秒上手

| 你现在的情况 | 直接跳 |
|---|---|
| **还没想好要画什么，只知道想要「好」** | **`references/eye.md`**（四件事：找那个不对劲的地方 · 把感受翻成物理量 · 只偷一件 · 什么时候停。不看脚本也能读） |
| 一句话脑洞抽卡 / 快速对比 2–3 套构图方案 | **`references/brainstorm-matrix.md`**（五维跨界灵感矩阵 · 机位景深三层拆解 · 每套附效果与代价） |
| 写同人志 / AV / 杂志多格满版封面（不留白+贴纸文字） | **`references/cover-magazine-layout.md`**（9 段英文模板 · 7 套 `cover-layouts/` `bbox` 坐标骨架 · 12 类题材道具 · `lint.py --mode cover`） |
| 固定原创角色 / Bot 立绘形象（不点名时不触发） | **`references/characters/README.md`**（私人角色卡库 · `_template.md` 锚点模板 · 跨图跨格锁外貌与服装） |
| 从零写一份提示词 | `references/entry.md`（八槽 + 三问 + 两道闸，填完就是草稿） |
| 有草稿，想变好看 | 本文档「七维决策」第 1–7 节 |
| 不知道用什么调子 | `references/style-heads.md`（12 个主头 + 6 层质感） |
| 有感觉但叫不出题材名（图形海报感／巨物／平面设计混插画…） | `references/genres.md`（题材卡：识别特征 · 视觉骨架 · 写法要点 · 失败模式） |
| 不知道写多长 | `references/word-budget.md`（三档预算 + 八段切分 + 删减顺序） |
| 想控制大小/比例 | `references/moss-rules.md`（尺寸四把尺 + G46/G54/G64） |
| 出图不对 | `references/symptoms.md`（症状 → 改哪句 → 对应规则） |
| 贴了参考图要复刻／反推（触发口令：「**反推**」） | **`references/reverse-engineer.md`**（先量再写 · **默认出 Layout** · 看画五问 · 色号不是色名 · 返图差值改哪句） |
| 复刻时要换固定 IP 角色／高难特种构图（触发口令：「**反推角色换成 xxx**」） | **`references/reverse-patterns.md`**（先调 `danbooru_lookup` 查本地角色库 tag · 清理替换 · 五类易退化构图；配 `references/reverse-engineer.md` 且 `lint.py` 加 `--swap`） |
| 想知道某条规则凭什么 | `references/casebook.md`（G1–G98 全部实测证据） |
| 想看还有什么题材没测过 | `references/gap-audit.md`（已验证 / 判死 / 不做） |
| 出现光环/抓杯/头纱等先验污染 | `references/decoupling.md`（先验解绑与负向阻断协议） |
| 写大动态/动作格斗/空战羽翼 | `references/action-and-motion.md`（四大相位 + 双手闭环 + 羽翼气动学） |
| 写双人对峙/兵刃交锋/并肩互动 | `references/multi-character.md`（四手全清点 + 特征防火墙 + 接触点能量锚） |
| 写倒影/雨窗/焦散/羽毛透光 | `references/medium-and-optics.md`（倒置证据链 + 介质归属律 + 纯物理光学） |
| 写战损破甲/断羽/机能武装 | `references/battle-damage-and-couture.md`（三级战损体系 + 机能四层穿搭法） |
| 写多光源/双色温分裂/霓虹夜景 | `references/mixed-lighting-and-split-tones.md`（主副光权力阶梯 + 暗部脊梁隔离） |
| 写21:9宽画幅/60度陡峭俯拍 | `references/cinematic-geometries.md`（翼展全屏填塞 + 俯拍四条事实） |
| 写四格漫画/分镜叙事/多图一致 | `references/storyboard-and-continuity.md`（四格景别语法 + 跨图角色硬锚定） |
| 写 MOSS 分格页／连续页／角色卡 base+variants／按语料抽体位 | **`references/moss-pages.md`**（页面 JSON · 七条铁律 · 角色卡 · scene-roll 一键编排） |
| 写无人空景/静物器物/尺度标定 | `references/scenery-and-scale.md`（建筑模数当尺子 + 厘米级否定 + 斜影骨架） |
| 知道要什么但叫不出名字 | `references/lexicon.md`（7526 条中英词典 + 三条翻译纪律 + 词表反用法） |
| 想核对「别人是不是也这么写」 | `references/real-corpus.md`（10958 条真提示词的实测分布：tag 密度、画师数、质量词、参数基线） |
| 想看别人怎么写介质/光/情绪句 | `references/lexicon.md` 末尾「场景串」一节（64 条 NAI 串，翻翻看就行） |
| 找不到上面哪一行对得上 | `references/symptoms.md` 顶部「0 进阶九期速查」（P1–P9 一句话边界） |

> **本地角色库与标签库联动（AstrBot）**：
> 1. **自动识别查库（反推时）**：执行「**反推**」时，若视觉能明确认出图中的已知 IP 角色（如能叫出名字/作品），先调用 `danbooru_lookup(query="角色名", kind="character")` 去本地 7.4 万角色库核对准确官方 `tag` 与 `核心` 外观标签（避免凭记忆拼错）；若认不出或疑似原创角色（OC），**严禁瞎猜名字**，按实际看到的发色、瞳色、服饰写外观即可（且 MOSS 构图复刻未指定保留 IP 时，注意加名字会触发角色放大与先验，按需取舍或用 `--swap`）。
> 2. **指定/换角色（反推角色换成 xxx）**：触发「**反推角色换成 xxx**」或点名某个角色/需要 Danbooru 标签时，**必须先调用 `danbooru_lookup`** 查准官方 `tag` 与核心特征。
> 3. **格式适配**：写入 MOSS `character` 框开头时将 `a_b_(c_d)` 转为 `a_b (c d)`（括号前留空格、括号内去下划线）以匹配 `lint.py`；写入 NAI / Anima / tag 串时保留原始下划线格式。
> 4. **完整交付铁律（禁偷懒缩水）**：无论上一轮是否刚反推过同一张图，只要用户触发「**反推**」（包括补充「图中角色是 xxx」「加上角色」等二次修正）、「**反推layout格式**」或「**反推角色换成 xxx**」，**必须重新输出完整、可直接复制生图的正文**（说「反推layout格式」/「反推layout」时，必须输出含 `width`、`height`、`bbox_coord_space: "abs"`、`bbox_format: "xyxy"`、`summary`、`items` 的完整 Layout JSON；普通「反推」默认输出完整英文 Caption 或 Layout），**严禁**因为群聊上下文已有前文就用中文概括、中英混杂或只吐几个 tag 敷衍！
> 5. **个人题材卡 / 角色卡 / 封面配方调用铁律**：当用户在对话中点名 `G-01`、`G-02`、`G-03` 等题材卡编号、私人角色卡名字、封面布局 `L1–L7` 或要求「给 3 套构图方案」时，**必须先实际读取** `references/genres.md` 对应章节、`references/characters/<角色>.md` 或 `references/cover-magazine-layout.md`（未点名私人角色时严禁加载任何私人角色卡），严格套用卡内的视觉骨架、明度/色板基线、写法要点与失败避坑；若用户明确要求出图则接着调用 `lora_draw` 出图，否则只交付完整提示词。

---

### 编号体系怎么读

| 前缀 | 管什么 | 在哪 |
|---|---|---|
| `00–10` | entry.md 的起草槽位与闸门 | `references/entry.md` |
| `G1–G98` | 一张图的世界逻辑（实测证据编号） | 索引 `moss-rules.md`，证据 `casebook.md` |
| `P1–P9` | 一类题材的工程做法（九期进阶） | 九篇独立文档，入口见 `symptoms.md` 顶部 |
| `关 1–13` | lint.py 交付前十三道自检关（关 13 为美学质感与反八股巡检，全部 WARN） | `scripts/lint.py` |
| `附录 A–I` | 九个审美专题，已独立成篇 | `references/aesthetic/` 下九个文件（a–i 开头） |

> P 与 G 不互斥：先用 P 选对题材做法，再用 G 检查这张图的世界逻辑。

---

## 第一原则

> **一图一主张。** 一张图只允许有一个最高对比点、一个主导明度、一个主动作、一个色彩事件。其余全部降级为陪衬。

看到这句就够判断一张图了：画面上有两处一样抢眼，不是更丰富，是更模糊。

---

## 七维决策（摘要；完整版见 `references/aesthetic.md`）

顺序不能换，每一维必须落一个**明确选择**，不许「看情况」：

| # | 维 | 一句话 | 落到提示词里的形态 |
|---|---|---|---|
| 1 | **瞬间** | 这一秒发生了什么？一张图只讲一件事 | 一个动作 + 一个朝向 |
| 2 | **明度结构** | 暗/中/亮各叫什么、各占多少 | 第一句定调 + 三档面积 |
| 3 | **光** | 从哪来、落在哪三处、死在哪 | 光源方位 + 衰减半径 |
| 4 | **空间与镜头** | 机位距离 + 主体占画高分数 | 两个数，缺一个必裁头（G85） |
| 5 | **色彩** | 四个角色各司其职，点缀 ≤10% | 至少三个有色相的大面积 |
| 6 | **材质** | 写**可见行为**，不写形容词 | 「布在膝盖处堆成两道褶」 |
| 7 | **收尾** | 一句话把画面锁住 | 最亮是什么 / 最暗在哪 |

> 每一维的判据、量化参数、反例、检查表在 `references/aesthetic.md` 的「七维决策」一节；
> 配方库、风格提取、出图诊断在 `references/aesthetic/`（附录 A–I，九篇独立文件，按需加载）。**本文只做索引，不复制正文**。

---

## 角色光环非刚需与自然描写律（Halo Rule · 严禁欲盖弥彰）

> **核心纪律**：
> 1. **光环（Halo）绝不是二次元美学或高质量提示词的刚需配置**，角色默认不带光环（参考图集中的光环仅源于《蔚蓝档案》角色原作人设）。
> 2. **严禁写防御性否定句（防「欲盖弥彰」）**：在描写常规角色时，**严禁**写诸如 `no halo`、`the space over her hair is empty air with nothing hovering or glowing` 等防御性语句！在扩散模型注意力机制中，主动提否定词反而在隐空间激活了光环的概念。
> 3. **黄金正解**：**正常、自然地描写角色本身**。专注描写发型走向、发饰贴合（如发夹、发带、耳坠）、头部反光与微风动势，**完全不提光环二字**即可。只有当用户明确指定角色具有光环时，才描写光环。
> 4. **修复轮例外**：如果出图**已经**长出了光环，下一轮必须改用三连否认把它压回去（形状 + 画法 + 否认，写法见 `references/moss-rules.md` G19 补充）。此时 lint 关 11 的 WARN 属于预期，不必清。**一句话：首轮不提这个词，修复轮必须否认到底——两个阶段的做法相反，别混用。**

## 反默认清单

模型的五个出厂设置，每个都要主动打掉一个：

| 出厂设置 | 症状 | 反制写法 |
|---|---|---|
| **居中对称** | 主体正中、地平线居中 | 主体放 0.33/0.66；另一侧显式写成空（G65） |
| **均光无向** | 处处亮、皮肤无立体 | 指定方向 + 质量 + 比例；`the fill side falls three stops under` |
| **纹理均质** | 皮肤布料墙面同一细节密度 | `sharp only on the face, everything past the shoulder already softening` |
| **平均脸** | 对称、无瑕、无记忆点 | `a slightly crooked nose, one eye a little narrower, freckles clustering unevenly` |
| **无瞬间** | 摆拍、素材库感 | 未完成的动作 / 刚留下的痕迹 / 视线还没落到镜头 |

**另外四个高频病灶**：用元素堆叠代替设计（加元素只会变吵）· 用形容词代替参数（`cinematic` `dramatic` 是空转）· 全图同一锐度（真实镜头只有一个焦平面）· **跨稿同模子**（连续几张都用同一个句式开头、同一个词收尾，读者一眼就看出这是模板——换的是题材，节奏也得换）。

---

## 世界规则：模型不会照字面做的那一类

这一组是 160 多张出图反推出来的，违反任何一条都会整张返工。**完整证据在 `references/casebook.md`，摘要索引在 `references/moss-rules.md`。**

| 你以为写了就会 | 实际会发生 | 正解 | 规则 |
|---|---|---|---|
| 写「没有窗棂」 | 四重否认也照画窗格 | 给光一个**会产出正确形状的出处**（屋顶一道裂缝） | G80 补二 |
| 写「低机位贴水」 | 翻成站在岸边往下看 | 水面压窄 + 线要收 + 顶端留一条被切掉的边 | G84 / 补 / 补二 / 补三 |
| 写「这是倒影」 | 画成一块发光的东西躺在路上 | 倒影必须被水面事件打断（涟漪穿过时抖、边缘撕开） | G87 |
| 写「招牌」 | 一定长出可读的字 | 要零文字就**先别叫它招牌**，写成「只有光」 | G90 |
| 写「里面什么都没有」 | 会自己填满 | 写「里面装的是什么、什么颜色的」 | G44 |
| 写「路面毫无细节」 | 自动补上皮线、路缘 | 认下先验再规定它的样子 | G42 |
| 给光源名词 | 把灯画进画面 | 只写落点 + 衰减 + 未照亮区 | G41 |
| 写比例尺 | 人物照旧撑满画面 | 给**同深度水平带的对位句**（头顶比哪个边低多少） | G54/G56 |
| 提示词很长 | 人物被画大 1.3–2.9 倍 | 字数就是尺寸主因：**character 块** 200–320 词，整份 caption 按 `references/word-budget.md` 三档 | G64 |
| 写「一个人走进来」这种名词组 | 先排人再上色，脸全清楚 | 要无脸就写「背对我们」 | G63 |
| 想让图「不像 AI」而加网点/像素 | 完全出不来 | 细小重复单元是死角（G97）；能活的是错位套印、线稿排线 | G96/G97 |
| 两个角色靠得近 | 两个头叠成一块 | 两个 bbox 上边差 ≥画高 8% + 明写空气间隙 | G93 |

---

## 尺寸控制（第二大返工来源）

模型的优先级是 **名字先验 > bbox > 比例句**。所以四把尺，按效果排序：

1. **去名尺**（最有效）：要小就别给它名字——不叫「马克杯」，写「一只带单柄的白釉圆柱」。
2. **公认尺 + 距离**：砖 24cm、地砖 30cm、门 2m、易拉罐 12cm，配上「离镜头几步」。
3. **同深度对位句**：`the top of her head sits a little below the top edge of the lockers`——**那条边必须在画面上水平贯穿**，且必须同一地面线。
4. **裁切尺**（唯一可靠做「巨大」的）：`her forehead runs out past the top edge`。

反过来要**大**，就写「她站在谁旁边」——模型保比值，会把参照物一起放大（G28/G29/G47/G54/G64）。

---

## 目标模型翻译

七维决策是**思考层**，不是输出层。落到具体模型时：

- **MOSS-Image（官方规范对齐）**：
  - **产物选型**：普通场景、人物写真、照片与复杂插画**一律默认使用 Caption（纯文本）**，细节丰富并不自动需要 Layout；只有在**明确文字排版（海报/封面）、多格分镜（multi_panel）或严格物体互锁**时才使用 Layout。
  - **Caption 流程**：本地草稿写为 `{"caption":"..."}` 的 UTF-8 JSON；经 `compile_prompt.py` 编译后**输出为纯文本（Plain Text）**交付用户，直接粘贴进 MOSS 正向提示词框。
  - **Layout 流程**：本地草稿遵循 `references/layout.md`，包含 `width`, `height`, `bbox_coord_space:"abs"`, `bbox_format:"xyxy"`, `summary`, `items` 六个顶层字段；BBox 为左上角绝对像素 `[x1, y1, x2, y2]`。
  - **Layout 编译与交付**：运行 `python scripts/compile_prompt.py draft.json --output prompt.txt`。编译产物为**单行压缩 JSON（`abs_centralized` + `yxyx`，已剥离宽高元数据）**。交付时**必须在 prompt 外部单独标明所需的 `width × height` 尺寸**（如 1536×1024），因为模型正向提示词本身不含画幅尺寸。
- **Anima / NAI**：平铺 tag 串 + 画师串放在**前四分之一**（是「靠前」不是「必须打头」）；一律只给正向。真实分布见 `references/real-corpus.md`「一、第 2 条」。
- **Midjourney / SD / Flux**：自然语言长句 + 参数后缀（`--ar` `--stylize`），不要把 bbox 概念搬过去。
- **视频模型（可灵/即梦/Runway）**：同一套七维，但「瞬间」改成「一个连续动作」，且必须写**不动的那些东西**当锚。

---

## 交付前自检

### 自动（脚本）

```
python scripts/probe.py IMG                     # 出图后测：明度五档/近白面积/饱和方向
python scripts/lint.py DRAFT.json [--swap]      # 草稿十三道关（固定 IP 角色复刻加 --swap 降噪）
python scripts/align_bboxes.py dims REF.png           # 按原图比例自动算 16 倍数高分辨率
python scripts/align_bboxes.py grid REF.png -o G.png  # 反推前铺 10% 网格精确读框
python scripts/align_bboxes.py verify DRAFT.json --ref REF.png --out-draft D_aligned.json --out-overlay L.png --extract-palette  # 16px 吸附 + 背景到前景排序 + 主色采样 + 叠框核验
python scripts/preview.py DRAFT.json --out L.png  # 纯草稿 bbox 预览
python scripts/compile_prompt.py D_aligned.json --output OUT.txt
python scripts/lexicon.py 侧光                   # 差一个词叫什么：7526 条中英词典
python scripts/corpus.py --find 侧光             # 看一万条真提示词里这个词怎么组合（需 --packs）
```

顺序：**有参考图的 Layout 走 网格读框 → align_bboxes verify → lint → 编译**；无参考图的原创、或只出 Caption 的，跳过 align_bboxes 直接 **lint → 编译**（没框可对齐，dims/grid/verify 都没有对象）。`lexicon.py` 和 `corpus.py` 是查词用的，随时可跑；
`--scene` 出 64 条成品场景串，`--cat` 出全分类树，`--neg 词` 查这批人的负向写法。
`corpus.py` 要 42 MB 数据（`python scripts/fetch_lexicon.py --packs` 一次）；
没下也不影响写稿，只有想核对「别人是不是也这么写」时才需要。

### 手过（八条，逐条答得出来才算完）

1. 这张图的**一个主张**是什么？说不出来就重做。
2. 眯眼看，有**一个明确的明度结构**吗？还是一团灰？
3. 阴影里最亮处，仍暗于亮部最暗处吗？
4. 光有**方向和衰减**吗？
5. 主体在三分之一还是正中？正中是有意的吗？
6. 色彩四个角色**各司其职**吗？点缀色 ≤10% 吗？
7. 材质写了**可见行为**吗？不同材质细节级不同吗？
8. 有没有**形容词空转**（cinematic / beautiful / dramatic / masterpiece）？删掉。

默认纪律（**MOSS 口径**）：**零文字、零质量词、零画师串、只给正向、默认叠颗粒层**（用户点名要才破）。

> 这五条里「零质量词」只在 MOSS 成立。10958 条真实 NAI 提示词里 v4.5 有 81.5% 写 `best quality`，用户自己的 NAI 画师串模板也带着质量词——换到 NAI / SD / Flux 时按那个模型的规矩来，别把 MOSS 的禁令带过去（见 `references/real-corpus.md`「三、3.1」）。
>
> 同理，`lint.py` 的 **FAIL 口径也是 MOSS 的**：关 5 禁质量词/器材名、关 7 的人物比例尺、关 8 的明度定调句，都是按 MOSS 单向注意力的脾气标定的。拿一份 NAI 稿去 lint 被判 FAIL，先看是哪一关再决定改不改——**别用脚本的结论去改一个不归它管的模型**。真需要按 NAI 口径过一遍的那天，再加 `--target`，现在靠这一句就够。

**两种用法，别混：**

| 你在哪写 | 用哪一半 | 不用管哪一半 |
|---|---|---|
| 网页端手写（Gemini / ChatGPT / 即梦 / 可灵），或任何非 MOSS 的模型 | 七维决策 · `eye.md` · `composition.md` · `entry.md` 八槽 · `reverse-engineer.md` 反推 · `crop.py` / `look.py` / `probe.py` | `lint.py` · `compile_prompt.py` · `moss-rules.md` 的尺寸与 bbox 硬口径 |
| MOSS（本机生图 / 这个技能原始的目标模型） | 以上全部，再叠 `moss-rules.md` + 十三道关 | — |

前一半是**画面**的知识（哪里亮、谁挡谁、色占多少），换模型只改语法不改内容；后一半是**某一台机器的脾气**（单向注意力、bbox 放大倍数、零质量词），换机器就得重新标定。


---

## 出图后怎么办

**不要重写整份提示词。** 按这个顺序：

1. 有参考图时先跑 `scripts/verify.py 参考图 出图 --tag 名字`——它直接给出逐项差值、
   6×6 明度差矩阵、六类判据的诊断清单（每条带「该改哪句话」）和三联色差热图；
   没有参考图才用 `scripts/probe.py` 单独量出图（mean / dark / mid / nw / p99 / sat / lit vs shadow / soft / strong / flat）。
2. `references/symptoms.md` 找症状 → 它指向「改哪一句」和对应规则编号。
3. 只改那一句，重跑 lint，只重出一张。
4. 新发现的机制写回 `references/casebook.md`，编号续下去。

**数值能证明「暗部总量不足」，不能证明「某个东西没有」**——这是最容易犯的判读错误（G53）。

---

## 这个包不含什么

- 不出图。它只负责写、验、诊断。
- `references/casebook.md` 里所有 G 编号都是**某一台模型（MOSS-Image）的实测结论**。换模型时，G1–G98 的「机制」多半仍然成立（那是提示词语义层面的），但具体阈值（词数、bbox 放大倍数）要重新标定。
- `references/gap-audit.md` 里标记「不做」的题材是有意的空白，不是遗漏。
- 那份「八大美学支柱」的八行表已经撤了（七条互相重叠、落不了地），压成五句放在 `references/eye.md` 末尾当方向看。要核对的具体阈值仍以 `casebook.md` 为准。
- 同类的东西还有一张「核心美学法则」四行表，也撤了——光比衰减、微动与物证、高光锚点这三行本来就是 `lint.py` 关 13 的内容，受光结构面那行在 `references/entry.md` 04 节和 `moss-rules.md` G11（「三个落点，且明确只落这三处」）写得更细。**不要把检查项换一张表再说一遍**：读的人会以为多背一张表就能画好，实际只是把同一件事记了三遍。

---

## 如果你只想记住一句话

> 这张图里有没有一个**不该在那里（或该在却不在）**的东西？没有，就先去找它，再谈光和构图。
>
> 找法、以及「怎么把感受翻成物理量」「只偷一件」「什么时候停」在 `references/eye.md`（1600 字，不看脚本也能读）。
