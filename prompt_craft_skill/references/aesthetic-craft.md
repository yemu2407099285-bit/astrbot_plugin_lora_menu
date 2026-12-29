# 美学工艺、物理材质与角色降噪协议（Aesthetic Craft v11.0）

> **Scope Gate**：仅用于**从零独立创作**（4+1 协同跳过）。**贴图反推 / `--swap` 默认走 `references/reverse-engineer.md` §二.1「去画风默认」**——跳过 §一载体注入与文末重度介质锁，仅在原图或用户**显式要求**实体媒介时启用。

## 一、载体外壳与材质色盘落地（仅显式介质时启用）

- **实体载体**：明确指定手工纸（`celadon laid paper` / `unbleached cotton rag paper`）、Riso、旧杂志页、35mm 彩负或微凸 CRT 屏时，用介质颗粒、油墨吸收消解塑料味（东亚纸张见 `references/east-asian-poster.md`）。
- **衔接色彩双轨（见 `references/director-core.md` §二.3）**：高反差戏眼轨中，仅让唯一“戏眼”走高反光/釉面，其余走哑光防反光互抢；哑光纪实轨用褪色材质色配 `lifted matte blacks`，避纯黑死块与荧光色。
- **非摄影载体全句一致**：用 Riso、炭笔、版画时，全句统一为平涂油墨/网点/干笔擦痕，禁混入 `crisp reflection / volumetric skylight` 洗回写实 CG。

## 二、材质 × 接触光响应矩阵（替代空洞风格词）

禁用 `retro / vintage / old / cinematic`；按材质锁接触光响应，在交界处按需埋 **1–2 处**自然磨损：

| 材质类别 | 接触光响应 | 可直接粘贴的微观状态词 |
|---|---|---|
| **吸光粗哑光**（棉麻/粗陶/水泥） | 宽半影软衰减、零镜面高光 | `matte chalky weave with soft velvety penumbra across folds, slight pilling at cuffs` |
| **磨砂半哑光**（阳极铝/老漆木） | 拉丝长条柔高光、边沿掉漆 | `brushed anodized satin sheen, hairline scuffs catching key light along beveled edges` |
| **高反光/湿润面**（釉瓷/湿柏油/玻璃） | 锐利镜面高光与暗部倒影断裂 | `sharp specular glint breaking across damp micro-ripples, high-contrast edge reflection` |
| **半透明有机/纸感**（油纸/棉纸/薄翼） | 逆光透亮、边缘纤维发毛 | `translucent edge glow when backlit, faintly visible fiber grain along the torn lip` |
| **磨损交界（限 1–2 处）** | 打破 CG 均匀接缝 | `peeling paint exposing oxidized steel at the frame corner`, `darkened damp grout hugging the ceramic seam` |

## 三、角色降噪、环境吞没与冷面去表演化

- **3 锚点去影楼立绘**：原创氛围图仅保留 3 个辨识锚点（发色发型 / 1 处标志服装轮廓或主色 / 1 处核心配饰），删光无关微件；实拍/版画优先用物理 3 锚点替角色全名。
- **强制环境吞没**：角色须带至少 **1 项物理/光学遮蔽**（逆光吃半边轮廓、前景草木/栏杆遮半脸、缩在底部留白区背对镜头），不为照亮脸洗掉氛围。
- **越荒诞越冷面**：荒诞/超现实题材禁夸张营业表情，改用克制平视机位配零表演神态。

> **重度介质同桶锁（仅显式破坏性介质轨生效；常规 `--swap` 跳过）**：当显式指定 `film grain / 35mm film`、版画、CRT、复印或厚涂时，Spatial 轨每个 `character` 须同步补写同桶颗粒/纹理词（对齐 `scripts/lint.py` 关 9b），防人物退化为光滑赛璐璐。
