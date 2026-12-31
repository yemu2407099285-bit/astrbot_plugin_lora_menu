# 绘图终端（lora menu）安全远程接入说明（审计整改版 v2，2026-12-21）

> 目标：让手机 / 另一台设备安全访问电脑上的「圣翼生图台」。
> **默认行为零变化**：不设置 `LORA_MENU_HOST` 时，仍只监听 `127.0.0.1:5179`，与原来的 AstrBot 桌面端完全一致。

## 一、快速开始（推荐：Tailscale）

1. 电脑和手机都安装 Tailscale，并登录同一个 tailnet。
2. 电脑上执行 `tailscale ip -4`，记下 `100.x.y.z`。
3. 首次设置口令（**scrypt + 独立随机盐**，只存 hash 不存明文）：
   ```powershell
   cd "<你的 AstrBot 插件目录>\astrbot_plugin_lora_menu"
   .\start_remote_server.ps1 -SetupPassword
   ```
4. 启动（监听 `0.0.0.0:5179`，强制口令登录）：
   ```powershell
   .\start_remote_server.ps1 -BindHost 0.0.0.0 -AllowHosts "100.x.y.z"
   ```
5. 手机浏览器打开 `http://100.x.y.z:5179/`，或在 seraph-mobile-apk 的「电脑端服务器地址」里填
   `http://100.x.y.z:5179`。未登录时页面会自动弹出口令登录框。

### Cloudflare Tunnel / 其他 HTTPS 反代

Windows 固定隧道启动器需要先安装 cloudflared，配置好自己的命名隧道，并按上文设置访问口令。隧道应指向本机的 `http://127.0.0.1:5179`。默认读取用户目录下的 `.cloudflared/config.yml`，默认隧道名为 `seraph`。

- 在插件目录运行 `.\start_seraph_remote.ps1 -AllowHosts "你的实际域名" -CheckOnly` 可只检查路径，无需启动隧道。实际运行时去掉 `-CheckOnly`。双击批处理时也可按提示填写域名。
- 允许域名、隧道名和配置文件路径可用 `LORA_MENU_ALLOW_HOSTS`、`LORA_MENU_TUNNEL` 和 `LORA_MENU_TUNNEL_CONFIG` 指定。程序不在 PATH 时，分别设置 `LORA_MENU_CLOUDFLARED`、`LORA_MENU_NODE` 和 `LORA_MENU_PYTHON` 为可执行文件的完整路径。Python 环境需安装本插件依赖。
- 此启动器会启用扩展模块和强制口令登录。请勿与占用 5179 的普通 AstrBot 后端同时启动。启动器不会停止其他隧道或接管未启用口令的服务。仅检查路径无法验证登录、隧道凭据或公网连通性。

隧道把 `https://seraph.example.com` 转给本机 `http://127.0.0.1:5179` 时，`LORA_MENU_HOST` 可以保持 `127.0.0.1`，
但要 `-ForceAuth`（即 `LORA_MENU_REQUIRE_AUTH=1`）让本机绑定也强制登录（本机 loopback 直连仍免登录给 AstrBot 桥），
并且 **必须把反代地址显式写进 `-TrustedProxies`**，否则不采信任何 X-Forwarded-*：

```powershell
.\start_remote_server.ps1 -ForceAuth -AllowHosts "seraph.example.com" -TrustedProxies "127.0.0.1"
# cloudflared tunnel run --url http://127.0.0.1:5179 seraph
```

## 二、环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `LORA_MENU_HOST` | `127.0.0.1` | 监听地址。`0.0.0.0` / Tailscale IP = 远程模式，**强制口令鉴权**；无口令 `exit 1` |
| `LORA_MENU_ALLOW_HOSTS` | 空 | 逗号分隔 Host/域名白名单（支持 `https://` 前缀、`:port`、`*.example.com`），防 DNS Rebinding |
| `LORA_MENU_PASSWORD` | 空 | 明文口令环境变量；**统一规则 12–256 位、无换行/空白口令**（`validatePassword`）；只进内存 |
| `LORA_MENU_PASSWORD_FILE` | 空 | 文件第一行口令，同一 `validatePassword` 规则 |
| `LORA_MENU_AUTH_FILE` | `_core/data/remote-auth.json` | 只接受 `passwordScrypt: "scrypt$N=32768,r=8,p=1$<salt>$<hash>"`（`-SetupPassword` 生成）；明文字段和旧 sha256 一律报错 |
| `LORA_MENU_REQUIRE_AUTH` | 空 | `1`：监听 127.0.0.1 也强制口令（Cloudflare Tunnel 用） |
| `LORA_MENU_TRUSTED_PROXIES` | 空 | 逗号分隔的**可信代理 socket 对端地址**（如 `127.0.0.1` 或 CIDR）。只有它们发来的 `X-Forwarded-For` / `CF-Connecting-IP` / `X-Forwarded-Proto` 才被采信；默认一律只认真实 socket 对端 |
| `LORA_MENU_SESSION_HOURS` | `12` | 会话小时数 1–168 |
| `LORA_MENU_MAX_SESSIONS` | `32` | 内存会话数上限（满了先过期清理，再淘汰最老会话） |
| `LORA_MENU_GEN_MAX_ACTIVE` / `..._MAX_PER_SESSION` | `4` / `2` | 全局 / 单会话并发出图上限 |
| `LORA_MENU_GEN_MAX_QUEUE` / `..._QUEUE_TIMEOUT_MS` | `20` / `120000` | 有限排队人数 / 排队超时 |
| `LORA_MENU_GEN_TASK_TIMEOUT_MS` | `600000` | 单任务超时（过期释放名额） |
| `LORA_MENU_GEN_DUP_WINDOW_MS` | `4000` | 同会话同内容重复提交抑制窗口 |
| `LORA_MENU_PORT` | `5179` | 原样（未改） |

## 三、鉴权与限速（`_core/remote-auth.mjs` + `_core/server.mjs`）

- `POST /api/auth/login`：JSON `{"password":"..."}` → `200 {"ok":true,"expiresIn":43200}` + `Set-Cookie: lm_session=...; Max-Age=...; Path=/; HttpOnly; SameSite=Lax[; Secure]`
  - 会话 Token = `crypto.randomBytes(32).toString('base64url')`，只存内存 Map；`crypto.timingSafeEqual` 比较 scrypt 派生值。
  - 口令存储：**scrypt，N=32768,r=8,p=1，每口令 16 字节独立随机盐**，格式 `scrypt$N=...,r=...,p=...$salt$hash`；无明文、无旧 sha256。
  - `Secure` 只在 `req.socket.encrypted` 或 **来自显式可信代理** 的 `X-Forwarded-Proto: https` 时加。
  - 登录失败：同来源 10 分钟 5 次 → 锁 15 分钟（`429` + `Retry-After`）；**全站 10 分钟 40 次 → 全站锁 5 分钟**。`clientKey` 默认用真实 socket 对端，`X-Forwarded-For` 只在 `LORA_MENU_TRUSTED_PROXIES` 里才认。
  - 会话数 > `LORA_MENU_MAX_SESSIONS` 淘汰最老，防止内存耗尽。
- `POST /api/auth/logout` 删内存会话 + `Set-Cookie ... Max-Age=0`；前端成功才清缓存，失败 toast「注销失败」。
- `GET /api/auth/session` / `GET /api/health` 公开。
- 未登录：除公开静态（`/`、`/index.html`、`/login.html`、`/manifest.json`、`/sw.js`、`/icons/*`、`/favicon.ico`）外，`/api/*` 一律 `401`。
  **本机直连例外**：真回环 socket + 回环 Host 且无转发头（`isLocalOperator`）视为本机操作者，免口令——
  这正是 AstrBot plugin 的 `127.0.0.1` 请求桥（`_http`）能继续正常工作的保证。
- Host/Origin：白名单 Host（`LORA_MENU_ALLOW_HOSTS` + 监听 IP + 回环）才通过；Origin 必须与本次 Host 同 host，
  支持 `http://` 与 `https://`；无 Origin 时 `sec-fetch-site` 的 `cross-site/same-site` 拒绝。

## 四、远程权限隔离（高危操作默认仅限本机）

`remoteAuth.authRequired && !remoteAuth.isLocalOperator(req)` 的普通远程会话：只能做普通绘图（选链/提示词/生成/看结果）。
以下高风险默认 403 `{"ok":false,"code":"LOCAL_ONLY"}`：

- 整条：`/api/scan`、`/api/dedup`
- 写方法（非 GET）：`/api/remove`、`/api/removed`、`/api/presets`（含 open-dir 打开资源管理器）、`/api/cats`、`/api/item-cat`、
  `/api/tags/presets`、`/api/tags/custom`、`/api/prompts/import`、`/api/skill`、`/api/comfy-target`、`/api/auto-zh`、`/api/loras-meta`
- gallery 所有写动作（delete / trash / restore / purge / trash-empty / tag / nsfw config/scan / clip / open / saveas / obf 等）
- **所有已知接口都先过 `API_METHOD_RULES` 方法白名单**，错方法返回 `405 method not allowed`；写接口的 `requestObject` 和 `childPath` 边界校验照旧。
- `/api/out` 的 `Cache-Control: private, no-store`；`gallery.mjs` 的 `serveFile`/`serveThumb` 也从 `public, max-age=...` 改为 `private, no-store`；
  `sw.js` 只缓存白名单 `['/', '/manifest.json', '/icons/icon-192.png', '/icons/icon-512.png', '/favicon.ico']`，不拦非白名单、不碰 `/api`。
- 退出登录：`localStorage.clear(); sessionStorage.clear(); caches.keys()→delete`，成功才 reload；失败提示不假装。

## 五、`8188`（ComfyUI）没有暴露

- 只监听 `LORA_MENU_PORT`（5179），不监听 8188；不要把 8188 防火墙/端口转发。
- server.mjs 没有通配反代；ComfyUI 调用全为写死上游（`/system_stats`、`/prompt`、`/queue`、`/history`、`/view`、`/userdata`），
  都要过登录门槛（`/api/gen`、`/api/out`、`/api/gen/ping`、`/api/studio`、`/api/workflows`）；猜 `/api/comfy/*` 路径 → 404。
- `/api/comfy-target` 仍只允许原固定 localhost 地址名单。

## 六、白垩光 K2EditorialBuilder 连线修复（P0-5）

实际工作流 `<你的 ComfyUI 目录>\user\default\workflows\02_Krea2_白垩光_GGUF_Q4_8G.json`：
`#22 KSampler.positive ← #21 easy cleanGpuUsed(anything) ← #12 CLIPTextEncode.text ← #30 K2EditorialBuilder`.

- `findTextNode` 旧实现只认固定 key + `any_*`，漏了 `easy cleanGpuUsed` 的输入键 `anything` → 现改为「固定 key 优先 + 其余 link 输入兜底递归」。
- `injectWorkflow`: 对 positive 与 negative 的统一保护——只要文本节点的 `text` 是数组 link 且上游 class_type 是
  `K2EditorialBuilder`，就只记 notes，**绝不改 `text`**（该保护原先只覆盖正向，负向会覆盖 `#12.inputs.text`）。
- 回归 [k2-editorial.test.mjs](_core/tests/k2-editorial.test.mjs)：正空/正非空 × 负空/负非空 × 无/有 LoRA = **8/8 全保留 `["30",0]`**；
  同时校验 `22.positive=["21",0]`、`21.anything=["12",0]`、node30 本体未动（未改 Comfyui-K2-Editorial 节点）。
- 禁止修改 Comfyui-K2-Editorial 源码/权重/词库——本修复只动 lora_menu 插件自己的 `server.mjs`。

## 七、数据目录 / 单实例锁（P1-6）

- `DATA` 默认改为 **AstrBot 正式数据目录**：`...\core\data\plugin_data\astrbot_plugin_lora_menu`
  （用 `path.resolve(HERE,'..','..','..','plugin_data','astrbot_plugin_lora_menu')`，存在 items.json 就用；否则回落 `_core\data`）。
  当前桌面端 items 206 / presets 29 就是这里；独立默认启动后同样读到 206 / 29，不再读 `_core\data` 的 0/11。
- 启动时在 `DATA\.server-instance.lock` 建独占文件锁（wx，内容 pid/port）；已有活 pid → `[启动失败] 数据目录已被另一个 server.mjs 进程占用` 并 `exit 1`（禁止双实例并发写）；死锁自动清；`process.exit` 删锁。
- `server.listen` 增加 `error`：`EADDRINUSE` → `[启动失败] 端口 5179 已被占用（EADDRINUSE）...` 并 `exit 1`；不再被 `uncaughtException` 吞掉静默假活。

## 八、独立远程模式的未支持功能（P1-9）

- 独立 `server.mjs` 页面在 `<head>` 注入 `window.__SERAPH_STANDALONE__=true` 与 `__SERAPH_CAPABILITIES__`；
  `lora-menu` 页面检测到后把 `tabManga` / `tabCraft` / `tabRoul` 隐藏+disabled，`showPage()` 也拒绝这些页，提示「独立远程模式暂不支持」。
- 对应 API：`/api/prompt-craft/*` 403 `{disabled:true,code:'FEATURE_DISABLED',error:'独立远程模式暂不支持构图工坊…'}`；
  `/api/roulette/*` 同；`/api/manga/url` 对普通远程 403 `{disabled:true,...}`（不再返回 127.0.0.1 回环地址），本机仍可用。
- AstrBot 面板经 main.py 的正式入口不受此影响。

## 九、文件 & 备份

| 文件 | 变更 |
|---|---|
| `_core/server.mjs` | v2 安全整改（auth/权限/方法/gate/限流/数据目录/锁/静态等） |
| `_core/remote-auth.mjs` | v2：scrypt+盐、可信代理、全局限速、会话上限、本地操作者 |
| `_core/gallery.mjs` | 私有缓存改 private, no-store；gallery 方法校验 + 远程只读 |
| `views/lora-menu/index.html` / `views/prompt-craft/index.html` | 移动/登录/缓存/轮询/goInit/隐藏未支持 |
| `views/lora-menu/sw.js` | 白名单静态缓存 v2 |
| `start_remote_server.ps1` | scrypt 口令、TrustedProxies、统一规则 |
| `_core/tests/remote-auth.test.mjs` | 16 项通过（已更新） |
| `_core/tests/k2-editorial.test.mjs` | 8 组合通过 |

原改前备份仍保留：`server.mjs.bak-before-remote-20261221-230503` 等（见上一版）。

## 十、第三轮审计整改补充（2026-12-22）

- **P0-1 认证路径**：`remote-auth.mjs` 新增 `resolveDataDir(here,env)` / `resolveAuthFile(dataDir,env)`，唯一规则：`LORA_MENU_DATA` → LORA_MENU_AUTH_FILE → plugin_data → `_core\data` fallback。`start_remote_server.ps1` 不再自拼 `_core\data\remote-auth.json`，改为调用 `node remote-auth.mjs print-paths`（`-PrintPaths` 可看），`-SetupPassword` 写同一路径；同时识别 `LORA_MENU_DATA` / `LORA_MENU_AUTH_FILE` / `LORA_MENU_PASSWORD_FILE`。
- **P0-2 口令编码**：`-SetupPassword` 不再把中文口令经管道传给 Node（PS5.1 是 us-ascii 会烂），改临时文件 UTF-8 无 BOM → `remote-auth.mjs hash-password-file`；两个登录页 `doLogin`/login.html 的 `password.value` 不再 `.trim()`（首尾空白是口令一部分）。新增中文/特殊字符/首尾空白一致性测试。
- **P0-3 Android**：主 `network_security_config.xml` `cleartextTrafficPermitted=false`（常规 release 只 HTTPS），独立 build type `lanhttp` 用 `src/lanhttp/.../network_security_config.xml` 才允许 cleartext，且 `BuildConfig.ALLOW_PRIVATE_HTTP` 只在该 build true；`NetPolicy` 用 `InetAddress` 标准字面量解析 + 100.64/10、RFC1918、loopback、link-local、ULA 检查。Native 桥除 `isForMainFrame` 外还校验 per-load nonce + 当前顶层文档同源（+ Referer 同源）; data URL 通过 `onJsPrompt`（同样校验 url 同源+nonce）传。
- **P0-4**：远程写权限改 `REMOTE_WRITE_ALLOW` 允许列表（`/api/gen`、`/api/gen/settings`、`/api/selected`、`/api/prompt-selected`、`/api/forge`、`/api/costumes/prompt`），其余写请求全 403 LOCAL_ONLY（含 preset-thumb、thumb、prompt-import、tags 等全部资源管理）；覆盖 22 denied/6 allowed 的完整矩阵测试（未做任何真的删除）。
- **P0-5**：`genSessionKey` 改随机盐 HMAC → `gs_<24hex>` 独立内部会话编号（不再是 Cookie 片段）；`/api/gen` 返回 `genPublicMeta` 显式白名单 `{started,base,nodes,remote,state}`；`/api/gen?pid` 与 `/api/out` 校验 `job.session` 当前会话（跨会话 403 GEN_FORBIDDEN）。
- **P1-1**：首页注入改用 `<script id="seraph-standalone-flag">window.__SERAPH_STANDALONE__=true`（不再用会自匹配的 includes）；已 HTTP 实测。
- **P1-2**：`noteFailure` 全站窗口跨窗时 `count=0` 重置（虚时钟：20+11min+20 不锁；40 同窗锁）。
- **P1-3**：`gRun` 在第一 await 前 `G_SUBMIT_LOCK=true`；mobile 点击锁；后端 `GEN_INFLIGHT` 同签名并发共享同一个 in-flight promise → 只 1 次上游 `/prompt`。真实 stub Comfy 并发测试过。
- **P1-4**：`job.state` 终态 done/error 固定；只有非终态才看 timeout；5s `genSyncOnce` 服务端后台 /history 同步+释放名额（无客户端轮询）。
- **P1-5**：`clearBusinessCaches` 只删 `loraMenu:* / promptCraft:* / amane.night / moss.theme / seraph*` 键与 `seraph-shell-*` cache；无 broad clear。
- **P1-6**：ImageSaver `MAX_IMAGE_PIXELS=50M` 边界拒、旧 Android sample 解码、扩展名按真实 MIME、MediaStore update!=1 抛错、Data/blob/url 同一 `seraphSaveImage` 策略、touchmove/cancel 清 timer、`__seraphBackGuard` 先关灯箱/弹窗。
- **P1-7**：单实例锁带 token+回读+所有权只在 own 时 unlink + SIGINT/TERM/HUP 释放+3 次 stale 竞争复检；`allowedLoraRealRoots()/authorizedLoraRealPath()` 用 realpath 校验 LoRA 文件移动/删除（允许 LORAS 及合法 Junction 挂载，抛「路径未授权」）；`wfPath`/`readRemoteWorkflow` 用 realpath 确保 WF_D 内且无路径穿越；`childPath` 允许真实目标在根内的 symlink/junction。
- **P2**：`gradle-wrapper.properties` `distributionSha256Sum=544c35d6bd849ae8a5ed0bcea39ba677dc40f49df7d1835561582da2009b961d`；`lint abortOnError true/checkReleaseBuilds true`；README PS 续行改单行（不再 CMD `^`）；`check-and-build.ps1` 清旧产物+`LastWriteTime>=buildStart`+`apksigner verify`+比较 `SERAPH_EXPECTED_CERT_SHA256`/keytool 指纹。
- **测试**：新增 `_core/tests/third-round.test.mjs` **THIRD ROUND PASS: 11**（以上全部真实行为断言）。旧三套仍 pass 16 / 8/8 / 9。

