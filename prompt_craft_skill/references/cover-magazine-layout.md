# 扩展配方：满版同人 / 杂志多格封面排版（Cover & Multi-Panel Playbook）

<!-- back -->
返回：总入口 `SKILL.md`｜相关：`references/composition.md`、`references/layout.md`、`references/moss-pages.md`

> **边界声明**：`prompt-craft` 默认遵循「一图一主张、低活动区留白、MOSS 零文字」。**仅当用户明确要求**制作同人志封面、AV/成人向封面插画、杂志海报拼贴、多格满版排版或强调「不留白 + 多层文字贴纸」时，才启用本配方；普通单幅插画/摄影请回到 `SKILL.md` 七维决策与 `aesthetic/b-composition.md`。

---

## 一、十条核心硬规（用户实测偏好）

1. **主图人物要大**：半身或全身近距离特写，占据画面视觉中心或主要一侧大面积。
2. **满版不留白**：元素高密度铺满画布，主题道具与文字必须**叠压（overlap）在人物与分镜面板之上**，背景用柔和渐变与光斑填实，不留大块纯白死空。
3. **分镜面板必须存在**：不能只剩单张主图，每张必须带独立分镜格子，且各分镜姿势与表情绝不重复。
4. **每次强制 `new layout`**：明确声明新布局，禁止沿用上一张的面板排列骨架。
5. **道具强绑定题材**：禁止拿通用贴纸硬套，装饰物必须直接来自当前场景道具。
6. **光线偏亮通透**：优先明亮白天阳光或明快室内光（除非用户点名夜景），搭配高光光泽与闪烁粒子。
7. **体型与气质按需写清**：明确指定娇小、贫乳、巨乳、漂亮、冷艳等具体体型特征与服装半褪/敞开状态。
8. **多层次变化文字**：兼顾倾斜、弧形、竖排、爆炸框、贴纸、手写体、印章体，形成纵深叠层。
9. **严禁商业垃圾标注**：禁止生成价格（¥/円）、发行商、制作人、条形码、ISBN 等商业信息。
10. **常用竖版画幅**：`1024×1536` 或 `1080×1920`（使用 MOSS Layout JSON 时保持 `1024×1536` 或 16 的倍数）。

---

## 二、9 段式完整英文提示词结构

按单向因果顺序组织，先定题材、年龄与空间布局，再写受光与色板：

1. **定位句与题材**：首句写明作品类型（如 `doujinshi cover illustration` / `adult magazine cover style anime illustration`）并点名核心题材。
2. **成年声明**：固定写入 `All characters are adult women in their twenties.` 锁定角色成年，不写多余免责声明。
3. **布局声明（强调 `new layout`）**：写明 `new layout`，说清主图人物位置与占比、分镜面板数量/形状/排列方式、以及文字落位区域。
4. **主图人物**：体型特征、发色发型、服装半褪或敞开状态、外露部位、表情（`tease`、`wink`、`ahegao`、`flustered`）、具体动态与受光面。
5. **分镜面板（Panels）**：数量（通常 3–5 格）、几何形状、薄白边（`thin white gutters`）与细黑框（`black frame lines`）；**每格只写一句简洁场景，姿势与表情互不重复**。
6. **题材专属叠压道具**（明确写 `overlapping the main character and panels`，见下表）。
7. **固定多层次文字清单**（使用虚构角色名，禁止价格/发行标注）：
   - 巨型日文标题（指明颜色、白色描边、排布方向、是否倾斜）
   - 英文大写副标题
   - 角色名字标签
   - 红色印章 `「撮りおろし」`
   - 对白气泡（speech bubble）
   - 黄色斜标签（tilted yellow tag）
   - 白色手写短句（white handwritten line）
   - 粉色圆形贴纸 `「完全保存版」`
   - 边缘拟声词（如 `ドキドキ`、`きらきら`、`わくわく`）
8. **色板与光线**：给出 4–5 个明确色值或色彩组合，说明白天阳光/高亮光泽与闪烁质感。
9. **收尾统一词**：末尾保留 `thin white gutters, black frame lines, sparkles, soft gradient behind`。

---

## 三、常用题材专属道具与拟声词库（12 类）

| 题材 | 专属叠压道具（严禁跨题材乱套） | 推荐边缘拟声词 |
| :--- | :--- | :--- |
| **医院 / 诊所** | 就诊牌、病历夹、输液架、听诊器、胶囊药片、体温计、医用胶布 | `ドキドキ` / `びくっ` / `じゅるっ` |
| **航班 / 空乘** | 小桌板、登机牌、行李牌、安全带扣、云朵舷窗、机舱指示灯 | `わくわく` / `ぷしゅっ` / `ドキドキ` |
| **神社 / 巫女** | 木质鸟居、御守、绘马、铃铛注连绳、折扇、飘落樱花瓣 | `しゃらん` / `きらきら` / `ぽわぽわ` |
| **咖啡厅 / 女仆** | 手写菜单板、托盘、拉花咖啡杯、奶油蛋糕、蕾丝杯垫、银勺 | `きらきら` / `とろーん` / `あまあま` |
| **电车 / 通勤** | 吊环、车窗倒影、车票、路线牌、到站提示灯、通勤包肩带 | `ガタンゴトン` / `ドキドキ` / `ぎゅっ` |
| **魔法少女 / 奇幻** | 发光魔法阵、塔罗/变身卡牌、魔杖星芒、飘带缎带、宝石挂坠 | `きらきら` / `きゅぴーん` / `ふわふわ` |
| **校园 / 教室** | 黑板擦、粉笔、课桌角、学生证、笔记夹、百叶窗光影、帆布书包 | `ドキドキ` / `こそっ` / `ざわわ` |
| **温泉 / 旅馆** | 柏木水桶、折叠手巾、浴衣腰带、竹制隔扇、温泉蛋、木屐、水汽 | `ぽかぽか` / `とろん` / `ちゃぷん` |
| **海滩 / 泳装** | 沙滩排球、太阳镜、刨冰杯、遮阳伞边、贝壳、防晒霜瓶、水花 | `きらきら` / `ぱしゃっ` / `わくわく` |
| **办公室 / OL** | 员工工牌、文件夹、领口纽扣、百叶窗、黑框眼镜、黑咖啡纸杯、高跟鞋 | `ドキドキ` / `ぎくっ` / `しーん` |
| **直播间 / 主播** | 环形补光灯反光、兔耳耳机、麦克风防喷罩、弹幕悬浮框、爱心打赏气泡 | `きらきら` / `きゅん` / `わいわい` |
| **便利店 / 打工** | 扫码枪、围裙胸牌、收银小票、热饮柜、关东煮纸杯、自动门光斑 | `ピッ` / `ドキドキ` / `きらきら` |

---

## 四、7 套现成几何分镜 `bbox` 坐标骨架（`1024×1536`）

所有骨架均已预先对齐 16 的倍数，并按 `layout.md` 拆出独立分镜格与逐项 `text` 框；**每次切换布局时直接选用不同编号，杜绝撞车**：

| 代号 | 布局形态 | 主图与分镜配置 | 现成 JSON 骨架 |
| :--- | :--- | :--- | :--- |
| **L1 圆形纵列** | 主图居左 65% 高，右侧纵排 3 圆格 | 适合主图单人侧身/斜靠 | [L1_circle_column.json](./cover-layouts/L1_circle_column.json) |
| **L2 蜂窝六边形** | 主图居中偏下，左右交错 4 六边形格 | 适合主图正脸撩人、元素对称环绕 | [L2_hexagon_cluster.json](./cover-layouts/L2_hexagon_cluster.json) |
| **L3 倾斜带状** | 主图中央斜带，上中下 3 条倾斜带格 | 适合强动感/抓拍速度感题材 | [L3_diagonal_strips.json](./cover-layouts/L3_diagonal_strips.json) |
| **L4 电影胶片** | 主图占右 2/3，左侧贯通 4 格胶片条 | 适合连拍记录/偷拍/写真感 | [L4_film_strip.json](./cover-layouts/L4_film_strip.json) |
| **L5 车窗 / 格窗** | 主图前景贴近，背景 3 格圆角窗格 | 适合电车、航班、咖啡厅窗边 | [L5_window_panes.json](./cover-layouts/L5_window_panes.json) |
| **L6 卡片扇形** | 主图居上/右前倾，底部 3 张扇形卡片 | 适合魔法少女、偶像、卡牌/写真集 | [L6_fan_cards.json](./cover-layouts/L6_fan_cards.json) |
| **L7 拍立得挂绳** | 主图居下仰角，顶部挂绳夹 3 张拍立得 | 适合日常试衣、旅游、情侣互动 | [L7_polaroid_string.json](./cover-layouts/L7_polaroid_string.json) |

### 使用 Layout 骨架时的体检与编译命令

```bash
# 1. 预览分镜与文字 bbox 落位，确认没有相互压死脸部
python scripts/preview.py references/cover-layouts/L1_circle_column.json --out cover_preview.png

# 2. 用封面豁免模式跑自检（豁免居中/单幅留白/单一地平线误报，仍严查坐标/越界/text/漂白）
python scripts/lint.py my_cover_draft.json --mode cover

# 3. 编译为 MOSS 单行 JSON（外部手动标注画幅 1024×1536）
python scripts/compile_prompt.py my_cover_draft.json --output cover_prompt.txt
```

---

## 五、成品范例

### 范例 A：纯英文 9 段式封面 Prompt（电车通勤主题 · L5 车窗布局）

> 适用场景：直接贴入支持长英文排版词的模型，或作为写纯英文提示词的对照标准（1024×1536 竖版）。

```text
doujinshi cover style anime illustration, morning commuter train theme, All characters are adult women in their twenties. new layout with a large close-up foreground heroine rising from the lower center-right and occupying two-thirds of the canvas height, while the background is divided into three rounded train-window inset panels with thin white gutters and black frame lines, and multi-layered typography filling the upper and lower borders with zero empty margin. Bright crisp morning sunlight streaming diagonally from upper right, warm golden rim light and glossy specular highlights on skin and hair. Main heroine is a slender adult woman with long chestnut-brown hair in a loose side ponytail, wearing an unbuttoned crisp white office blouse with a loosened navy ribbon tie and lifted pleated skirt hem showing lace garter straps, glancing back over her shoulder with a flustered teasing wink and slightly parted glossy lips. Three distinct rounded window panels show non-repeating scenes: panel one shows her gripping an overhead train strap with eyes wide in surprise; panel two shows a close-up of her flushed face pressed near sunlit window glass; panel three shows her seated with skirt hem tucked up and shy smile. Train-themed props—hanging white hand straps, magnetic commuter pass, route sign strip, and sunlit dust sparkles—overlap both the main heroine and the panel borders. Multi-layered Japanese and English graphic text without any price or publisher marks: giant tilted sky-blue Japanese main title "朝の満員電車でひみつ" with thick white outline across the top, uppercase English subtitle "MORNING COMMUTER EDITION", fictional character name tag "Natsuki", red rectangular stamp "撮りおろし", speech bubble reading "だめ、見られちゃう…♡", tilted yellow banner "特別増刊号", white handwritten note "次の駅まで二人きりだね" at bottom left, pink circular sticker "完全保存版" at bottom right, and sound effects "ドキドキ" and "ガタンゴトン" along the panel edges. Palette of #EEF9FF sky cream, #3498DB commuter blue, #FF6B9D blush pink, #FFE055 sunny yellow, and #24304A navy shadow, thin white gutters, black frame lines, sparkles, soft gradient behind.
```

### 范例 B：MOSS Layout JSON 精确控位模式

当需要**确保「撮りおろし」「完全保存版」和巨型日文标题一字不错地落在指定位置**时：
1. 复制 [L1_circle_column.json](./cover-layouts/L1_circle_column.json) 到工作草稿 `my_cover.json`；
2. 将 `items` 中 `label: "character"` 的 `caption` 替换为你选定的角色卡（或具体人物描述）+ 题材服装；
3. 将各 `panel` 和 `overlapping_props` 的 `caption` 替换为当前题材动作与道具；
4. 逐项修改每条 `text` 的 `text` 字符串（保留**一处文字一个 `text` 框**原则）；
5. 跑 `lint.py my_cover.json --mode cover` 通过后，用 `compile_prompt.py` 编译成单行 JSON 配合 `1024×1536` 出图。
