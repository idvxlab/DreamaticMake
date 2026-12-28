# 阶段 05、06 的本机环境与检查入口

核对日期为 2026-12-26。范围是当前 Windows 工作台、已安装的工程工具和离线小样。未重新生成用户项目，未访问商城、烧录、打印或试装，也未做压力测试、动力学求解或新增仿真开发。

**本机足以运行现有的外形核对、刚体运动采样、装配回放、低压电路检查、MicroPython 编译和打印预检。** 当前最容易影响复现的是浏览器测试依赖临时缓存。复杂曲面重建、联动机构求解和实机判定仍有能力或证据缺口，安装更多软件本身无法补齐。

## 软件和运行条件

下列版本是本机实查值。除代码明确校验的版本或摘要外，未测最低版本和最低硬件配置。测试系统为 Windows 11 x64。现有离线小样无需单独配置 CUDA。

| 用途 | 本机已有 | 需要注意 |
|---|---|---|
| 工作台和 AI 任务 | Node.js 24.22.3、DeepSeek Harness 桌面运行时 0.2.2.0 及其 `app.asar`、Codex CLI 0.171.0-alpha.13.2 | [当前启动器](../../tools/dsh-run.cjs) 依赖 Windows 本地运行时。可用 `ZHIZAO_DSH_DESKTOP` 和 `ZHIZAO_PYTHON` 指向实际安装处。AI 自主生成仍要有可用的模型后端和额度。这次只核对安装，没有验证在线推理 |
| CAD 和外观 | 工程虚拟环境 Python 3.12.14、CadQuery 2.8.0、cadquery-ocp 7.9.3.1.1、NumPy 2.5.5、Pillow 13.0.0、SciPy 1.18.1、VTK 9.6.2 | 使用工程解释器，避免系统 Python 缺少 OCP 原生库。图像分割、轮廓检查和网格距离还用到图像与数值库 |
| 机械运动和装配 | 同一套 CadQuery 和 OCP，加上浏览器中的 JavaScript 预览。本机 Chrome 159.0.8154.113 | WebGL 可用时支持三维交互与显示剖切，另有 Canvas 降级显示。打开已解压的离线预览无需模型、DSH 或 Playwright |
| 有程序的控制方案 | 本机缓存的 mpy-cross 1.26.1，输出 mpy v6.3 | [编译器入口](../../zhizao/m6_control.py) 核验本机指定二进制的摘要。缺少可信工具时保留源码并标待核，实际编译报错会失败。目标板、固件兼容性和引脚功能还需另核 |
| 有打印件的方案 | 本机缓存的 PrusaSlicer 2.9.7 命令行版 | [切片入口](../../zhizao/printability.py) 会检查版本。按导出方向检查单件 200 × 200 × 200 mm 范围，支持 PETG、PLA、ABS 预设。默认 0.4 mm 喷嘴、0.2 mm 层高、15% 填充。保留报告，不交付可直接驱动打印机的 G-code |
| 浏览器自动回归 | Node 可加载 Playwright 1.62.1，系统 Chrome 和已有的 Chromium 1234 缓存均可启动 | 两组测试分别指定系统 Chrome 和 Playwright 对应的 Chromium。默认 Chromium 缓存路径缺失，本次显式指向已有目录。清理 `.runs` 后应在稳定目录恢复匹配的浏览器，并设置 `PLAYWRIGHT_BROWSERS_PATH` |

工程解释器、编译器和切片器分别位于下列位置。后两项不在本机 PATH，工程代码可直接定位它们。普通机械件可以省略未涉及的机电子系统。

```text
%LOCALAPPDATA%\ZhizaoHarness\preflight\cad-env\Scripts\python.exe
%LOCALAPPDATA%\ZhizaoHarness\firmware\mpy-1.26.1\mpy_cross\mpy-cross.exe
%LOCALAPPDATA%\ZhizaoHarness\slicer\2.9.7\PrusaSlicer-2.9.7\prusa-slicer-console.exe
```

## 05　外观和内部布局需要哪些输入

- **外观意图。** 一句话或风格图可先做草案。精确轮廓需标明视角、尺度和允许误差。工作台接受正、侧、顶、背面的 PNG/JPEG，最多 8 张，每张最多 6 MiB。参考缩略图会交给模型服务。改版锁定应引用已确认的基线版和具体区域。
- **真实几何。** [自由截面](../../zhizao/m5_form.py) 可用闭合样条放样生成实体。[网格检查](../../zhizao/m5_mesh.py) 以总装 STEP 为几何依据，将制造 STL 放到同一坐标系并输出派生 OBJ，偏差是采样结果。预览剖切不能代替[截面](../../zhizao/m5_sections.py)和[开口](../../zhizao/m5_apertures.py)检查。任意风格图到可编辑曲面、外来网格到 SubD 的通用重建尚未验证。
- **内部结构。** 预留尺寸、采购件实际款式、安装基准、孔轴、接头方向和装入方向应按零件 ID 记录。预留值标成设计假设，明确的整块空间要求可用 `layout.slots[].require_box`。换件或改外形后要用本版 STEP 重新查容纳、定位、支承、装入顺序和工具空间。
- **证据边界。** [历史单图留出试验](../v9-acceptance.md)的一例中，正面重合率 99.74%，未提供的右侧和顶部只有 67.88% 和 32.07%。这是历史个例。若侧面厚度或背面接口决定成败，优先补该方向的视图、尺寸或实物基准。

更多输入约定见[工业设计和机电验证试用指南](../../M5-M6.md)。

## 06　运动、装配和机电检查入口

| 问题 | 输入和现有入口 | 现有证据能说明什么 |
|---|---|---|
| 运动过程中会不会撞 | [kinematics.normalize 和 review](../../zhizao/kinematics.py) 读取本版零件、总装、轴向、旋转轴心、行程、周期、相位和次数 | 每个刚体只属一个关节，可按世界坐标平移或绕固定轴旋转。基础时刻 5–49 个，默认 13，往复补极值。只证明所查姿态，未证明连续无碰撞、连杆闭合或限位可靠 |
| 零件和工具能否进入 | 同一模块的 `insertions` 和 `tools`，填写已装障碍、位移、工具位置、轴向、长度和内外半径。关节、装入和工具三类各最多 16 条 | 复核从外部进入、已装件遮挡、组合预装、先后关系与声明工具的轴向插拔。路径采样、工具包络有明确范围，线束、手柄、手部空间和真实紧固效果仍需另核 |
| 动画是否对应本版 | [装配步骤生成](../../zhizao/m6_assembly.py)、[装配显示](../../zhizao/cad-assembly.js)、[运动显示](../../zhizao/cad-viewer.html)、[试制包核验](../../zhizao/m6_trial.py) | 对照版号、总装摘要、零件 ID、步骤、暂停点与触发时序。解压 `trial.zip`，按 `workshop.md` 打开 `preview.html`。先逐步查看装入和工具撤出，再单独播放工作动作。运动项目可对照 `motion.json`。手动跳过暂停点不会产生实物验收记录 |
| 供电和控制是否匹配 | [m6_systems.apply](../../zhizao/m6_systems.py) 使用同版接口和 `systems`，检查单路固定直流供电、回路、信号、GPIO 和线长下限。支持上限 24 V。控制输出含舵机、数字开关和固定占空比 PWM | 根据声明和可追溯规格检查。峰值未知时只给已知下限。部分单次触发方案有[虚拟输入输出检查](../../zhizao/m6_virtual_io.py)。核对 `systems.json`、`wiring.json`、`main.py` 和编译结果，实际带载、复位和停机行为需另测 |
| 负载和打印能否初筛 | [直驱估算](../../zhizao/m6_drive_load.py) 读取同版 STEP、运动参数和质量依据。[打印预检](../../zhizao/m6_print.py) 对照材料、方向、STL 摘要及 `print/<零件ID>/print-preflight.json` | 可在固定单轴、1∶1 直驱、正弦往返等假设下估算。未覆盖传动损耗、摩擦、冲击和未声明外载。实际尺寸、重心、层间强度和支撑能否拆除仍待验证 |

[阶段 06 说明](../../M6_SYSTEMS.md)区分检查通过、证据待核与明确冲突。项目中应分开保存设计假设、对应款式的资料、计算结果、实测值和实物验证，标明版本与零件 ID。单项通过不能扩展为整机通过。

## 本次轻量自检

| 实际运行 | 结果 |
|---|---|
| 临时创建 12 × 9 × 3 mm 实体，导出 STEP 后重新读入，再导出 STL | 读回有效实体，体积 324 mm³。Pillow、NumPy、SciPy 完成小图连通域操作，VTK 可加载 |
| 用工程的切片入口试切上述 STL，材料假设为 PETG | PrusaSlicer 2.9.7 返回尺寸 12 × 9 × 3 mm，1 个闭合部件 |
| 用工程编译入口处理一行临时 MicroPython 代码 | 编译器摘要核对通过，生成 28 字节模块，模块头有效 |
| Python 运动和装入专项回归 | 7 + 9 项通过，覆盖运动极值、时序、装入遮挡和步骤关联 |
| 离线浏览器专项回归 | 6 项通过，覆盖装配显隐与组合件、空心工具、单次动作、回中停止、平滑起停和降级显示 |

小样使用自动清理的临时目录。回归使用受控输入，不计为陌生项目自主完成率。以下命令从仓库根目录运行，可复现后两行。浏览器缓存位置仅适用于本机当前状态。

```powershell
$py = "$env:LOCALAPPDATA\ZhizaoHarness\preflight\cad-env\Scripts\python.exe"
& $py -B -X utf8 -m unittest discover -s tests -p test_kinematics_rest_ends.py -q
& $py -B -X utf8 -m unittest discover -s tests -p test_assembly_entry.py -q
$env:PLAYWRIGHT_BROWSERS_PATH = (Resolve-Path '.runs/coordination-1222/extension-binaries').Path
node --test --test-concurrency=1 tests/assembly-viewer.test.cjs tests/cad-viewer-rest-ends.test.cjs
```

## 后续按项目决定的依赖

1. **先保证可复现。** 将测试浏览器移出可清理的运行目录，保留版本、解析路径和工具缺失时的明确提示。现有预览和试切无需用户另装完整 CAD 软件或视频编辑器。
2. **优先核对动作与装配的一致性。** 用同一个版本检查关节轴心与安装孔、行程与硬限位、入口和工具撤出、固件触发与回中时刻。出现换件或改尺寸时重新核对受影响的路径、程序和动画。需要多关节联动时再定义父子坐标系、闭环约束、求解容差和独立基准姿态，再选择求解器。
3. **保留专项工具的选择空间。** 本机工程 Python 有 CasADi 3.8.2，未发现 PyBullet、MuJoCo、Pinocchio 的 `pin` 分发包或 mpremote。当前 PATH 未找到 Blender、FreeCAD、FFmpeg 或 ngspice。这些观察仅限已查路径，不代表整机从未安装。是否引入曲面编辑、动力学、电路仿真或视频导出工具，应由具体任务和验收标准决定。
4. **实物验证单独安排。** 需要目标板及其固件版本、对应接口资料、实物尺寸、负载与供电条件、打印机和材料配置。取得实测后按原交付版记录。此次未进行实物操作。
