# 交付自审、V1–V6 审图与 MOSS 物理定律（v11.0）

> 出图前过 **§零 P1–P8**；翻车走 **§一 V1–V6 → §二 分诊 → §三 止损闭环**，重编译见 `SKILL.md` §4。

## 零、交付前自审门禁（P1–P8）

| 门禁 | 核验动作（任一未过禁交付） |
|---|---|
| **P1 实测完备** | 反推/换角已过 `references/reverse-engineer.md` §三 四大支柱（特写/手脚另过 `references/micro-anatomy.md`），`z_layer`/光学拓扑齐备 |
| **P2 画幅与拆框** | 按 `references/moss-layout.md` §二–§三.2：16px 底线/32px 对齐、S/M/L 分档、`>=3` 人逐人拆框、右缘留白 |
| **P3 象限与遮挡** | 统一 `viewer's left/right` + 双锚臂；遮脸已删瞳色/眉眼/微笑词（`references/reverse-engineer.md` §三(c)） |
| **P4 IP 词库** | 涉 IP 角色已按 `references/anime-ip-pack.md` 核 `user:danbooru-db` 剔换装污染；`summary` 零专词 |
| **P5 去画风与截止线** | 默认 100% 去画风（`references/reverse-engineer.md` §二.1）；每框直写明暗截止线（逆光含冲光） |
| **P6 文本与唯一性** | 仅 `'...'` 零 `\"`、多行用 `\n`；LED 写死数字；前景手/路人腿锁单数+切边，长武器锁 `ONE SINGLE` |
| **P7 零反噬** | 零 D 类否定词（`zero glow`/`no watermark`/`rather than the lens`）及字面词 `overhead` |
| **P8 门禁验收** | `lint.py` 与 `deliver_prompt.py`/`batch_deliver.py` 退出码 `0`；Tier A 已验收 `3d.png` |

## 一、六项一票否决审图单（V1–V6 · 跨 IP 通用，任一命中直接 FAIL）

| 编号 | 核验维度 | 对照检查动作 | 一票否决红线（命中即打回，总分封顶 ≤ 6.5） |
|---|---|---|---|
| **V1** | **解剖与手部** | 放大 200% 查手指数量、拇指方向、左右手归属、肩肘连接与持物接触点 | 多指/融指/爪子手/拇指反向/左右手互换/手臂交叉拧断 |
| **V2** | **姿态与朝向** | 并排比对正侧背朝向、头颈俯仰、头眼解耦与微表情、四肢拓扑 | 朝向左右反转、姿态偏离原图、或为露脸破坏原图遮挡动作 |
| **V3** | **几何与比例** | 对照机位俯仰、头身比/透视形变、人物景别占比、脚底落点与道具方向 | 压扁成大头短腿、远景被擅自放大、脚底悬空/踩水、长柄道具反转 |
| **V4** | **主体身份与标志特征** | 核对核心主体辨识度（真人/产品/建筑关键轮廓，或动漫/游戏 IP 按 `references/anime-ip-pack.md` 核准发色发型与标志特征） | 主体认不出、关键材质/标识缺失或错改、多主体特征串色、顶部延展配饰切顶或强改发型致先验打架 |
| **V5** | **影调与画风/媒介** | 对比暗部占比、皮肤/衣物明暗截止线、冲光透洗、色盘与用户原生画风（特殊介质查颗粒/糊感） | 亮部烧白失色、脸部无截止线发平贴纸化、画风被摄影/解剖词拽向半写实或被赛璐璐词压扁、凭空长灯具、或破坏性介质被光滑平涂吞掉 |
| **V6** | **文字与干净度** | 核查招牌/屏幕文字、衣物素面、道具数量、配件边界与画幅边缘 | 乱码字、电子屏变 `88:88`、多余异物/伪影、双剑/多余袖套/多余路人腿等数量溢出 |

> - **反光环效应复核**：即使人数或文字 100% 准确，仍须逐项走完单人发色/瞳色、玻璃/门扇/镜面遮挡与非对称载具首尾朝向复检，禁因局部亮点跳过。
> - **无原图降级**：从零文生图时，V1–V6 以导演意图、物理常识与目标媒介替代原图基准。

## 二、A/B/C/D 根因分诊

| 类别 | 症状 | 鉴别法 | 返修手段 |
|---|---|---|---|
| **A. 3D/BBox 几何** | 压扁、远景放大、切顶、穿模、视角拉平 | 站框 `w/h > 0.60`、净空不足、未拆大道具 | 重跑 `frustum_preview.py`；站框 `1:2.2`–`1:2.8`；拆 `object` 框并理 `bg→fg` |
| **B. Caption 冲突/漏锁** | 爪子手、克隆、画风漂移、右切字、反转、遮脸掰正 | 换 2–3 seed 同位复现且无否定反噬 | 减法只改 1–2 句：删画风词、补截止线/冲光、`>=3` 拆框、前景单数+切边、右缘留白、双锚臂 |
| **C. 采样/分辨率/Seed** | 锁完备，仅偶发小脸糊/指粘连 | 4+ 人 `< 1344x1344` 或换 seed 转移 | 4+ 人升 `>= 1344x1344` 拉近机位；否则换 2–3 seed 或 Inpaint |
| **D. 强先验/否定反噬** | `ZERO GLOW` 冒白雾、`rather than lens` 盯镜头 | 含 `no/zero/without/unlit/rather than + 视觉词` | 删否定与强先验词，换正向冷干物理词（下表） |

### D 类速查（仅限正向；NovelAI/Anima 归 UC/Negative）

| 禁写 | 反噬 | 正向替代 / 删除 |
|---|---|---|
| `unlit candles`, `ZERO CANDLELIGHT GLOW` | 冒火苗/暖白雾 | `cold wax sticks with bare dry black wicks`（非必需则删） |
| `looking away rather than at the lens` | 拉回直盯镜头 | `eyes cast down toward the wet pavement, chin tucked` |
| `info blocks / wireframe boxes with zero micro-text` | 填满乱码段落 | `bare empty matte background margins, minimal 1px corner crosshairs` |
| `front fairing, no windshield` | 触发透明风挡 | `naked stripped bare-frame vintage street motorcycle, exposed round headlamp` |
| `glowing star, no sparkle` | 激活四角星芒 | `completely flat, opaque, matte solid five-pointed paper sticker` |
| `no anime outlines`（留 IP 标签） | 拉回平滑线稿 | 去 IP 标签，显式介质轨在 `summary` + 各 item 写物理媒介特征 |

## 三、统一止损闭环（反越修越远）

1. **冻结 3 骨架**：首版锁定透视走势、主体朝向与遮挡、非对称留白（保骨架 > 修零件）。
2. **1 轮减法微创（≤1 轮）**：只改病灶 1–2 句、不涨字数、克制 `strictly/exact/zero`，修凹陷/暗部禁堆细节词；跑 `draft_archive.py lock-diff` 验零漂移。
3. **归零重写 / 构图绕行（≤1 次）**：同修 `>= 3` 处或微创未救回 → 对照原图归零重写，或换无冲突道具/前景遮挡绕行。
4. **硬止损切工程修补**（复杂交叉腿、深蹲自遮挡、极端枕形仍崩时停改词；非 MOSS 改云端重绘/换参考图）：
   - **Inpaint 抢救**：裁病灶（+12% padding）→ **Flux Kontext / Qwen-Image-Edit**（`0.65–0.85`）或 **SDXL/NoobAI Inpaint + OpenPose** → `ColorMatch` → MOSS 2nd-pass（`0.22–0.30`）。
   - **ControlNet 锁姿**：OpenPose + Depth → Stage A 锁骨架 → 清显存后 Stage B MOSS 2nd-pass（`0.28–0.38`）。

## 四、MOSS 独占实测物理定律（8 条）

> 通用反推几何/画风/截止线/拆框/词库铁律已统一收敛至 `references/reverse-engineer.md` §二–§三（SSOT），此处仅保留 MOSS 引擎特有的 8 条实测物理定律：

1. **电子读数必须写死数字**：LED/屏幕须写精确数字（如 `03:47`），否则默认出 `88:88` 或乱码。
2. **仰俯视角互斥与 `overhead` 禁用**：仰拍（`pitch ≥ 15°`）禁写地板细节；俯拍（`pitch ≤ -15°`）禁写天花吊灯；室内车顶/灯具亦禁写字面词 `overhead`（防误触顶拍门禁），改写 `curved roof lining` / `upper ceiling trim`。
3. **极端枕形透视交 ControlNet**：常规鱼眼/荷兰角/超广角均可文本直出，仅极端 Pincushion 需 ControlNet。
4. **90° 顶拍躺姿防倒置**：平躺俯拍必须写明头部指向的画布边缘并交代双臂各自物理落点。
5. **栏杆 / 窄缝 / 翅膀 / 镜面必写遮挡**：明确前后层次与反射关系防双人穿模。
6. **洗手台 + 水龙头 + 杯子防镜面先验**：三件同框强触发浴室镜先验，不需镜子时拆掉其一。
7. **微光 / 未插电插头 / 数量溢出**：微光夜戏用 `Low-key dim warm-lit` 起笔；未插电插头改写正向冷干词（`loose detached cord with two-prong plug resting on the floor` / `cordless`）；严防双剑、多余袖套等数量溢出。
8. **顶部高饱和延展物空气间隙与纯几何锁**：深色发丝/主体贴近高饱和悬浮或顶部装饰时，写明 `floating cleanly above the crown with clear air gap` 防色溢染发，并用纯几何形状词替代具象解剖隐喻词（二次元/游戏 IP 标志特征细则见 `references/anime-ip-pack.md`）。

## 五、打分阈值（诚实居中）

| 分段 | 判定 | 动作 |
|---|---|---|
| **≤ 6.5** | FAIL / VETO | 命中 V1–V6，打回返修，禁入库 |
| **7.0–7.9** | PASS（不入库） | 偏平，按需 1 轮减法微创 |
| **8.0–8.6** | ARCHIVE ELIGIBLE | `bank_manage.py desensitize` 后入 `references/user_bank.json` |
| **8.7+** | BENCHMARK | 罕见标杆，不轻易给 |

## 六、锁区与避坑账本

1. **回溯/锁区**：`draft_archive.py find <关键词/ID>` → 微创后 `lock-diff <原稿> <修改稿>` 验零漂移。
2. **动态避坑**：`pitfall_ledger.py add --pattern '<正则>' --reason '<原因>' --replacement '<正向替代>'` 写入 `references/moss_pitfalls.json`（上限 **24 条**；满额 `prune --keep 18` 或 `remove <ID>`；`lint.py` 自动加载 `active`）。
