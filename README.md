# Blender_MCP_Enhanced 0.3.2

一个 Blender 插件加一个本地 stdio MCP 服务。适合在同一场景中分批搭建、局部调整和检查角色道具。GPL-3.0-or-later，保留上游声明，见 [NOTICE](NOTICE.md)。

[工具和 API](docs/API.md) · [MCP 输入规格](docs/tools.json) · [测试与本地验收](TESTS.md) · [设计和取舍](docs/design.md)

## 0.3.2 历史存储

- 对 1 MiB 及以上快照，按内容复用同一会话里的数据块。每个版本单独索引，恢复时校验完整文件。兼容旧版的独立快照。升级请同时更新服务和插件。
- 每会话默认软预算为 2 GiB、96 个可恢复节点。最近 8 个节点、每个分支最近 8 次撤销、全部重做、分支头和固定版本优先保留。手动检查点和分支起点默认固定。空间不足以容纳这些版本时允许超额。
- 用 `history(action="usage")` 查看占用，用 `history(action="prune")` 预览清理计划。保留关键版本可用 `history(action="pin", version="…")`。清理后的日志仍可追溯，已回收的快照不能再恢复。
- 归档请完整复制会话目录，包含 blocks 和全部元数据。长期成果另存独立 .blend。配置项和限制见 [历史 API](docs/API.md#工程历史-history)。

## 0.3.1 更新

- 角色微调可先用 `diff(names, geometry=True)` 建立基线，再带上 `since` 和相同的选项比较。能识别变形后顶点数未变的网格。普通检查默认跳过这项计算。
- 彩色预览用 `capture(engine="SCENE")` 沿用工程渲染器。快速轮廓检查用 `review`。相机预览与正式渲染的采样预算不同。
- 通过 `history(action="usage")` 查看本地版本和工作副本占用。大工程按阶段启用 guarded，避免为连续小改动反复保存完整场景。
- 默认仅发送一份 JSON 文本。依赖 SDK 的 structuredContent.result 的客户端可设 `BME_STRUCTURED_OUTPUT=1` 后重启 MCP 服务。
- 升级时请同时更新 Python 服务和 Blender 插件，停止旧桥接后再重启。详细参数和限制见 [API](docs/API.md)。

## Windows 快速安装

使用系统 Python 3.11 或更新版本和一个独立的虚拟环境。后台测试覆盖 Blender 4.3.2 和 5.3.1，插件声明最低 4.2，其他版本需在本地验证。先解压下载包，在解压目录打开 PowerShell。若从 GitHub 源码安装，将第二条命令的 whl 路径改成点号。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .\blender_mcp_enhanced-0.3.2-py3-none-any.whl
.\.venv\Scripts\blender-mcp-enhanced.exe --version
```

1. 在 Blender 的偏好设置中选择从磁盘安装，选择 **enhanced_blender.zip**。从源码安装时先运行下方生成命令。升级请停掉旧桥接，备份自定义代码，移除旧插件再安装新版。外层交付压缩包不能直接安装。
2. 启用 Blender MCP Enhanced，在 3D 视图按 N，打开 Enhanced MCP。首次测试用新建的空白工程。默认 write 和 render 已开。要使用场景历史和出错回滚，再开启 **save 和 history**。仅运行自己审查过的函数时才开启 **python**。Start bridge 后权限固定，切换权限需停启桥接。
3. 在本地 Codex 注册下方命令，重启客户端。已有同名配置时更新原配置的程序路径。服务与 Blender 需运行于同一台机器的同一用户环境。

```powershell
# 仅源码安装时需要生成插件
.\.venv\Scripts\blender-mcp-enhanced.exe install-addon --zip enhanced_blender.zip
# 注册服务
codex mcp add blender-enhanced -- (Resolve-Path .\.venv\Scripts\blender-mcp-enhanced.exe).Path
```

## 第一次试用

直接给已配置此 MCP 的 Agent 发送下面的任务。无需开启 Python。

> 在空白测试工程用 inspect 确认 write、render、save、history 已启用。用 history 建立起点。用 guarded=true 的 execute 创建一本薄书和单独的金色书扣，命名为 Book 和 Clasp。用 review 显示三个自动视角，单独给书扣一张 1280 像素的细节图。再用受保护批次将书扣缩小 20%，用 diff 对照，撤销再重做一次，确认只改动了书扣。操作前后分别告诉我版本 ID 和当前工作文件位置。

默认 execute 和 recipe.call 为普通模式。需要失败自动恢复的批次必须传 **guarded=true**。恢复会打开新的工作副本并重置 Blender 原生撤销栈，完成后用「另存为」保存到正式路径。所有版本保存在本地，完整快照可能占用大量空间。场景恢复不会还原脚本、磁盘资产、已导出文件或外部服务。

## 连接与权限

- Windows 在 %LOCALAPPDATA%/blender-enhanced-mcp 下保存连接描述和 exports。Linux 使用 XDG_STATE_HOME 或 ~/.local/state 下同名目录。多个实例可用环境变量 BME_CONNECTION 指向当前 connection-进程号.json。描述文件含凭据，不能上传。
- 手工打开另一个 .blend 会停止桥接，需要再次启动。内置历史恢复保留当前连接。不要并行向同一工程发送编辑任务。启用 history 表示允许替换整个当前场景，包括删除物体。外部依赖请单独备份。
- 可选 Blender Lab 文档模块需在同一虚拟环境安装下列依赖，并给 MCP 进程设置 BME_LAB_DOCS=1 后重启。该模块不需要 Lab 插件。文档与本机 RNA 可能不同，查不到属性时查询父类型并用 rna 验证。

```powershell
.\.venv\Scripts\python.exe -m pip install "git+https://projects.blender.org/lab/blender_mcp.git@dbbf836ad4b1025f14a2b3b504c43903f39e0b04#subdirectory=mcp"
```
