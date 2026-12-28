"""The model may compare visible options without treating an unselected option as evidence."""
from copy import deepcopy
import json
from unittest import TestCase

from zhizao import m2_cap_fit, m2_fit, m2_variant_review as compare, m2_visual_assessment as visual
from zhizao import m2_visible_section as visible


def context():
    item=dict(part="c",name="电解电容",quantity="1 个",specs=[])
    design=dict(parts=[dict(id="c")],layout={"slots":[dict(part="c",mount="rack",size=[10,10,16])]},
        systems={"components":[dict(part="c",role="polarized_capacitor",capacitance_uf=470,max_v=10)]})
    return m2_fit.context(item,dict(items=[item],design=design,checks=[],interfaces={},requests=[]))


def listing():
    return dict(link="https://item.jd.com/2024.html",title="测试产品 蓝款",selected="蓝款",options=["蓝款","黑款"],
                sections=[dict(heading="蓝款",lines=["标称电容量：470μF","额定电压：6.3V","本体外径：12.5mm","本体高：20mm"]),
                          dict(heading="黑款",lines=["标称电容量：470μF","额定电压：16V","本体外径：8mm","本体高：11.5mm"])])


def screen(table,ctx=None):
    ctx=ctx or context()
    return compare.screen(table,"JD",ctx,[r["label"] for r in ctx["requirements"] if r["hard"]])


def review(table):
    return visual.assess(visible.extract(table,table["selected"],"JD"),context())


class VisibleVariants(TestCase):
    def test_only_a_successful_switch_on_the_same_sheet_gets_readback_feedback(self):
        from test_m2_visual_agent import SCOPE, Surface, choice
        from zhizao.m2_visual_agent import VisualTask
        def simulate(*,link=None,replace=False,ack="applied",specified="",gate=False):
            ctx=context()
            table=listing()
            host=Surface()
            host.frame["meta"]["table"]=table
            requests=[]
            def decide(request,pixels):
                requests.append(deepcopy(request))
                if len(requests)==1:
                    return choice(x=22,y=24),{}
                return choice("read_section",variant="黑款"),{}
            def act(command):
                if command["action"]=="read_section":
                    return dict(result="applied",table_digest=command["table_digest"])
                table.update(selected="黑款",title="测试产品 黑款")
                if link:
                    table["link"]=link
                if replace:
                    table["sections"][1]["lines"][1]="额定电压：25V"
                if gate:
                    host.frame["meta"]["gate"]="verification"
                return dict(result=ack)
            host.act=act
            task=VisualTask(scope=SCOPE,query="电解电容",constraints=[r["label"] for r in ctx["requirements"]
                            if r["hard"]],decide=decide,limit=2)
            task._source={"environment":"JD"}
            task._fit_context=ctx
            task._specified=specified
            result=task.run(host)
            if gate:
                self.assertEqual(result["status"],"waiting_user")
                host.frame["meta"].pop("gate")
                result=task.run(host)
            self.assertNotIn("improved_selection",requests[0])
            self.assertEqual(requests[0]["variant_review"]["alternatives"],1)
            self.assertNotRegex(str(requests),r"黑款|蓝款|jd.com|16V")
            return requests[-1],result
        request,result=simulate()
        self.assertTrue(request["improved_selection"])
        self.assertEqual(result["status"],"candidate")
        self.assertEqual(result["evidence"]["variant"],"黑款")
        for opts in (dict(link="https://item.jd.com/908.html"),dict(replace=True),dict(ack="stale"),
                     dict(specified="锁定其他型号"),dict(gate=True)):
            self.assertNotIn("improved_selection",simulate(**opts)[0],opts)

    def test_selected_bad_sibling_compatible_prompt_contains_only_current_constraints_and_counts(self):
        table=listing()
        initial=deepcopy(table)
        problems=screen(table)
        self.assertEqual(problems,dict(conflicts=["耐压≥10 V"],alternatives=1,layout_or_control=["body"]))
        self.assertNotRegex(json.dumps(problems,ensure_ascii=False),r"黑款|蓝款|16V|12.5|2024|jd.com|20mm")
        self.assertEqual(table,initial)
        report=review(table)
        self.assertEqual(report["status"],"mismatch")
        self.assertEqual(report["design_reviews"][0]["status"],"resize")
        self.assertIsNone(visible.extract(table,"黑款","JD"))
        table.update(selected="黑款",title="测试产品 黑款")
        self.assertIsNone(screen(table))
        result=review(table)
        self.assertEqual(result["status"],"blocked")
        self.assertIn("引脚",result["design_reviews"][0]["summary"])
        self.assertNotIn("12.5",str(result))
        self.assertTrue(all("仅有商家声明" in c["evidence"] for c in result["checks"]))

    def test_omission_ambiguity_or_another_failure_never_counts_as_improvement(self):
        for lines in (["标称电容量：470μF"],["额定电压：16V"],["额定电压：16V","标称电容量：220μF"],
                      ["额定电压：16V","额定电压：6.3V","标称电容量：470μF"],
                      ["电容量：470μF","额定电压：16V","本体直径：20mm","本体长：15mm"]):
            with self.subTest(lines=lines):
                table=listing()
                table["sections"][1]["lines"]=lines
                self.assertEqual(screen(table)["alternatives"],0)
        table=listing()
        table["sections"][1]["lines"].append("标识：蓝款")
        self.assertIsNone(screen(table))
        table=listing()
        table["sections"][1]["heading"]="蓝款"
        self.assertIsNone(screen(table))

    def test_only_the_selected_part_has_the_capacitor_role(self):
        table=listing()
        ctx=context()
        ctx["installation"]["design"]["systems"]["components"][0]["part"]="other"
        self.assertIsNone(screen(table,ctx))
        result=visual.assess(visible.extract(table,"蓝款","JD"),ctx)
        self.assertNotIn("design_reviews",result)
        self.assertEqual(result["status"],"blocked")
        self.assertEqual(visual._read("额定电压","16V")[0],"voltage")

    def test_flexible_space_is_not_a_hard_limit(self):
        table=listing()
        table["sections"][0]["lines"][1]="额定电压：50V"
        report=review(table)
        self.assertEqual(report["status"],"blocked")
        self.assertEqual(report["design_reviews"][0]["status"],"resize")
        self.assertEqual(screen(table)["conflicts"],[])
        self.assertNotIn("reservation_check",report)  # A body alone is not an overall box.
        self.assertNotRegex(str(report["design_reviews"]),"蓝款|黑款")
        self.assertFalse(any(c["status"]=="fail" for c in report["checks"]))

    def test_duplicate_unclear_and_packing_measurements_are_not_dimensions(self):
        for text in ("本体高：约20mm","本体长：19～20mm","本体长：20","本体长：20mm含引脚","包装高度：20mm",
                     "本体高度(cm)：20mm","本体长：20mm±10%","本体直径：20mm","本体高：20mm，其他型号通用"):
            table=listing()
            table["sections"][0]["lines"][-1]=text
            self.assertNotIn("design_reviews",review(table),text)
        table=listing()
        table["sections"][0]["lines"][-2:]=["本体直径(mm)：8","本体高：1.15cm"]
        signal=review(table)["design_reviews"][0]["signals"][0]
        self.assertEqual((signal["diameter_mm"],signal["length_mm"]),(8,11.5))

    def test_manufacturer_must_not_mix_body_dimensions_across_revisions(self):
        data=[dict(key=k,unit="mm",value=v,authoritative=True,version="a")
              for k,v in (("case_diameter",8),("case_length",11.5))]
        ctx=context()
        self.assertIn("厂家规格",m2_cap_fit.published(data,ctx)["summary"])
        data[0]["version"]="b"
        self.assertIsNone(m2_cap_fit.published(data,ctx))
        data[0].update(version="a",authoritative=False)
        self.assertIsNone(m2_cap_fit.published(data,ctx))
