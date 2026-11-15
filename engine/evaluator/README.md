# 方案评估 evaluator/1

评估原生 `DesignPackageV3`，复用 `ToolContext`、`ToolRequest`、`ToolRunResult` 和
`ExecutionResult`。不改写设计、元件、BOM、固件或审批。可选后端继续使用 `engine/tools/`
中的固定版本、准备/执行流程、来源映射和哈希校验，不复制仿真器。

每个指标返回两级结果：

- `details`：对象引用、问题代码、采样时间、距离、限位裕量、几何报告等原始测量。
  `source_map` 将工具对象引用映射到源文件和 JSON pointer；`evidence` 保留快照、工具版本、
  输入摘要和受管理 artifact 引用。
- `scalar`：归一化为 `[0,1]`，越高越好；`value/unit` 保留原始标量及单位。
  `status` 区分通过、违规、未知、缺少输入、不支持、执行错误和取消。

未覆盖、未经证明的几何近似、缺少评分基准、无检查对象或执行失败时，`scalar=null`，
不把没有证据的检查算成通过。已测量到的值和问题仍会保留。
`coverage` 的 `expected/evaluated/omissions` 描述本指标覆盖；预期数量为零不构成完整检查。

## 指标与归一化

`clip(x)` 表示限制在 `[0,1]`。归一化规则和基准写入结果，并随配置一起计算 `policy_hash`。
比较方案时应使用同一配置、检查范围、场景与工具版本，不使用当前候选集合的 min/max。

| 指标 / 文件 | 原始结果与详细诊断 | 归一化 |
| --- | --- | --- |
| `collision` / `collision.py` | 违规对象对数量、引用、每对距离 | 无违规为 1，有任一违规为 0；不因增加无关零件而稀释 |
| `clearance` / `clearance.py` | 最小间隙 m、各对距离、最近点 | `clip(min_distance / minimum_m)`；要求间隙必须 > 0，达到要求即为 1 |
| `trajectory_collision` / `trajectory.py` | 有违规的采样时刻数、首次检出时刻、各时刻对象对 | 所有选定采样满足间隔要求为 1，否则 0；不把采样命中比例冒充连续安全概率 |
| `joint_limits` / `motion.py` | 违规关节数、位置、上下限、最小限位裕量 | 所有选定关节满足限位为 1，否则 0；原生解析器负责初值、项目限位和耦合 |
| `geometry_validity` / `geometry.py` | 无效 STEP occurrence 数、有效性、实体数、体积和边界 | 所有选定 STEP 都是有效正体积实体为 1，否则 0 |
| `material_volume` / `material.py` | 所选 STEP 实体体积之和 m³及逐 occurrence 体积 | `clip((worst-V)/(worst-best))`；`best/worst` 为固定体积基准，单位 m³ |
| `occupied_space` / `space.py` | 指定姿态下世界坐标 AABB 的尺寸、边界和体积 m³ | 同体积公式；基准针对 AABB，不与材料体积共用 |
| `electrical_rules` / `electrical.py` | 既有 v3 电气规则错误及警告 | 无错误且无未覆盖警告为 1；有错误为 0；不以网络通过比例稀释短路等问题 |
| `supply_voltage` / `supply_voltage.py` | 所有电源网的供电范围、接收范围、共同参考地和电压裕量 | 完整范围包含且参考地一致为 1，否则 0；缺少源、范围或参考地则不评分 |
| `gpio_mapping` / `gpio_mapping.py` | 固件配置常量与声明引脚、对端网络、总线预期及外设地址 | 全部选定核对满足为 1，否则 0；缺少证据不评分 |
| `charge_current` / `charge_current.py` | 充电路径、充电电流最坏值、电池充电限流和电流裕量 | 电流不超限为 1，否则 0；unknown/assumed 参数不评分 |
| `logic_scenario` / `logic.py` | 注册 Sismic 场景的断言、失败项、状态轨迹和输出 | `passed_assertions / required_assertions`；零断言不评分 |
| `print_geometry` / `print_geometry.py` | 所选视觉 STL 的闭合性、绕向、正体积、边界边及非流形边数量 | 所有选定网格通过拓扑前检查为 1，否则 0 |
| `print_build_volume` / `print_build_volume.py` | 指定打印方向下，逐件尺寸、剩余空间及最大轴利用率 | 所有单件放入声明的可用空间为 1，否则 0；不奖励占满打印机 |
| `print_overhang` / `print_overhang.py` | 超过工艺角度的向下表面面积、三角面编号与中心坐标 | 固定风险面积基准 `clip((worst-A)/(worst-best))`，单位 m²；属于几何风险代理 |

体积类 `best >= 0` 且 `worst > best`：小于等于 best 得 1，大于等于 worst 得 0，
中间线性变化。worst 及以上标为 fail，其余标为 pass；pass 只表示未到不可接受基准，
不代表达到了理想值。体积越小的偏好应和强度、最小空间等独立约束配合使用。
未提供基准时仍返回测量值，但标记 `needs_input`，不从当前设计自动推断目标。

间隙达到要求后的额外空间不加分，以免与紧凑性目标矛盾。关节限位裕量保留在详细结果中，
不奖励关节远离端点：按钮的合法工作位置本来就可能位于行程端点。

## 组合评分

每项可配置 `id`、`weight > 0` 和 `hard_gate`。同类指标可用不同 id 重复配置，用于不同范围。
体积与占空间默认 `hard_gate=false`，其余默认 true。

所有请求指标都有标量时，总分为加权平均；其中任一硬约束 fail，总分置 0。
任一指标没有标量，总分为 null，绝不重新归一化剩余指标来提高分数。
`scored_weight_fraction` 是已有标量的权重占比，不是仿真准确率。
即使缺少总分，已发现的违规仍使总体 status 为 fail。

单项间隙 0.15 mm、要求 0.30 mm 时，单项 scalar=0.5、status=fail。
默认硬约束会令完整组合总分归零；若用于优化过程而希望保留连续梯度，可在策略中显式设
`hard_gate=false`。结果始终保留 fail 状态。

## 使用

从仓库根执行：

```powershell
.\python.cmd -B -m engine.evaluator examples/project_1 --config engine/evaluator/examples/project_1.json
```

CLI 成功返回 JSON 时退出码为 0，包括评估发现违规的情况；参数/配置加载错误退出码为 2。
程序调用方应读取 JSON 的 status 和 scalar，不能用进程退出码判断方案是否通过。
工具记录写入原有忽略目录 `workspace/tools/`；输出报告可另存到忽略目录 `workspace/evaluator/`。

Python：

```python
from engine.evaluator import evaluate_project

report = evaluate_project("examples/project_1", {
    "metrics": [
        {"metric": "joint_limits"},
        {"metric": "material_volume", "scope": ["case_front", "case_rear"],
         "normalization": {"best": 0.00003, "worst": 0.00015}},
    ]
})
print(report.scalar)
print(report.metrics[1].value, report.metrics[1].details)
```

已有宿主可直接调用 `evaluate(tool_context, policy)`；`EvaluationRequest`、`EvaluationResult`
和 `MetricResult` 都是严格、冻结、版本化契约，可用 `model_json_schema()` 导出 schema。
同次评估内相同工具请求复用同一执行证据，例如同范围的 STEP 有效性与材料体积。
没有跨设计快照缓存完整评估结论。

示例配置中的 **0.30 mm 间隙、30/150 cm³ 壳体材料体积基准、300/800 cm³ 空间基准，
均为演示参数，不是 project_1 已确认的工程验收要求**。
示例对全项目执行碰撞/间隙检查，按钮运动只检查 `button_snooze` 子集内部。
要检查按钮与外壳，需要把外壳也加入 scope；空 scope 表示全项目。
全对象对检查包括预期安装接触，因此报告的干涉需要结合工程意图复核。
可用 options.pairs 明确选择必须保持分离的碰撞几何引用；不自动猜测或豁免安装接触。

## 模型边界

- 碰撞沿用工具的完整性判定：缺失几何、unknown/inner 近似、无已证明外包络误差界的 STEP
  三角化都阻止标量评分。即使发现模型干涉，也不能声称已证实实物干涉。
- 运动仅检查显式轨迹的离散采样。时间细化采用既有工具预算，不提供连续碰撞或动力学保证。
- STEP 每个 link 优先选择碰撞 STEP，否则选视觉 STEP，同 link 的相同几何及位姿去重。
  材料体积是所选表示的体积求和，要求它们代表不重叠材料；不同物理 occurrence 分别计数。
  不计算空腔、布尔并集、打印填充、支撑或切片耗材，也不读取 print.step 来代替装配表示。
- 空间使用碰撞几何及其 margin，在世界姿态下计算保守包围盒；局部包围盒旋转后可能进一步
  高估曲面物体。缺失对象时 value 只代表已观察到的部分，不能称为完整整机占空间。
- 电气仅复用现有规则，不能据其通过宣称电压、电流、总线事务或固件执行正确。
- project_1 尚无注册 Sismic 模型，logic_scenario 会明确返回 unsupported；不会从
  MicroPython 源码自动推断模型或虚构功能正确率。

验证：`python.cmd -B -m unittest engine.tests.test_evaluator -v`，以及仓库要求的
`npm run check`、`npm test`、`npm run build`。可选库缺失时真实后端测试会 skip；skip 不是成功证据。

## FDM 可制造性前检查

```powershell
.\python.cmd -B -m engine.evaluator examples/project_1 --config engine/evaluator/examples/project_1_printing.json
```

打印指标必须显式填写 scope，选择需要制造的实体；不会把所有电子件和装配体都当成打印件。
每个 link 选择一份声明且固定 hash 的视觉 STL。同 link 的相同几何别名去重；有多个不同视觉
STL 时，需要 scope 进一步选择具体视觉引用，不能猜测它们应该合并还是分开制造。
缺少视觉 STL 时不自动改用碰撞包络，也不读取未声明的 assets/print.step。
资产沿用宿主 owner 限制、显式单位和 SHA-256 校验。网格不补洞、不自动翻面或修复。

打印姿态在 orientations 中以完整 link 引用指定，值为 `[x,y,z,w]` 单位四元数，表示
link 坐标到打印坐标的旋转，并与视觉几何自己的 origin 合成。每件独立平移到最小 XYZ 为零，
Z=0 表示打印床；不复用整机 FK 位姿，也不推断已提供的方向是最优方向。
缺少方向时不评分。单件适配打印机空间不代表所有零件能在同一板上排布。

打印空间检查使用 build_volume_m，XY 两侧各扣除 xy_margin_m，Z 顶部扣除 top_margin_m。
不包含支撑、裙边、筏层、工具头禁区或机器运动学限制，必须在真实切片时复核。

悬垂角定义为表面偏离竖直方向的角度：竖直壁为 0°，水平向下表面为 90°。
检查超出 max_overhang_from_vertical_deg 的向下三角面，排除整面位于床面容差带内的三角面。
bed_tolerance_m 只是排除床面数值误差的几何容差，不应随意设成层高。
风险面积统计全部选定三角面；每件最多返回 256 个风险面的定位详情，截断会明确标记。
不判断桥接是否有两端支撑、下层是否已经托住悬垂、支撑是否能拆除，也不将风险面积换算成
支撑体积、失败概率或实际打印质量。复杂零件建议通过不同 id 比较显式候选方向。

示例中的 220×220×250 mm 打印空间、5 mm 余量、45° 角度与 0/2000 mm² 面积基准
都是演示假设，不能视为已确认的打印机能力或验收要求。项目来源参数中的 PLA、0.4 mm 喷嘴、
0.2 mm 层高也不构成实际切片记录。网格闭合前检查不证明无自相交、壁厚合格或实物强度。

示例方向是分别比较六个轴向候选后选出的低悬垂风险候选：前壳局部 +Y 指向打印 +Z，
后壳局部 -Y 指向打印 +Z。其余表面质量、支撑可拆除性和床面附着仍未验证，不声称全局最优。
2026-11-15 在当前 project_1 固定资产上，默认局部 Z 朝上时风险面积合计约 7949 mm²，
上述候选方向合计约 479 mm²；这个变化不能解释为打印失败概率的变化。

后续优先补充：局部壁厚及薄壁区域、小特征保留、标定公差下的孔轴/壳体配合、切片后的
支撑耗材与打印时间。设计参数 wall_target 仅为目标，不能直接冒充测量到的最小壁厚；
实体体积也不能乘填充率来代替实际耗材。

当前电气评估保留轻量的既有规则。完整电路瞬态、充放电、热与声学仿真按具体设计风险再接入，
不作为普通 FDM 外壳方案比较的默认必选项。不同评估策略应明确列出所需指标，缺失项仍保留未知。

制造性测试：`python.cmd -B -m unittest engine.tests.test_manufacturing -v`，覆盖开口/反向网格、
单位、姿态、打印空间余量、哈希变化、解析悬臂面积和真实 project_1 固定资产。

## 轻量电气核对

```powershell
.\python.cmd -B -m engine.evaluator examples/project_1 --config engine/evaluator/examples/project_1_electrical.json
```

新增三项与 electrical_rules 独立，不改变既有规则的含义；均为默认硬约束、二值评分。
原始范围和裕量仍保留用于诊断，不把更高电压/更大充电电流当作更优设计。
任一未知项使组合总分保持 null。

供电检查遍历所有有效 power 网络，每网要求一个声明电源；逐个比较所有其他接收/被动电源
触点的完整 voltage_limits 范围，不能仅因范围有交集就通过。数据来源是声明引脚参数，
并不代表已预测真实输出电压。每个单元使用 pin.reference_pin，或策略显式提供的
ground_pins[单元引用]；参考引脚必须属于同一单元并连接到 ground 网络，源与接收端的
参考地必须相同。多源电源切换、充放电方向、电流负载和数字 VIH/VIL 不在此检查范围。

GPIO 核对使用软件声明、config_file 与完整 inventory。inventory 的规范 JSON 摘要必须
匹配 logic.software_projects 中的 source_manifest_hash，配置文件须在该清单内，再由宿主
按文件 hash 核验字节。因此不能用任意 policy 中的新文件 hash 冒充已固定的软件。
源码限制 256 KB / 10000 AST 节点，仅读取选定根常量的字面量赋值，绝不导入/执行固件；
模块级调用、动态修改、重复赋值和复杂配置明确不支持。函数定义本身不会执行。
配置更新后需按项目正常流程更新软件 pin 和评估 inventory，不通过 evaluator 改写 pin。

bindings 把配置路径（例如 `["BUTTONS","snooze"]`）关联到控制器 pin 和 peer_pin：
核对整数 GP 编号与 pin.number，并验证两端在同一个 signal 网络。当前编号规则显式为
rp2040_gp，不把其他平台的 D 引脚别名猜测成 GP 编号。只检查指定映射，不代表固件在运行时
使用了这些常量，也不验证 GPIO 模式、上拉、总线事务或硬件 pin mux。

values 可与已知的 dimensionless 整数元件参数比较（示例为 RTC i2c_address），或与策略的
expected 整数比较（示例为 SPI0/I2C1）。后者会标记 policy_expected_value，仅代表明确的
项目配置预期，不是从 MCU 能力数据推导的总线复用结论。

充电检查要求指定 charger_pin 与 battery_pin 连接到同一 power 网，并从各自所属单元的
指定参数读取电流。单位通过现有 Quantity 转成 A；有范围时取充电电流上界与电池允许上限
的下界比较。只使用 known 参数，不把 assumed 或 unknown 转成已验证的额定值。
它不验证充电器内部连接、化学体系、充电曲线、温度或保护功能。

project_1 示例实跑：5 项供电范围核对、13 项 GPIO 接线映射和 3 项总线/地址配置核对通过；
主控 charge_current 未知，而电池 maximum_charge_current 为 400 mA，所以充电兼容性及
总分保持未知。不能用稳压器峰值电流替代充电电流。

测试：`python.cmd -B -m unittest engine.tests.test_electrical_evaluator -v`。
