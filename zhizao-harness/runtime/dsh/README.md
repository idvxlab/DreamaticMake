# 智造 DSH Profile

下面的命令在 Windows 项目根目录运行。

```powershell
node tools/dsh-run.cjs -- --project .runs/my-machine run "做一块70×50毫米的四孔安装板，横纵孔距分别为40毫米和30毫米"
node tools/dsh-run.cjs -- --project .runs/my-machine verify
```

运行器使用已安装的 DeepSeek Harness 桌面版。当前验证版本为 `0.2.2-rc.5`。如果安装在其他位置，可用 `ZHIZAO_DSH_DESKTOP` 指向包含 `DeepSeek Harness.exe` 的目录。用 `ZHIZAO_PYTHON` 指定有 CadQuery 的 Python；默认使用前置排查留下的虚拟环境。运行器将仓库中的 Profile 安装到 `%LOCALAPPDATA%\ZhizaoHarness\engine\dsh-home`，用户桌面 DSH 的 Profile 继续单独使用。

DSH 原生工具注册表和执行器调用 `engineering_project`。自然语言规划通过工程 CLI 调用本机登录的 Codex；已给定的工程规格、检查和进度查询可直接执行。stdout 是工程结果。stderr 的 `dsh.tool.started`、`dsh.tool.running`、`dsh.tool.completed` 或 `dsh.tool.failed` 事件共享调用 ID；running 每 30 秒反映工具仍在执行，用户描述和 Cookie 不写入这些事件。

### 独立继续采购

通过 `m1_inspect` 的 `status` 读取 `revision`、`purchase.id` 与 `procurement.pending`。还有未完成的检索时，可用 `m1_control` 的 `purchase_resume` 动作，传入该版本、唯一请求编号和清单 ID（`text`）。不要传入商品地址、检索词或 `max_builds`。以下 PowerShell 示例只在有待查项时发起只读采购。

```powershell
$project = '.runs/m1/trial'
$state = node tools/dsh-run.cjs -- --project $project m1 status | ConvertFrom-Json -Depth 100
if ($state.procurement.pending -gt 0 -and $state.status -ne 'running') {
    $requestId = [guid]::NewGuid().ToString()
    node tools/dsh-run.cjs -- --project $project --revision $state.revision --request-id $requestId m1 purchase_resume -- $state.purchase.id
}
```

运行时可从另一进程读取 `procurement.run_id`，调用 `purchase_pause` 或 `purchase_cancel` 并以 `text` 传回该编号。这两个动作只结束本次检索，已完成的回执仍会保留。指定已结束的任务编号不会中断新任务。查看响应中的 `procurement.status` 和 `pending` 核对检索进度，`work` 与 `completion` 仍对应机械任务。

### 主会话批量调用

长程会话保持一个 `node tools/dsh-run.cjs --serve` 子进程，向 stdin 写一行一个 JSON。请求按到达顺序执行。这个请求会返回当前项目的状态，供主会话决定下一步。

```json
{"id":"inspect","argv":["--project",".runs/my-machine","status"]}
```

stdout 对每个请求返回一条 JSON，使用同一个 `id`。成功调用包含 `exitCode`、工程 CLI 的原始 `stdout`、`callId` 和 `elapsedMs`。先看 `exitCode` 后解析 `stdout`。参数校验失败时响应包含 `error`。控制器应先核对项目版本再重试中断的写入，关闭 stdin 即可结束该批次。常驻 Python 工程进程复用 CAD 库，各项目状态仍由各自项目目录持久化。

### 按官方装配手册的页码续做

在已有的 Voron 工程中说“我刚完成官方手册第72页，明天从哪继续”，下次 `next` 会给出第 73 页的链接。说“我正看到第72页”会停在第 72 页。页码按 PDF 第一页为 1 计数。命令行和自有 UI 可直接传入以下参数。

```json
{"id":"save","argv":["--project",".runs/my-printer","--revision","3","manual","reading","72"]}
{"id":"resume","argv":["--project",".runs/my-printer","next"]}
```

`manual done 72` 保存本页已完成，`manual show` 查看书签。读取响应中的 `manual.resume_page` 和 `manual.chapter`，用 `delivery` 作为目录打开 `manual.link`。书签在库存改版后可继续使用，换手册或更改工程选项后需重新定位。记录到第 253 页末尾时，`next` 返回 `manual_end`。章级完成和实物检查各自单独记录。

### 按需使用工程技能

主会话可以用原生工具 `engineering_project` 查询本仓库的采购、改版、装配检查和上游整机制作流程。首次选择流程时传 `["skills"]`，从返回的名称和简介选取一项，再传 `["skills", "source-components"]` 取得该流程的 Markdown 正文。这两次查询均在 DSH 进程内完成，模型调用数为零。

```powershell
node tools/dsh-run.cjs -- skills
node tools/dsh-run.cjs -- skills source-components
```

自有 UI 使用同一常驻连接。可以缓存目录，在任务需要时读取相应技能。

```json
{"id":"workflows","argv":["skills"]}
{"id":"purchase-guide","argv":["skills","source-components"]}
```

专用 Profile 使用桌面版随附的 `dsh-skill` 与 `dsh-skill-filesystem` 读取仓库 `skills/` 下的四个具名技能。正文在按名调用时读取；更改简介后重启专用运行器即可刷新目录。普通工程调用沿用原上下文。执行 `node tools/dsh-skills-check.cjs` 可核对目录、逐篇正文、越界读取拒绝及同连接后续状态查询。

### 多项目并发

```powershell
node tools/dsh-run.cjs --serve --jobs 2
```

`--jobs` 可设为 1 到 8，默认 1。每个运行器启动一个 DSH 原生工具执行器，按需创建指定上限的 Python 工程进程。不同项目的响应可以按完成顺序返回，UI 应为每条在途请求分配唯一 `id`，按该字段匹配响应。同一运行器中的同一项目按收到的顺序执行；绝对路径、相对路径及本地目录联接会归一到同一项目。多个独立 UI 共用同一项目时，可以使用全局 CLI 参数 `--revision N` 检测陈旧写入。

某个工作进程退出时，该次调用收到失败。运行器会继续服务后续请求。写入中断后，主会话应先读取项目版本和进度再决定是否重试。关闭 stdin 将等候已接收的操作与响应排空，并关闭所有工程进程。跨项目并发可能同时加载多份 CAD 库；普通查询、已拥有物料登记和预先给定的规格继续使用本地执行路径。模型调用数量取决于用户任务。

运行 `node tools/dsh-pool-check.cjs` 会在独立的 `.runs/pool-check-*` 目录生成手持风扇和滑台，登记打印进度，读取下一步及校验文件。程序交错测量两轮串行、两轮双进程，并在专用测试分支中中止一个工作进程验证失败隔离。监控可选择设置 `ZHIZAO_DSH_WORKER_TRACE=1`，额外的开始及结束事件含本地工作进程 PID 和工作调用 ID。

2026-12-03 本机用上述两个项目、八个请求测试。关闭 stdin 前一次发完八个请求，计时包括 DSH 启动、CAD 构建、进度写入、验证及进程退出。

| 工程进程上限 | 两次总耗时 | 平均 | 同时执行的项目峰值 | 模型调用 |
|---|---|---:|---:|---:|
| 1 | 4.536 秒、4.519 秒 | 4.528 秒 | 1 | 0 |
| 2 | 4.347 秒、4.353 秒 | 4.350 秒 | 2 | 0 |

双进程的平均等待缩短约 3.9%，同时多启动一个 Python/CAD 进程。故障注入时，一项在建项目返回失败并保持 r0，另一项正常完成 r1、登记 step-01、报告下一步及通过校验。六个请求均仅执行一次，替补进程仅承接后续请求。测试没有测量常驻内存。

### 掉线后重发写操作

对 `run` 和 `offer`，可让 UI 在提交前生成稳定的 `--request-id`。下面请求假设用户正在查看 r001。

```json
{"id":"transport-1","argv":["--project",".runs/my-machine","--revision","1","--request-id","thickness-edit-27","run","把现有板厚增加 1 毫米。"]}
```

NDJSON 的 `id` 用来匹配当前传输响应。命令的 `--request-id` 在该项目内持久化，重连时可配上新的传输 ID 重发原参数。已提交的同键请求返回首次执行结果，包括原修订和原指标，即使项目后来改过版。需要显示最新状态时另读 `status`。同键换参数、操作类型或预期修订，会收到 `request_conflict`。

回执和工程状态通过项目写锁下的预写日志提交。进程在完整结果落盘后退出时，下一次取得项目写锁的操作会恢复状态和原回执。进程在完整结果形成前退出时，同键重试返回 `request_interrupted`，保留上一次发布的项目状态；已生成但未发布的交付移入项目的 `.zhizao/interrupted`。先核对版本和进度，然后用新 ID 发起明确的新操作。普通 CLI 调用仍可省略幂等键。

`node tools/dsh-receipt-check.cjs` 在专用项目中检查 DSH 重启、相对改厚、离线商品链接、负载冲突及提交中断后的恢复。

### 复查集成开销

主会话可在启动 DSH 前设置 `ZHIZAO_DSH_STAGES=1`，按 stderr 的 `dsh.tool.stage` 和 `callId` 实时跟踪检索、规划、修复、CAD、采购、材料核查及发布。读取结果仍走 stdout。阶段事件只含调用编号、工序和时间，关闭选项后保留原有的启动、心跳和结束事件。`tools/monitor.cjs` 启用此选项，把实测阶段写入独立项目的记录。

`node tools/dsh-check.cjs [项目目录]` 比较四次独立调用与常驻 Profile 下四次相同的 status 请求，同时检查错误请求之后仍能得到正确项目状态。输出包含端到端墙钟、实际 DSH 调用 ID、工具耗时与修订号。几何检查、采购或自然语言推理耗时需分别观察相应项目的事件日志。
