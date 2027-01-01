# astrbot_plugin_lora_menu（绘图终端 · 一体整合版）

在 AstrBot 后台打开 **插件管理 → 绘图终端** 使用完整面板。直接访问 `http://127.0.0.1:5179` 进入独立模式，默认会隐藏依赖 AstrBot 桥接的构图、角色库、法典、轮盘、漫画等入口。手机远程模式也有限制，详见 [远程接入说明](REMOTE_ACCESS.md)。

插件包含 Node.js 后端源码、构图工坊脚本、公共素材和离线数据库。Node.js 运行时、ComfyUI、模型权重和个人存档需另行准备。

- **LoRA 管理与画风预设**：扫描本地 LoRA 目录、分组与权重拖拽、保存多图预览画风预设
- **资料库 & 离线随机抽卡**：内含 6.6w+ 角色 / 2.1w+ 画师离线数据库（`danbooru.db`），开箱支持中/日/英角色检索与随机抽卡
- **构图工坊（Prompt-Craft）**：封面分镜与几何布局（L1–L8）、多层次文字贴纸、9 段式英文 Prompt 编译、一键 AI/本地抽卡与 bbox 构图分析
- **漫画工作台 & 图库**：多格漫画工程编辑、ComfyUI 出图队列管理与本地出图浏览
- **聊天指令 & LLM 工具**：支持 `/lora`、`/y` 切换工作流与 `lora_draw` / `lora_presets` / `lora_search` 等工具调用

## v1.2.10 桌面功能

- 在 AstrBot 桌面面板中使用「工作区记忆」保存上次页面、筛选、滚动位置和部分草稿。漫画工作台需要在运行服务的电脑上打开。
- 生图台的后台队列由插件服务处理。切换页面后可继续投递，重启会尝试恢复。看到「未确认」时，先核对 ComfyUI 队列和图库，避免重复出图。升级前建议等待在途任务结束，更新后重载插件并刷新面板。
- 法典增加「稳态词条」和「法典混血」两种来源，均需要本机 ComfyUI 安装 `Comfyui-Anima-Wardrobe-V6` 及其依赖，并设置 `comfy_root`。混血模式结合本地法典素材。未安装节点时可使用「智能混合」等原有来源。

## 环境要求

1. **AstrBot**：`>= 4.16`
2. **Node.js**（必需，推荐 **24 LTS** 以支持内置 `node:sqlite` 词库查询）：需在系统 `PATH` 中，或在插件配置填 `node_path`
3. **ComfyUI**（实际出图时需要）：本机（默认 `http://127.0.0.1:8188`）或远端服务地址
4. **Python 依赖**由 AstrBot 按 `requirements.txt` 安装，包括 Pillow、NumPy、requests 和 imageio-ffmpeg。
5. Windows 版本随包提供 FFmpeg，其他平台优先使用 imageio-ffmpeg 或系统命令，也可填写 `ffmpeg_path`。

## 安装与首次配置

1. 在 AstrBot 后台 **插件管理 → 上传插件压缩包**（或输入 GitHub 仓库 URL）安装本插件。
2. 打开本插件的 **配置** 页：
   - **comfy_root**：填入你的 ComfyUI 根目录（例如 `D:\ComfyUI\ComfyUI`），会自动读取工作流、`models/loras` 和 `output`
   - **comfy_url**：本机默认 `http://127.0.0.1:8188`，如使用远端 ComfyUI 请修改为实际地址
   - **loras_dir** / **gallery_dir** / **node_path**：若目录不在默认结构下或找不到 `node.exe`，可手动填写绝对路径
   - **owner_qq**：可选，留空则默认由 AstrBot 管理员拥有全部指令权限
3. 保存配置、重载插件并重新打开 **绘图终端**。在模型管理中扫描模型，再到生图台选择工作流。本地工作流默认从 `comfy_root/user/default/workflows` 读取，也可设置环境变量 `LORA_MENU_WORKFLOW_DIR`。支持 UI 和 API 格式 JSON。
4. 更新前请备份自己的数据。AstrBot 的持久化目录为 `data/plugin_data/astrbot_plugin_lora_menu/`。旧版若在插件目录内保存了自定义文件，请先另存，避免覆盖安装时丢失。

## 首次使用排查

| 现象 | 检查方法 |
| --- | --- |
| 构图工坊没有版式 | 在 AstrBot 内打开。新装会从 `prompt_craft_skill` 初始化 13 份版式和 5 个风格，已安装的独立技能目录优先。自建角色卡需要自行添加。 |
| 模型列表为空 | 填写服务器可读的 `comfy_root` 或 `loras_dir` 并扫描。只填写远端地址无法访问远端硬盘。 |
| 轮盘找不到模型 | 先扫描主面板，再点轮盘的「同步 LoRA」。默认筛选 `moss`，可在「抽卡设置 → 同步筛选」修改或清空，保存后重新同步。只启用和当前底模兼容的 LoRA。旧版用户也请检查「实例」里已保存的地址。 |
| 法典或组合词条为空 | 打开法典更新面板，点「检查更新」→「下载并校验词条」→「确认安装词条」。首次同步需联网，默认仅安装词条，配图在线加载。需要离线配图时再点「扫描缺图」→「补齐图片」。升级后若看不到旧配图，可在安装目录中重新选定原配图文件夹。 |
| 漫画工作台 | 首次打开空白工作台时载入普通生图、SnapRef 和修图三份示例。请按本机模型调整，已配置的工作台保持原样。 |
| 衣橱、悄悄话或图库分类不可用 | 衣橱需要 ComfyUI 的 `custom_nodes/Comfyui-Anima-Wardrobe-V6`。悄悄话需要另装 Secret Chat WebUI，可用 `SECRET_CHAT_SCRIPT` 指向其 server.js。图库自动分类另需在 Python 环境安装 onnxruntime，并在插件数据目录放置 `models/nsfw/nsfwjs.onnx`。 |
| 云端控制、AI 分析不可用 | 云端启停依赖用户自己的实例配置及代理，普通出图可直接配置 `comfy_url`。AI 分析需要在 AstrBot 配置支持图像的模型。 |

维护者可在可导入 AstrBot 的 Python 环境运行 `python _core/tests/clean_install.py`，验证空数据目录下的组件加载和接口。测试只在临时目录创建样本，不提交 GPU 任务。

## 常用聊天指令

- `/lora 画风`：列出已保存的画风预设
- `/lora 现在`：查看当前启用的 LoRA 与权重
- `/lora 用 <画风> <提示词>`：按指定画风出图
- `/lora 勾 <名字> [权重]` / `/lora 取消 <名字>`：快捷微调 LoRA
- `/lora 重起`：重启内置面板后端服务
- `/y` / `/y <序号或关键词>`：查看或切换当前出图工作流
