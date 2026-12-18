# astrbot_plugin_lora_menu（绘图终端 · 一体整合版）

AstrBot 一体化 ComfyUI 绘图与 LoRA/构图工作台插件，内置 Node.js 后端、`prompt_craft_skill` 以及离线 Danbooru 角色/画师库（`danbooru.db`），装这 **1 个插件** 即可开箱使用全部核心功能：

- **LoRA 管理与画风预设**：扫描本地 LoRA 目录、分组与权重拖拽、保存多图预览画风预设
- **资料库 & 离线随机抽卡**：内含 6.6w+ 角色 / 2.1w+ 画师离线数据库（`danbooru.db`），开箱支持中/日/英角色检索与随机抽卡
- **构图工坊（Prompt-Craft）**：封面分镜与几何布局（L1–L8）、多层次文字贴纸、9 段式英文 Prompt 编译、一键 AI/本地抽卡与 bbox 构图分析
- **漫画工作台 & 图库**：多格漫画工程编辑、ComfyUI 出图队列管理与本地出图浏览
- **聊天指令 & LLM 工具**：支持 `/lora`、`/y` 切换工作流与 `lora_draw` / `lora_presets` / `lora_search` 等工具调用

## 环境要求

1. **AstrBot**：`>= 4.16`
2. **Node.js**（必需，建议 **22+ LTS** 以支持内置 `node:sqlite` 词库查询）：需在系统 `PATH` 中，或在插件配置填 `node_path`
3. **ComfyUI**（必需）：本机（默认 `http://127.0.0.1:8188`）或远端服务地址
4. **Python 依赖**：`Pillow>=10.0.0`、`numpy>=1.24.0`（通过 `requirements.txt` 自动安装）
5. **可选**：`ffmpeg`（用于图库视频/大图快速生成缩略图）

## 安装与首次配置

1. 在 AstrBot 后台 **插件管理 → 上传插件压缩包**（或输入 GitHub 仓库 URL）安装本插件。
2. 打开本插件的 **配置** 页：
   - **comfy_root**：填入你的 ComfyUI 根目录（例如 `D:\ComfyUI\ComfyUI`），会自动读取工作流、`models/loras` 和 `output`
   - **comfy_url**：本机默认 `http://127.0.0.1:8188`，如使用远端 ComfyUI 请修改为实际地址
   - **loras_dir** / **gallery_dir** / **node_path**：若目录不在默认结构下或找不到 `node.exe`，可手动填写绝对路径
   - **owner_qq**：可选，留空则默认由 AstrBot 管理员拥有全部指令权限
3. 保存配置并重载插件，点击菜单 **绘图终端** 即可使用。

## 常用聊天指令

- `/lora 画风`：列出已保存的画风预设
- `/lora 现在`：查看当前启用的 LoRA 与权重
- `/lora 用 <画风> <提示词>`：按指定画风出图
- `/lora 勾 <名字> [权重]` / `/lora 取消 <名字>`：快捷微调 LoRA
- `/lora 重起`：重启内置面板后端服务
- `/y` / `/y <序号或关键词>`：查看或切换当前出图工作流
