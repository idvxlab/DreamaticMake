from copy import deepcopy
from unittest import TestCase

from zhizao import m1_fabrication as fabrication, m1_integration


def assembly(*requests):
    w=dict(project="fixture", revision=7, requests=list(requests), source_items=[
        dict(name="轴座",part="housing",specs=[],detail="成品直接装配。"),
        dict(name="平底小头紧固件",specs=[dict(value="头径3.5至3.6mm",basis="design")],
             detail="按图核实，不得手持打磨。"),
        dict(name="后盖钉",specs=[],detail="原盘头直接装配。")])
    report=dict(project="fixture",revision=8,base=7,design=dict(
        assumptions=[],pending=[],systems=dict(
            fasteners=[dict(name=w["source_items"][1]["name"],line=2,head="tab",head_tool="十字批头",note="先起牙"),
                       dict(name="后盖钉",line=3,head="lid",note="对角拧紧")],
            prints=[dict(part="base",basis="清理支撑后试拧底孔")]),
        motion=dict(tools=[dict(part="tab",operation="交替轻锁")],
                    insertions=[dict(part="housing",operation="侧向平移")],assumptions="先检查工具空间。")))
    return w,report


class OperatorInstructions(TestCase):
    def test_explicit_precise_outsourcing_in_current_bill(self):
        for request in ("不要外协","禁止委托加工","不允许委托精密加工"):
            w,r=assembly(request)
            w["source_items"][1].update(detail="毛坯与另一组分列。委托精密加工，以杆轴为基准仅定径头部外周。禁止自行打磨。")
            before=deepcopy((w,r))
            task,=fabrication.tasks(w,r)
            self.assertEqual((task["id"],task["parts"]),("fabrication/2",["tab"]))
            self.assertIn("外协",task["summary"])
            self.assertIn("清单说明",task["action"])
            self.assertEqual((w,r),before)

    def test_residual_operations_after_bill_changed_to_stock(self):
        for field, text, tag in (
            ("tool","只用验收合格的第2项加工钉，先起牙。","装配步骤"),
            ("fastener","先检查加工后十字槽完整啮合。","紧固说明"),
            ("print","清除支撑，分别用加工钉和后盖原钉试拧底孔。","打印说明"),
            ("assumption","预装先验收加工钉，核对轴座装配。","设计假设"),
            ("pending","第2项是专门加工要求，逐颗核实。","待核事项"),
            ("motion","第 2 行按加工后最大头径复查。","运动假设")):
            with self.subTest(field=field):
                w,r=assembly("外购件不允许二次加工")
                d=r["design"]
                if field=="tool":
                    d["motion"]["tools"][0]["operation"]=text
                elif field=="fastener":
                    d["systems"]["fasteners"][0]["head_tool"]=text
                elif field=="print":
                    d["systems"]["prints"][0]["basis"]=text
                elif field=="assumption":
                    d["assumptions"]=[text]
                elif field=="pending":
                    d["pending"]=[text]
                else:
                    d["motion"]["assumptions"]=text
                m1_integration.review(w,r)
                task,=r["assembly_tasks"]
                self.assertIn(tag,task["action"])
                self.assertIn("再次加工",task["summary"])
                self.assertEqual(task["id"],"fabrication/guide" if field in ("print","assumption") else "fabrication/2")

    def test_named_part_and_unbound_instruction_do_not_relabel_another_line(self):
        w,r=assembly("不要外协加工")
        d=r["design"]
        d["motion"]["insertions"][0]["operation"]="需先交给工厂车削内孔。"
        d["assumptions"]=["由加工方精车定位面。"]
        rows={v["id"]:v for v in fabrication.tasks(w,r)}
        self.assertEqual(set(rows),{"fabrication/1","fabrication/guide"})
        self.assertEqual(rows["fabrication/1"]["parts"],["housing"])
        self.assertEqual(rows["fabrication/guide"]["parts"],[])
        w["source_items"]=[]
        self.assertEqual([t["id"] for t in fabrication.tasks(w,r)],["fabrication/guide"])

    def test_historical_quotes_negative_and_routine_service(self):
        w,r=assembly("不要外协加工，只有家用打印机和普通手工具，外购件禁止二次加工")
        w.update(observations=[dict(detail="委托精密加工")],sourcing=dict(note="加工钉"))
        r["design"]["assumptions"]=[
            "原设计需要委托精密加工，交给厂家精车。现在直接使用成品。",
            "旧版说明写着“委托精密加工，验收加工钉”，已作废。",
            "不得采用加工钉，不接受外协，无需机加工。原厂已精车，无需自行打磨。",
            "不委托精密加工，不外协，不采用加工钉，免加工直接装配。",
            "后盖使用原十字盘头成品，头下计长，不作二次加工。不作任何机械加工。",
            "售后请交给厂家检测，返修由加工方处理。出厂已完成数控加工。",
            "原方案仅供对照，改用现成小头螺钉。若无现货，先暂停核实。",
            "清除打印支撑，轻去毛刺，断电压接、焊接、试拧。拆装后复查螺纹磨损。",
            "实测安装孔径、偏心和工具可达性，确认没有开裂。"]
        r["design"]["pending"]=["不能拿加工钉的尺寸当作成品实测结果。"]
        r["design"]["systems"]["fasteners"][0]["note"]="不磨头、不改孔、不要求外协。"
        self.assertEqual(fabrication.tasks(w,r),[])

    def test_unrelated_negation_and_prior_option_do_not_excuse_new_instruction(self):
        w,r=assembly("不要外协")
        r["design"]["assumptions"]=["不要手持打磨，仍须委托精密加工。"]
        self.assertTrue(fabrication.tasks(w,r))
        r["design"]["assumptions"]=["此前取消了外协，本版委托加工。"]
        self.assertTrue(fabrication.tasks(w,r))
        r["design"]["assumptions"]=["安装之前，先委托精密加工。"]
        self.assertTrue(fabrication.tasks(w,r))

    def test_cross_line_blank_count_and_direct_operation_are_stale(self):
        w,r=assembly("不要外协")
        w["source_items"][2]["detail"]="与第2项合计仍为原6颗毛坯，本行4颗不加工。"
        r["design"]["motion"]["tools"][0]["operation"]="只用加工钉。"
        issues={t["id"]:t for t in fabrication.tasks(w,r)}
        self.assertIn("共用毛坯",issues["fabrication/3"]["summary"])
        self.assertIn("加工件装配",issues["fabrication/2"]["summary"])
        w["source_items"][2]["detail"]="旧版与第2项合计6颗毛坯，已取消。可原样装配。"
        r["design"]["motion"]["tools"][0]["operation"]="从后装入，禁止混用加工钉。"
        self.assertEqual(fabrication.tasks(w,r),[])

    def test_stock_and_process_specification_have_different_scope(self):
        w,r=assembly("不要外协")
        w["source_items"][1]["specs"]=[dict(value="加工后头径3.5至3.6mm",basis="design")]
        w["source_items"][2]["detail"]="与第2项共用同一批毛坯，本行不加工。"
        r["design"]["motion"]["tools"][0]["operation"]="只用加工钉。"
        self.assertEqual(fabrication.tasks(w,r),[])
        w["source_items"][1]["specs"].append(dict(value="委托精密加工",basis="design"))
        task,=fabrication.tasks(w,r)
        self.assertIn("外协",task["summary"])
        self.assertIn("采购规格",task["action"])

    def test_machine_tool_limits_only_when_relevant(self):
        w,r=assembly("外购件不允许二次加工")
        r["design"]["systems"]["prints"][0]["basis"]="自制件加工后内径应复测，允许车床精车。"
        self.assertFalse(fabrication.tasks(w,r))
        w["requests"]=["只有家用打印机和普通手工工具"]
        self.assertIn("机加工",fabrication.tasks(w,r)[0]["summary"])
        w["requests"]=["不要委托加工"]
        self.assertFalse(fabrication.tasks(w,r))
        w["requests"]=[]
        r["design"]["motion"]["tools"][0]["operation"]="委托精密加工后试配。"
        self.assertFalse(fabrication.tasks(w,r))
