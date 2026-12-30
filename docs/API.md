# 0.3.2 MCP 与本地 API

默认 10 个 MCP 工具。服务进程通过 stdio 与客户端通信，再使用本机认证连接把工作发给 Blender 主线程。无需自行编写 socket 客户端。详见 [tools.json](tools.json) 和 [批处理动作参数](operations.json)。默认关闭 SDK 自动生成的重复结构化结果。若客户端读取 structuredContent.result，可设置环境变量 BME_STRUCTURED_OUTPUT=1 后重启 MCP 服务。运行时以 tools/list 和 discover 的返回为准。下列 JSON 是 MCP 的工具名和 arguments，普通结果为 JSON 文本，图片以 MCP image 内容块返回。

## 一次建模、检查、回退

在测试工程开启 write、render、save、history。逐个调用，确认每次成功后再继续。

```json
[
  {"name":"inspect","arguments":{"names":["Book","Clasp"]}},
  {"name":"history","arguments":{"action":"checkpoint","label":"initial"}},
  {"name":"execute","arguments":{"guarded":true,"label":"book v1","steps":[
    {"op":"primitive","kind":"cube","name":"Book","scale":[1,0.12,1.55]},
    {"op":"primitive","kind":"cube","name":"Clasp","scale":[0.13,0.07,0.14],"location":[0.91,-0.14,0]},
    {"op":"material","name":"Gold","color":[0.85,0.55,0.14,1],"metallic":0.78},
    {"op":"assign_material","name":"Clasp","material":"Gold"}
  ]}},
  {"name":"diff","arguments":{"names":["Book","Clasp"]}},
  {"name":"review","arguments":{"names":["Book","Clasp"],"detail":["Clasp"],"hd":1280}},
  {"name":"execute","arguments":{"guarded":true,"label":"slimmer clasp","steps":[
    {"op":"transform","name":"Clasp","scale":[0.104,0.056,0.112]}
  ]}},
  {"name":"diff","arguments":{"names":["Book","Clasp"],"since":"替换为上次 diff 返回的 token"}},
  {"name":"history","arguments":{"action":"undo","confirm":true}},
  {"name":"history","arguments":{"action":"redo","confirm":true}}
]
```

若 inspect 已找到同名物体应先选其他名字。diff 只应返回 Clasp 的变化。复原后用 inspect 检查缩放。将结果另存到工作目录，勿直接依赖恢复副本。

## 场景与批次

| 工具 | 参数与行为 |
|---|---|
| inspect | names 可省略，指定后返回旋转、缩放、原始网格计数和材质名等。limit 默认 20，最大 100，offset 从 0 开始。返回 scene、blender、permissions、objects、total 和 next_offset。 |
| diff | names 为 1–100 个物体名。初次获得 token、changed、missing。后续带 since 读取 changed 和 removed。缓存最近 32 个摘要，只存行摘要，限定连接、场景名、名称集合与 geometry 开关。恢复后重新建立基线。默认只比较 inspect 字段。 |
| discover | 省略 operation 列出动作，指定后查询参数。例如 operation=modifier。 |
| execute | steps 为 1–100 个动作，展开后上限 500。dry_run 只验证语法和部分权限，物体引用等在执行时验证。label 最长 128 字符。timeout 默认 180 秒，范围 1–86400。request_id 选填 1–80 字符。 |
| capture | size 最长边 64–1024，默认 512。view 取 camera 或 viewport，后者要求桌面 3D 视窗。相机默认 EEVEE。EEVEE、BLENDER_EEVEE、BLENDER_EEVEE_NEXT 按 Blender 版本适配。SCENE 沿用当前引擎。CYCLES 暂停降噪。预览采样上限 EEVEE 8、Cycles 16，保留更低的正采样数，结束后恢复原设置。视口使用当前着色模式。 |
| pick_camera | x、y 在 0–1 之间，从当前活动相机图像左上角起算。返回最近几何表面名称或 null。适用于完整正交或透视画面，不适用于 review 拼图、视口截图或过期帧。 |

### 比较动作后的网格

inspect 和 diff 均可传 geometry=true，需显式指定 names。只给 MESH 增加 geometry 字段，包括视口求值后的 vertices、polygons，以及覆盖世界矩阵、顶点坐标、边和面连接关系的 digest。默认不开启。摘要用于检测变化，不能单独判断穿模、方向或形变是否合理。材质内部、UV、法线、实例与渲染级细分不在比对范围内。一个网格有任何浮点差异都可能被标记。首次读取高细分网格需要等待 Blender 求值，建议只圈定目标对象。

1. 调用 diff，传入 names 和 geometry=true，保存 token。
2. 改变姿势或帧。使用相同 names 和 geometry=true 再次调用 diff，将上一步的 token 填入 since。
3. 按 changed 选择对象做 review。需要核对色彩时调用 capture 并传 engine="SCENE"。

### 执行和重试

先检查 MCP 的 isError，再检查普通结果中的 ok。普通批次返回 completed、changed、files 和可选 results，失败时检查 failed_index 与 error。Python 的 changed 数量不可靠。普通模式可能部分生效。guarded=true 在修改前后保存完整 .blend，成功返回 session、before、version，运行时失败尝试打开前快照的副本。失败时应核对 rolled_back、working_copy 和 recovery_error。语法或权限预检被拒时不会开始批次。大工程需给快照预留时间和磁盘。

execute、recipe、history、capture 可传 timeout，默认 180 秒。review 默认 300 秒。MCP 参数使用 1–86400 的整数秒。客户端也可能有独立的等待上限。超时不会取消 Blender 工作。渲染期间，桥接在主线程等待的时间不计入已连接同伴的空闲时间。

execute、recipe、history 可传 request_id。相同桥接进程最近 128 个已执行请求内，相同 ID 与相同负载可取回原结果，超时参数不参与匹配。所有工具共享窗口。桥接最多缓存 8 MiB 回包，较早回包提前淘汰时仍保留 ID，在窗口内只提示已淘汰，不再次执行。超过 2 MiB 的回包可能对应已经完成的操作，此时返回明确错误并记住 ID。重启或超过窗口后不再去重。先用 inspect、history.log 核实状态，避免重放写操作。导出失败只移除本次创建且仍为空的任务目录，保留已输出的文件。

## 函数库 recipe

需要 python 权限，call 另需 write。Python 是完全信任的本机代码，可读写任意文件。只运行已审阅的源码。入口为同步 def build(params)，环境提供 bpy、output_dir、__name__。返回 JSON 可序列化值。每次调用重建模块环境，顶层语句会重新执行。不要在函数中自行加载工程、退出进程、切换桥接或注册长期回调。

```json
[
  {"name":"recipe","arguments":{"action":"put","name":"resize","source":"def build(params):\n    obj = bpy.data.objects[params['name']]\n    obj.scale = [params['size']] * 3\n    return list(obj.scale)"}},
  {"name":"recipe","arguments":{"action":"call","name":"resize","params":{"name":"Clasp","size":0.12},"guarded":true}},
  {"name":"recipe","arguments":{"action":"patch","name":"resize","expected":"替换为当前 revision","old":"[params['size']] * 3","new":"[params['size'], 0.06, params['size']]"}},
  {"name":"execute","arguments":{"guarded":true,"steps":[{"op":"recipe","name":"resize","params":{"name":"Clasp","size":0.13}}]}}
]
```

| action | 作用 |
|---|---|
| list | 返回函数名和 folder。以字母开头，限 ASCII 字母数字和下划线，最长 64。 |
| put / patch | source 为 UTF-8，可带 BOM，最多 128 KiB。替换现有脚本必须带 expected 哈希。patch 仅替换唯一一次匹配的 old，new 可为空。编译通过才替换活动文件。 |
| get / check | get 读 source 和活动版 current。check 只编译并归档，返回 revision、cache_hit，不执行。两者可指定 revision。 |
| versions / activate | 列出本地已归档哈希，或以 revision 恢复旧版，覆盖活动版时也要带 expected。 |
| call | 可传 params、revision、expected、guarded。指定 revision 时直接执行历史版本，不更改活动文件。返回 revision、cache_hit、value 及 stdout 等，stdout_truncated 表示日志超过 2000 字符，truncated 表示返回值超过 4000 字符。作为 execute 的 recipe 步骤时由外层控制回滚。 |

热重载按调用触发。编辑 folder 内对应 .py 并保存，下次调用读取新内容。缓存按内容保留最近 64 个编译结果，源文件和已检查的版本跨会话保留。外部编辑若引入语法错误会明确报错，可指定旧 revision 调用。依赖模块不自动重载。不同 Blender 实例共用默认函数目录，避免并发写同一个文件。

## 工程历史 history

要求 write、save、history。使用物体模式，等待渲染结束。历史独立于 Ctrl+Z。所有打开工作副本的操作需 confirm=true。自动回滚的授权由 guarded=true 表示。恢复前会另存现场，恢复后当前文件名会改变，原生撤销栈被重置。

| action | 参数和结果 |
|---|---|
| status | 当前 session、head、branch、branches、undo/redo 深度、storage、file 和最近的 cleanup 结果。清理失败保留已完成的编辑，检查 cleanup.error。 |
| usage | 当前或指定 session 的逻辑快照大小 logical_bytes、实际快照载荷 snapshots_bytes、节省 saved_bytes、工作副本 working_bytes、合计 total_bytes、所在磁盘 free_bytes、可用版本数 versions、已回收数 pruned 和当前 policy。不计文件系统分配开销、元数据、外部资源和 Blender 备份。 |
| checkpoint | 可带 label。记录当前工程，返回新版 head。手动检查点默认固定。 |
| log / sessions | 分页读取版本记录或会话，offset 默认 0，limit 默认 20，最大 100。log 可选 session。记录含 id、parent、branch、时间、标签、逻辑字节数 size、写入时新增载荷 added_bytes、校验值、pinned 和 pruned。旧记录可能没有 added_bytes。按创建时间排序，内部块列表不传到 MCP。 |
| branch / switch | branch 用 label 建立并立即进入新分支。使用 1–48 个 ASCII 字母数字、点、下划线或短横线。switch 带 label 和 confirm，切换前保存当前分支。分支分别保留撤销栈。 |
| undo / redo | 带 confirm，每次移动一个历史步骤。新提交清空当前重做栈。普通未受保护修改不会自动单独记一步。 |
| restore | version 指向 log 里的 id，另带 confirm。可以用 session 从另一会话导入单个版本。 |
| resume | session 和 confirm 必填。复制上次会话的快照、分支与栈到独立会话，恢复最后记录的 head。返回 previous_session 和 recovery。需要足够磁盘空间。 |
| pin / unpin | 用 version 固定或解除固定当前会话的版本。解除固定需要 confirm=true，后续维护可回收该版本。 |
| prune | 只处理当前会话。默认预览，confirm=true 按执行时的状态重新计算并应用。budget_mib 可临时覆盖本次快照预算，0 关闭字节限制，数量限制独立有效。 |

### 预算和恢复

在启动 **Blender 进程** 前配置环境变量。默认每个会话 `BME_HISTORY_MIB=2048`、`BME_HISTORY_MAX=96`，分别按存储载荷和可恢复节点数限制。设为 0 关闭相应限制。两者都为 0 可关闭自动版本淘汰。`BME_HISTORY_KEEP=8` 最小为 1，保护全局最近这么多个节点和每一分支最近这么多次撤销。其他保护项包括所有重做、分支头、手动检查点、分支起点、恢复旧会话前的备份和显式固定版本。旧格式默认固定。预算不包含工作副本和其他会话。

提交历史状态后自动维护当前会话。先淘汰较早的普通版本，保护共享数据块。在数量上限允许时保留不额外占载荷的版本。撤销栈只保留连续后缀，更早的固定版本仍可通过 restore 恢复。log 中 pruned=true 的版本保留时间、标签、父版本和校验值，仅供追溯。维护失败可重试，进程异常终止可能留下未引用块。默认不会删除其他会话或手工归档。

清理前可调用 `history(action="prune", budget_mib=1024)`。检查 count、versions（最多 100 个候选 ID）、reclaim_bytes、remaining_bytes，确认后使用相同参数加 confirm=true。protected、protected_bytes 表示必须保留的数量和去重载荷。over_budget、excess_versions、excess_bytes 表示执行计划后仍将超限的部分。applied 表示是否确认执行。使用新的 request_id 检查最新状态。

1 MiB 以下的快照直接保留 .blend，较大的按内容分块。每次仍需写出临时完整文件，恢复还需要一个独立工作副本。只有成功切换到新副本后，才尝试删除当前桥接创建且仍与原快照校验一致的上一个本会话工作副本。已被另存修改的文件、当前副本和其他会话文件保留。resume 会复制去重后的存储，旧目录仍保留。归档务必包含完整会话目录，旧版插件无法直接读取新块索引。

版本不包含未打包外部贴图、模拟缓存、任意外部写入、内存状态或函数库。崩溃不会触发自动回滚，重启后从 sessions 和 log 找到 before 记录并 restore。一个 guarded 批次对应一次历史撤销，操作较多时应合并为一批。

## 视觉反馈

- review(names, views, detail, size, hd, padding) 接收 1–100 个可见网格、曲线、曲面、文字或 Meta 对象。默认从正、右、顶选投影面积较大的两个方向，再加斜视。可指定 1–6 个 front、back、right、left、top、bottom、iso。重复视角只渲染一次，按首次出现顺序排列。单格 128–1024，默认 448，留边比例 0–0.5，默认 0.08。
- detail 省略时只有总览。指定名称子集会隔离并重新渲染斜视细节。["@smallest"] 选包围盒对角线最短的对象。["@auto"] 仅在部件与整体对角线之比小于 min(0.3, 96/size) 时追加最小有效部件。hd 默认 1280，允许 256–3072。单网格上的局部纹样需要单独拆成对象。返回帧元数据、拼图和可选独立 PNG。span 表示正交覆盖宽度。Workbench 用于造型检查，实际着色请用 capture。
- viewport(names, view, yaw, pitch, zoom, shading, preview) 控制首个解锁的 3D 区域。names 重新居中，view 取上述一个方向，旋转单位为度，单次 ±360，zoom 0.05–20，大于 1 表示拉近。调整会切到正交模式。shading 可选 SOLID、MATERIAL、WIREFRAME。preview=0 只返回状态，64–1024 在下一请求取回图片。后台若有屏幕数据也可调整视角，interactive=false 时不截图。多次调用可交互调整，不能连续推流。
- 可选 get_python_api_docs(identifier) 通过 Blender Lab 查询文档，见 README。

MCP 读取成功的预览图后移除本次临时 PNG。若客户端异常退出或超时，仍可能遗留文件。正式 render、save 输出和下方直接 Client.call 的 capture 文件由调用方管理。MCP 的预览设置不改变正式 render 的采样数。

## 本地 Python

在已经安装服务端依赖的 Python 中，同机调用 Client。它不经过模型，适合本地批量校验。

```python
from bme_mcp.client import Client
from bme_mcp.images import sheet
c = Client()
print(c.call("inspect", {"names": ["Book"]}))
print(c.call("history", {"action": "status"}))
frames = c.call("review", {"names": ["Book", "Clasp"], "detail": ["@auto"]})
blocks = sheet(c, frames["frames"])  # 消费并删除临时 PNG
```

Client.call(method, params=None, request_id=None, timeout=180) 支持 inspect、discover、execute、capture、recipe、history、review、viewport、pick_camera。diff 在 MCP 服务端维护。直接 capture 需传唯一的 filename，例如 review01.png，返回文件信息，用 c.image_path(result["file"]) 获取路径。直接 capture 的返回值包含 engine 和 samples，无法获取采样数时 samples 为空。消息采用 UTF-8，协议封装后每请求最大 256 KiB，JSON 回包最大 2 MiB，图像走本机文件通道。连接令牌不得写入项目或日志。
