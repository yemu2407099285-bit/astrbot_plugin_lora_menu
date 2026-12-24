# AGENTS.md — 替换与二次开发指南

这个包里**没有任何个人数据**（没有生成记录、没有打分、没有图片、LoRA 列表是空的）。

但有几处是「写死」的，换到你的机器上必须改。按重要性从上到下：

---

## 0. 先跑起来

```bash
cd lora-roulette
node server.mjs        # 或双击 start.bat
```

需要 Node 18+（用到了全局 `fetch`）。

**零 npm 依赖**，不用 `npm install`。前端 preact/htm 已经放在 `public/vendor/`，不联网。

默认访问 <http://127.0.0.1:3000>

---

## 1. 必须替换：ComfyUI 地址

现在不是写死在代码里了，改在页面里：顶栏「实例…」打开弹窗，增删改名字和地址，  
每行都能点「测」先确认能不能连、顺便看那台的底模清单，存完立刻生效。

- 落盘位置：`data/instances.json`（`{ list: [{id,name,url}], active: "id" }`）
- 想手改也行，格式如上，重启生效
- 环境变量 `COMFY` 只在 `instances.json` 不存在时当默认值用
- 地址只在编辑弹窗里出现；下拉、记录、错误提示都只说实例名

> 注意：ComfyUI 需要以 `--listen` 启动才能被其他机器访问。

---

## 2. 工作流 `workflow.json`

这是 ComfyUI 的 **API 格式**工作流，不是网页版拖拽的那个 JSON。

**当前用的是原生加载节点版**（`moss原生加载节点.json`），节点结构：

| 节点           | class_type                                        | 作用                                           |
| ------------ | ------------------------------------------------- | -------------------------------------------- |
| 55           | `UNETLoader`                                      | 底模，`unet_name`                               |
| 54           | `CLIPLoader`                                      | 文本编码器，`type` 必须填 `moss_image`                |
| 35           | `VAELoader`                                       | VAE                                          |
| 53           | `WeiLinPromptUI`                                  | 提示词 + LoRA 一体（`opt_model`→55, `opt_clip`→54） |
| 29           | `EmptyFlux2LatentImage`                           | 尺寸                                           |
| 28           | `KSampler`                                        | 12 步 / cfg 1 / er_sde / sgm_uniform          |
| 26 → 30 → 27 | `ConditioningZeroOut` → `VAEDecode` → `SaveImage` | 负面零化、解码、保存                                   |

> 为什么换原生：云端那台没装 MOSS 专属节点，用 `MOSSImageUNETLoader` / `MOSSImageCLIPLoader`>   
> 会直接被拒。ComfyUI 更新后原生 `UNETLoader` / `CLIPLoader` 就支持 MOSS，两边都能跑。

### 怎么导出

ComfyUI 界面 → 设置里打开 **Dev mode** → 点「Save (API Format)」→ 拿到的 `*_api.json` 改名覆盖 `workflow.json`。

### 服务是怎么注入参数的

服务不认节点 ID，而是按 `_meta.title` 匹配，找不到再按 `class_type` 兜底。  
对应关系在 `server.mjs` 的 `NODE_ROLES`：

```js
weilin:  WeiLinPromptUI            // 提示词 + LoRA 串
latent:  EmptyFlux2LatentImage     // width / height
sampler: KSampler                  // seed / steps / cfg
unet:    UNETLoader                // unet_name（底模）
clip:    CLIPLoader                // 只读不写，用来定位
```

注入的字段：

| 角色                                  | 注入内容                                          |
| ----------------------------------- | --------------------------------------------- |
| `weilin.positive`                   | `<wlr:名称:权重:1:1>, ... ,\n正向提示词`               |
| `weilin.lora_str` / `temp_lora_str` | LoRA 数组的 JSON                                 |
| `latent`                            | `width` / `height`                            |
| `sampler`                           | `seed` / `steps` / `cfg`                      |
| `unet`                              | `unet_name`（有 `ckpt_name` 的加载器则写 `ckpt_name`） |

换工作流时，只要保证有 `WeiLinPromptUI`（或标题含 `prompt editor`）、尺寸节点、`KSampler`、  
`SaveImage`，服务就能认；标题不一样就改 `NODE_ROLES` 里的 `titles`。

---

## 3. 必须替换：底模文件名

**位置 1**：`server.mjs` 的 `DEFAULT_SETTINGS.model`

```js
model: 'MOSS\\moss_image_sft_int8_convrot.safetensors',
```

**位置 2**：界面上左侧设置面板的「底模」输入框（会覆盖代码里的默认值，存在 `data/records.json`）。

值必须和 ComfyUI `models/unet` 里的文件名一致（含子目录，Windows 用 `\\`）。

---

## 4. 必须替换：LoRA 前缀过滤

**位置**：设置项 `settings.loraPrefix`，默认 `'moss'`

```js
// server.mjs DEFAULT_SETTINGS
loraPrefix: 'moss',
```

同步 LoRA 列表时，只保留文件名以 `moss\` 开头的。这样避免把 SDXL / Flux 的 LoRA 混进当前工作流。

**改法**：

- 界面里目前没有暴露，直接改 `DEFAULT_SETTINGS`，或者手动编辑 `data/records.json` 的 `settings.loraPrefix`
- 设成空字符串 `''` = 不过滤，全部同步进来

---

## 5. 其它可调项

| 项           | 位置                                     | 默认         |
| ----------- | -------------------------------------- | ---------- |
| 端口          | `server.mjs` `PORT` 或环境变量 `PORT`       | 3000       |
| 数据目录        | `server.mjs` `DATA_DIR`                | `./data`   |
| 图片目录        | `server.mjs` `IMG_DIR`                 | `./images` |
| 抽卡数量范围      | `DEFAULT_SETTINGS.countMin/countMax`   | 2~4        |
| 权重范围        | `DEFAULT_SETTINGS.weightMin/weightMax` | 0.3~1.0    |
| 尺寸          | `DEFAULT_SETTINGS.width/height`        | 832×1216   |
| steps / cfg | `DEFAULT_SETTINGS.steps/cfg`           | 11 / 2     |
| 生成超时        | `comfyWait(promptId, timeoutMs)`       | 900000ms   |

这些在界面上都能改，改完存在 `data/records.json` 的 `settings` 里，优先级高于代码默认值。

---

## 6. 数据文件

```
data/
├─ loras.json      LoRA 池：[{name, file, enabled, weightMin?, weightMax?, bias?, pinned?}]
│                  由「同步 LoRA 列表」生成；同步时会保留手调的区间/倍率/固定标记
├─ records.json    { settings, records: [...] } —— 所有生成记录和设置
│                  每条记录除 seed/steps/cfg/width/height/model 外，还会存
│                  prompt（正面）和 negative，以及重跑产生的 rerolledFrom
├─ previews.json   { lora名: {image, weight, seed, createdAt} } —— 单 LoRA 预览图
└─ defaults.json   可选的默认设置（不存在就忽略）
images/            生成的图片，记录里存的是 /images/xxx.png 相对路径
```

**重置数据**：删掉 `data/records.json` 和 `data/previews.json`、清空 `images/`，重启即可。

**备份**：直接复制整个 `data/` + `images/`。

---

## 7. 接口速查

| 方法     | 路径                                   | 说明                                                          |
| ------ | ------------------------------------ | ----------------------------------------------------------- |
| GET    | `/api/state`                         | 全量状态                                                        |
| POST   | `/api/settings`                      | 保存设置                                                        |
| POST   | `/api/draw`                          | 只抽不画，返回组合                                                   |
| POST   | `/api/generate`                      | 生成 `{count}` 张                                              |
| POST   | `/api/records/:id/score`             | 打分 `{score}`，1~5 步长 0.5，`null` 清除                           |
| POST   | `/api/records/:id/favorite`          | 收藏 `{favorite}`                                             |
| POST   | `/api/records/:id/loras`             | 改该记录的 LoRA `{loras:[{name,weight}]}`                        |
| DELETE | `/api/records/:id`                   | 删除记录                                                        |
| GET    | `/api/records/:id/prompt`            | 取该图的正面提示词（记录没存就去 ComfyUI `/history` 反查）                     |
| POST   | `/api/records/:id/reroll`            | 换种子重跑 `{promptMode:'record'或'current'}`，复用原图 LoRA 串与参数      |
| POST   | `/api/previews/:name`                | 生成该 LoRA 预览图 `{weight}`                                     |
| DELETE | `/api/previews/:name`                | 删除预览图                                                       |
| POST   | `/api/loras/toggle`                  | `{name, enabled}`                                           |
| POST   | `/api/loras/enable-all`              | `{enabled}`                                                 |
| POST   | `/api/loras/enable-top`              | `{limit}`                                                   |
| POST   | `/api/loras/sync`                    | 从 ComfyUI 拉取 LoRA 列表                                        |
| POST   | `/api/loras/range`                   | 单个 LoRA 权重区间 `{name, weightMin, weightMax}`，传 `null` 恢复跟随全局 |
| POST   | `/api/loras/range-reset`             | 清空所有自定义区间                                                   |
| POST   | `/api/loras/bias`                    | 手填偏好倍率 `{name, bias}`，范围 0.1~10，`null` 复位为 1                |
| POST   | `/api/loras/pin`                     | 固定 / 取消固定 `{name, pinned}`                                  |
| POST   | `/api/loras/pin-clear`               | 清空所有固定项                                                     |
| GET    | `/api/combos?size=3&minN=2&limit=30` | 组合排行，`size` 2~6，从 records 实时派生                              |
| POST   | `/api/loras/pin-combo`               | 一键固定整组 `{names, weights?, replace?}`，权重会锁成固定值               |
| GET    | `/api/health`                        | ComfyUI 连通性                                                 |

---

## 8. 评分算法

只统计**已打分**的记录：

```
weighted_avg = Σ(分数 × 权重) / Σ(权重)    ← 排行主指标
plain_avg    = Σ(分数) / 样本数
credit       = Σ(分数 × 权重)
```

`weighted_avg` 会把「高权重时表现好」和「低权重陪跑」区分开。

### 组合统计

```
combo_key = 组合内 LoRA 名排序拼接（与记录里的顺序无关）
plain_avg = Σ分数 / 样本数
shrunk    = (Σ分数 + λ×全局均分) / (样本数 + λ)      λ = 2
```

组合排行按 `shrunk` 排序，样本少的向全局均分收缩，避免一条满分冲榜。

### 抽卡倍率

```
mult = clamp(base, 0.1, 10) ^ biasStrength
base = 1                          （biasMode=off 或无评分样本）
     = 0.5 + weighted_avg/5×1.5   （biasMode=score，0~5 → 0.5~2.0）
     = 2.0 - (名次/末位)×1.5       （biasMode=rank，首名 2.0 → 末位 0.5）
     = lora.bias                  （biasMode=manual）
```

强度 1 时评分/排名模式最大最小差 4 倍；`biasStrength` 是整体指数，0 = 退化成均匀。

### 抽卡顺序

1. 取 `pinned === true` 的 LoRA，直接入结果并记 `pinned: true`
2. 随机池 = `enabled !== false` 且未被固定的 LoRA
3. 按 `countMin~countMax` 抽**额外**数量（这个区间不含固定项）
4. 加权模式走 `pickWeighted`（不放回），关闭走 `pickRandom`

所以画面总数 = 固定数 + 额外数，且固定项绝不会重复出现。

`settings.pinnedOnly === true` 时跳过第 2、3 步：只跑固定项，不加任何随机。  
这个开关就是界面右上「固定 LoRA」区里的「只跑固定的，不加随机」。

---

## 9. 常见问题

**生成一直失败 / health 是红点**

→ ComfyUI 没开，或地址不对。先访问 `http://你的地址:8188/system_stats` 确认。

**报 `Unknown parameter` 或节点注入无效**

→ 工作流里没有对应 `_meta.title` 的节点。看第 2 节，改 `NODE_ROLES` 或改节点标题。

**LoRA 被忽略**

→ 工作流里没有接 `LoRA Text Loader`，或者 `lora` 角色没匹配到节点。

**同步 LoRA 列表是空的**

→ `loraPrefix` 过滤掉了。设成 `''` 试试。

**图片打不开**

→ 记录里存的是 `/images/xxx.png`。如果只复制了 `data/` 没复制 `images/`，图就丢了。

**想要真正的并发出图**

→ 这是 ComfyUI 队列决定的，本应用只是把请求并行提交，ComfyUI 侧仍然串行。

---

## 10. 代码结构

```
server.mjs        单文件后端：HTTP、静态文件、ComfyUI 客户端、工作流注入、统计
public/app.js     Preact 单文件前端（用 htm 模板，不用 JSX/构建）
public/index.html import map 指向 vendor
public/vendor/    preact + hooks + htm（本地化，锁定版本）
workflow.json     ComfyUI API 格式工作流
```
