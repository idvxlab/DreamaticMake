from unittest import TestCase
from zhizao import m1_fabrication as fabrication, m1_integration


def work(text,detail,finish=""):
    row=dict(name="轴套",part="bush",detail=detail,
             specs=[dict(value=finish,basis="design")] if finish else [])
    return dict(project="lamp",revision=4,requests=[text],source_items=[row])


class Fabrication(TestCase):
    def test_explicit_project_terms_survive_a_revision_until_operator_relaxes_them(self):
        report=dict(project="lamp",revision=4,requirements=[{"text":"这次不能委托加工，外购件不要二次加工。"}])
        w=work("修复支承问题","由加工方精车内孔。","加工后内径6mm")
        self.assertEqual(set(fabrication.context(w,report)),{"outside","stock_only"})
        self.assertEqual(len(fabrication.tasks(w,report)),1)
        self.assertEqual(fabrication.context(dict(w,project="b"),report),{})
        self.assertEqual(fabrication.context(dict(w,revision=5),report),{})
        w["requests"].append("现在可以委托加工，采购件允许二次加工。")
        self.assertEqual(fabrication.tasks(w,report),[])

    def test_unsupported_manufacturing_returns_to_design_loop(self):
        w=work("我只有家用3D打印机和普通手工具，不想委托加工，请修复装配。","另由具备精密夹持和同轴加工能力的加工方修整头部外圆。")
        self.assertEqual(set(m1_integration.context(w)["fabrication_limits"]),{"outside","home_tools"})
        report=dict(project="lamp",revision=5,base=4)
        m1_integration.review(w,report)
        task,=report["assembly_tasks"]
        self.assertEqual(task["id"],"fabrication/1")
        self.assertEqual(task["parts"],["bush"])
        self.assertIn("外协",task["summary"])

    def test_not_a_default_ban_and_no_evidence_inferred_from_a_question(self):
        for sentence in ["能不能委托加工？","是不是不允许外协","尽量不要委托加工","如果不能委托加工，就改设计。",
                         "螺母不要委托加工","之前不能委托加工","我没有说不能委托加工","外协也行",""]:
            self.assertEqual(fabrication.policy([sentence]),{},sentence)
        for text in ("直接用成品，无需委托加工。","不能用车床，保留原规格。","原方案曾经外协，已取消。","自行试装，加工后倒角。"):
            self.assertFalse(fabrication.tasks(work("不要委托加工",text),{}))
        w=work("不要委托加工","核实成品安装。")
        w["observations"]=[dict(detail="由加工方车削。")]
        self.assertFalse(fabrication.tasks(w,{}))

    def test_hand_finish_can_be_allowed_when_machine_tools_are_not(self):
        w=work("只有家用打印机和普通手工工具","自行去毛刺和试装。","加工后表面去毛刺")
        self.assertFalse(fabrication.tasks(w,{}))
        w["source_items"][0]["detail"]="在车床精车端面。"
        self.assertIn("机加工",fabrication.tasks(w,{})[0]["summary"])
        w["requests"].append("可以使用机床")
        self.assertFalse(fabrication.tasks(w,{}))
