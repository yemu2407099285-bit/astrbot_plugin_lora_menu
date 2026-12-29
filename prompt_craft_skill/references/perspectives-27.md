# 3D 透视强度阶梯速查表（5 档 27 镜 · 与 `assets/frustum_3d_moss.html` 一一对齐）

> **选型原则**：优先按用户想要的**画面变形程度（第 1 档 → 第 5 档）**选型，沟通时用大白话名称，底层 ID 与 3D 视锥工具严格对应（`SKILL.md` §3）。**反推铁律**：强透视**严禁只写焦段数字或写死 `N-head`**，改写下方「可见几何形变描述词」；clean 插画或 `--swap` 剥离标注 `[opt-photo]` 的暗角词。

## 一、第 1 档 · 上帝微缩模型感（完全不变形、横平竖直）

| ID | 大白话名称（原专业名） | 参考 FOV | 可见几何形变描述词 |
|---|---|---|---|
| `axon_iso` | 45° 斜角微缩模型视角（等轴测） | 80° | `clean orthographic isometric cutaway view with parallel non-converging lines, flat scale from foreground to background, elevated 35-degree diorama angle` |
| `oblique` | 正面平推盒子视角（斜二测） | 80° | `orthographic oblique cavalier projection showing flat front facades with parallel receding depth` |

## 二、第 2 档 · 正常人眼视角（日常最自然，建筑竖线笔直 · 常规首选）

| ID | 大白话名称（原专业名） | 参考 FOV | 可见几何形变描述词 |
|---|---|---|---|
| `rect_1pt` | 走廊居中纵深视角（一点透视） | 75° | `strict one-point central perspective, parallel corridors, floor tiles, and ceiling beams converging tightly to a single central vanishing point with foreshortened depth recession` |
| `rect_2pt` | 街角转弯自然立体（两点透视） | 75° | `crisp two-point corner perspective with upright level verticals and two strongly angled side walls rushing outward to dual horizon vanishing points` |
| `rect_3pt` | 强烈仰拍 / 俯拍压迫感（三点透视） | 80° | `steep three-point perspective tilting verticals sharply inward toward an overhead or nadir vanishing point; closest limb or boot dramatically foreshortened and enlarged while the far end tapers back` |

## 三、第 3 档 · 超广角拉宽气势（视野极大，竖线尽量笔直或只微弯）

| ID | 大白话名称（原专业名） | 参考 FOV | 可见几何形变描述词 |
|---|---|---|---|
| `pannini_arch` | 超广角建筑大气视角（建筑帕尼尼） | 110° | `wide architectural Pannini projection with upright distortion-free verticals and sweeping foreground depth` |
| `pannini` | 极宽宏大空间拉伸（帕尼尼广角） | 120° | `ultra-wide architectural Pannini projection keeping upright pillars straight while sweeping left and right foreground surfaces boldly outward with wide spatial pull` |
| `barrel` | 微微鼓包的老镜头广角（桶形畸变） | 115° | `wide-angle perspective with pronounced outward barrel curvature bowing straight doorframes and edges` `[opt-photo]` |
| `pincushion` | 边缘向内微收镜片（枕形反曲·建议 ControlNet） | 70° | `pincushion optical curvature pulling outer frame lines inward toward the center` `[opt-photo]` |

## 四、第 4 档 · 强鱼眼大弯曲（贴镜手脚极度放大，四周墙面弯成弧线）

| ID | 大白话名称（原专业名） | 参考 FOV | 可见几何形变描述词 |
|---|---|---|---|
| `equidistant` | 经典强弯曲鱼眼（等距鱼眼 · 高遵循） | 180° | `extreme convex hemispherical fisheye bulge enlarging the nearest hand, face, or object toward the lens center while straight walls, railings, and skylines bow steeply inward into curved arcs` `[opt-photo: subtle corner vignetting]` |
| `thoby` | 中心放大艺术鱼眼（托比鱼眼） | 180° | `Thoby artistic fisheye balancing dramatic center expansion with graceful curved edge wrap` |
| `equisolid` | 饱满圆润强鱼眼（等立体角鱼眼） | 180° | `equisolid hemispherical fisheye with strong central magnification and compressed outer rim` |
| `stereographic` | 球面环绕大广角（球极平面） | 150° | `stereographic wide-sphere projection curving outer edges smoothly while preserving local round shapes` |
| `ortho_sphere` | 水晶球包裹视角（正交球面） | 180° | `orthographic crystal-ball spherical projection wrapping the scene onto a circular convex globe` `[opt-photo: dark outer vignette]` |
| `cyl_h` | 横向大弧度全景拉卷（水平柱面） | 150° | `four-point horizontal cylindrical panorama keeping verticals straight while curving horizontal lines into arcs` |
| `cyl_v` | 竖向大弧度高耸拉卷（垂直柱面） | 150° | `vertical cylindrical perspective bending tall facades and upper canopies in a continuous vertical sweep` |
| `equirect` | 360° 全景展开（等距全景） | 240° | `equirectangular unwrapped panorama stretching an entire room or street across a continuous undulating horizon` |

## 五、第 5 档 · 极限超现实扭曲（实验玩法 · 仅 `--lab` 或 3D 预览）

> 以下 10 种含 7 种地图投影，在扩散模型中遵循度较低，容易退化为泛椭圆全景，仅在实验探索或配合 3D 视锥工具时选用。

| ID | 大白话名称（原专业名） | 参考 FOV | 可见几何形变描述词 |
|---|---|---|---|
| `tiny_planet` | 整个世界卷成悬浮圆球（小行星） | 260° | `stereographic spherical wrap bending the entire ground plane, street, and horizon into a closed floating circular mini-world around the subject` |
| `six_point` | 360° 全方向包圆扭曲（六点全向） | 320° | `six-point omnidirectional spherical perspective curling ceiling, floor, and side walls into a continuous wrap` |
| `dual_fisheye` | 前后双半球同框（双半球鱼眼） | 260° | `dual back-to-back hemispherical fisheye diptych showing front and rear spaces side by side in twin circular lenses` |
| `mercator` | 顶部剧烈拉伸柱面（墨卡托·实验） | 200° | `Mercator cylindrical wide panorama with upright center architecture and dramatically stretched upper edges` |
| `lambert_cyl` | 上下压扁宽屏环景（兰伯特·实验） | 220° | `Lambert cylindrical panorama compressing upper sky and lower ground into sweeping horizontal bands` |
| `miller` | 柔和宽幅环景展开（米勒·实验） | 220° | `Miller cylindrical panorama offering broad sweeping space with gentle vertical compression` |
| `aitoff` | 椭圆全景画幅包裹（艾托夫·实验） | 260° | `Aitoff elliptical panoramic projection framing the environment inside a sweeping oval horizon` |
| `hammer` | 柔和圆角椭圆环景（哈默·实验） | 260° | `Hammer equal-area oval projection curving space symmetrically toward soft rounded corners` |
| `sinusoidal` | 上下收尖波浪扭曲（正弦曲面·实验） | 260° | `sinusoidal wave-warped projection pinching the upper and lower frame edges into converging peaks` |
| `mollweide` | 地球仪弧面包裹（摩尔魏特·实验） | 260° | `Mollweide elliptical globe projection enclosing the scene in a broad curved oval world` |
