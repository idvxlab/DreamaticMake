---
name: source-components
description: 将智造项目的 BOM 转成外购清单，查厂家图纸和商品链接，在更换型号、指定店铺 SKU 或扣减已有物料时复核证据。适用于零部件寻源和采购前核对，实际下单与实物测试由各自的流程处理。
---

# 核对外购零件

在仓库根目录运行。输入为 BOM 数组或含 `bom` 数组的项目 JSON。保留稳定的 `id`，并带上 `name`、`qty`、`model`、`spec`、`action` 和已知的 `owned_qty`。同一零件的需求和已有数量应使用同一单位。

```sh
python -m zhizao.sourcing project.json output
python -m zhizao.sourcing project.json output --live
```

第一条命令生成按工程零件排列的采购清单、按商品合并的 `购买明细.csv` 和 `procurement.json`。复用经过核对的商家详情页。运行 `--live --all` 可逐项查找还缺的链接。复核指定商品时追加 `--offer 零件ID "完整商品链接" --variant 零件ID "页面所选规格"`，保留淘宝或天猫链接中的商品 ID 和 skuId。读取各行的 `offer_checks` 获取核对状态与原始观察时间。

- CAD 接口引用 `sources[].url`、对应厂家栏目及具体规格。BOM 的设计要求、商品标题和实物测量分别保留来源。改为其他电压、控制方式或连接器时重新匹配型号。
- 搜索入口用于寻源。`search_result` 表示搜索页出现候选，`product_page_model_observed` 表示商品页上有型号。`sku_and_model_observed` 还要求页面内当前 SKU 与目标一致，并核对申请的选项。在交付中把价格和库存的空值写为“未核实”。
- 修改项目时调用 `source_bom(bom, out, live=True, previous=上版采购报告)`，保留原观察时间，核查变化项。需要重查所有当前待购型号时使用 `--live --all --refresh`。
- 淘宝和京东复用项目浏览器配置，亚马逊匿名访问。浏览器占用、验证页和网络超时会记录在各平台的状态中，其余零件可以继续处理。仅在当前目标确实依赖受限页面时请用户在项目浏览器操作。登录成功与能否取得某个 SKU 的可读证据分别记录。

本仓库中有已复核厂家记录的示例为 Noctua NF-A4x10 5V 三针风扇、Actuonix L12-50-50-6-R 推杆、Pololu #1350 控制板。记录见 `zhizao/parts-evidence.json`，实网和离线回归的区别及结果见 `evaluations/sourcing.json`。

面向制作者的入口应落在可订购的具体商品页。实际从清单打开商品，对照货号、尺寸、下单选项和包装；遇到空白页、通用类目或访问验证时，优先找能打开的其他经销商。采购组按实际需要拆分，跨组用到的同一包装按欠料合计。商家未给出的关键尺寸写在购买前核对栏。商品库 `zhizao/purchase-products.json` 将组合采购绑定到具体名称和规格。

在准备购买时核对需求单位与销售单位。缺两只、详情写每袋五十只的情形，要给出条件购买量一袋与余量四十八只；多包装选项和未确认的 SKU 仍需核对。保留商品详情的原始措辞和观察日期。
