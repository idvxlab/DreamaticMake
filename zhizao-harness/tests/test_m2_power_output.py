"""Exact voltage rails and connector direction on a single selected option."""
from copy import deepcopy
from unittest import TestCase

from zhizao import m2_fit as fit, m2_visual_assessment as visual, m2_variant_review as variants
from zhizao import m2_power_output as output


def context(socket="A"):
    specs=["USB供电","直流5V","持续输出至少2A"]
    if socket:
        specs.append("USB-"+socket+"输出")
    row=dict(part="source",name="USB电源适配器",quantity="1 个",detail="固定电压输出",
             specs=[dict(basis="design",value=v) for v in specs])
    design=dict(parts=[],systems=dict(components=[dict(part="source",role="supply",v=5,a=2,peak_a=2)]))
    return fit.context(row,dict(items=[row],design=design,interfaces={},checks=[],requests=[]))


def check(*lines,socket="A"):
    return visual.assess(dict(variant="一型",heading="一型",quotes=list(lines)),context(socket))


def active(result):
    return {r["key"]:r for r in result["checks"] if r["source"]}


def rejects(result):
    return {r["key"] for r in result["checks"] if r["status"]=="fail"}


def facts_for(lines,ctx):
    fields=[dict(name=q.split("：")[0],value=q.split("：")[1],quote=q,unit="",
                 variant="一型",source="参数表") for q in lines]
    facts,valid=fit._facts(dict(detail=dict(selected="一型",options=["一型"],fields=fields)),ctx,[])
    assert valid and not any(f["authoritative"] for f in facts)
    return [f for f in facts if f["key"]=="output_current"]


def alternatives(lines,socket=None):
    ctx=context(socket)
    table=dict(link="https://item.jd.com/2024.html",title="USB 电源 入门款",selected="入门款",options=["入门款","标准款"],
               sections=[dict(heading="入门款",lines=["输出接口：USB-A","额定输出：5V/1A"]),
                         dict(heading="标准款",lines=list(lines))])
    labels=[x["label"] for x in ctx["requirements"] if x["hard"]]
    return variants.screen(table,"JD",ctx,labels)["alternatives"]


def wired_bill(plug="A",basis="design"):
    source=dict(part="adapter",name="USB电源适配器",quantity="1个",detail="外接直流电源",
                specs=[dict(basis="user",value="USB供电"),dict(basis="assumption",value="USB-A输出")])
    lead=dict(part="",name="USB供电引线",quantity="1条",detail="适配第1项，另一端为裸线。",
              specs=[dict(basis=basis,value="USB-"+plug+"公头")] if plug else [],
              query="USB-C公头，来自不可信的搜索词")
    data=dict(part="",name="USB数据线",quantity="1条",detail="控制器下载口",
              specs=[dict(basis="design",value="USB-C公头")])
    design=dict(parts=[],systems=dict(components=[dict(part="adapter",role="supply",v=5,a=2),
                                                  dict(part="load",role="controller",v=5,a=1)],
                                      wires=[["adapter.pos","load.pos"],["load.neg","adapter.neg"]]))
    return dict(items=[source,data,lead],design=design,interfaces={},checks=[],requests=[])


def compare_ports(ctx,first,others):
    labels=[r["label"] for r in ctx["requirements"] if r["hard"]]
    sections=[dict(heading=name,lines=lines) for name,lines in zip(("基础款","增强款","专业款"),[first,*others])]
    table=dict(link="https://item.jd.com/2024.html",title="USB电源 基础款",selected="基础款",
               options=[s["heading"] for s in sections],sections=sections)
    better=set()
    hint=variants.screen(table,"JD",ctx,labels,improvements=better)
    return hint,[name for name in table["options"] if variants.selection_key(table,name) in better]


class SupplyLead(TestCase):
    weak=["输出接口：USB-A","额定输出：5V/1A"]
    direct=["输出接口：USB-A","额定输出：5V/2A"]
    other=["输出接口：USB-C","额定输出：5V/3A"]
    mixed=["输出接口：USB-A + USB-C","USB-A输出：5V/1A","USB-C输出：5V/3A"]

    def test_fixed_open_lead_guides_cua_without_rewriting_the_adapter(self):
        bill=wired_bill()
        old=deepcopy(bill)
        source,data,lead=bill["items"]
        ctx=fit.context(source,bill)
        self.assertFalse(any(r["hard"] and r["key"]=="usb_a_output" for r in ctx["requirements"]))
        self.assertNotIn("power_pair",fit.context(data,bill))
        for ref in (ctx,fit.context(lead,bill)):
            note=variants.reference(ref)[0]
            self.assertIn("第1项电源与第3项供电线",note)
            self.assertIn("USB-A",note)
            self.assertNotIn("USB-C",note)
        for other in (self.other,self.mixed):
            self.assertEqual(compare_ports(ctx,self.weak,[other])[1],[])
            self.assertEqual(compare_ports(ctx,self.weak,[other,self.direct])[1],["专业款"])
            hint,better=compare_ports(ctx,other,[self.direct])
            self.assertEqual(hint["conflicts"],[])
            self.assertEqual(hint["layout_or_control"],["power_lead"])
            self.assertEqual(better,["增强款"])
            result=visual.assess(dict(variant="一型",heading="一型",quotes=other),ctx)
            self.assertEqual(result["status"],"blocked")
            self.assertIn("尚不能确认直接配套","".join(result["notes"]))
        self.assertEqual(bill["items"],old["items"])
        self.assertEqual(bill["design"],old["design"])

    def test_use_the_matching_socket_if_both_meet_the_minimum(self):
        bill=wired_bill()
        ctx=fit.context(bill["items"][0],bill)
        both=["USB-C输出：5V/3A","USB-A输出：5V/2A"]
        self.assertEqual([f["at_port"] for f in facts_for(both,ctx)],["USB-A"])
        self.assertEqual(compare_ports(ctx,self.mixed,[both])[1],["增强款"])
        self.assertIsNone(compare_ports(ctx,both,[self.other])[0])

    def test_reverse_plug_and_formal_review_use_same_bill_relationship(self):
        bill=wired_bill("C","user")
        bill["items"][-1]["detail"]="适配器至机内分线点，采用开尾电源线。"
        ctx=fit.context(bill["items"][0],bill)
        self.assertEqual(compare_ports(ctx,self.weak,[self.direct,self.other])[1],["专业款"])
        for lines,needs_pair in [(self.other,False),(self.direct,True)]:
            fields=[dict(name=q.split("：")[0],value=q.split("：")[1],quote=q,unit="",
                         variant="一型",source="参数表") for q in lines]
            choice=dict(detail=dict(selected="一型",options=["一型"],fields=fields,verdict="candidate"))
            review=fit._assess(choice,ctx,[],False)
            self.assertEqual(review["status"],"blocked")
            self.assertEqual(any("第3项供电线" in g and "USB-C" in g for g in review["gaps"]),needs_pair)

    def test_unfixed_lead_leaves_both_ports_possible(self):
        for plug in ("A",""):
            bill=wired_bill(plug,"assumption")
            ctx=fit.context(bill["items"][0],bill)
            self.assertIn("可换线假设" if plug else "插头类型未定",variants.reference(ctx)[0])
            self.assertEqual(compare_ports(ctx,self.weak,[self.other])[1],["增强款"])
            expected=["专业款"] if plug else ["增强款","专业款"]
            self.assertEqual(compare_ports(ctx,self.weak,[self.other,self.direct])[1],expected)

    def test_no_pair_for_stale_ambiguous_or_wrong_direction_evidence(self):
        for mutation in ("two_sources","two_leads","quantity","wiring","wrong_row","device_end","stale"):
            bill=wired_bill()
            systems=bill["design"]["systems"]
            source,_,lead=bill["items"]
            if mutation=="two_sources":
                systems["components"].append(dict(part="other",role="supply",v=5,a=2))
            elif mutation=="two_leads":
                bill["items"].append(deepcopy(lead))
            elif mutation=="quantity":
                lead["quantity"]="2条"
            elif mutation=="wiring":
                systems["wires"].pop()
            elif mutation=="wrong_row":
                lead["detail"]="适配第2项，另一端为裸线。"
            elif mutation=="device_end":
                lead["detail"]="设备端为 USB-A 公头，另一端为裸线。"
            else:
                bill["_stale_power_bill"]=True
            self.assertNotIn("power_pair",fit.context(source,bill),mutation)


class Output(TestCase):
    def test_generic_usb_never_promotes_a_weak_named_socket_using_a_device_rating(self):
        for socket in (None,"A"):
            for port in ("USB-A输出：5V/1A","USB-A口输出：5V=1000mA","单口额定输出：5伏1安"):
                for extra in (["额定输出：5V/3A"],["输出电压：5V","输出电流：3A"]):
                    lines=["输出接口：USB-A",port,*extra]
                    with self.subTest(socket=socket,lines=lines):
                        self.assertEqual(rejects(check(*lines,socket=socket)),{"output_current"})
                        self.assertEqual([f["value"] for f in facts_for(lines,context(socket))],[1])
                        self.assertEqual(alternatives(lines,socket),0)

    def test_generic_usb_finds_an_independent_usable_rail_and_keeps_its_source(self):
        ports=["USB-A输出：5V/1A、9V/3A","USB-C输出：5V/3A、9V/1A"]
        for ordered in (ports,ports[::-1]):
            lines=["输出接口：USB-A + USB-C",*ordered,"双口总输出：5V/4A"]
            for socket,port,amount,status in [(None,"C",3,"unknown"),("C","C",3,"unknown"),("A","A",1,"fail")]:
                with self.subTest(socket=socket,lines=lines):
                    result=check(*lines,socket=socket)
                    rating=active(result)["output_current"]
                    self.assertEqual(rating["status"],status)
                    self.assertIn(f"USB-{port} 口 5 V 档",rating["evidence"])
                    self.assertEqual(rating["quotes"],[ports[1 if port=="C" else 0]])
                    self.assertFalse(any(c["status"]=="pass" for c in result["checks"]))
                    self.assertEqual([(f["value"],f["at_port"]) for f in facts_for(lines,context(socket))],
                                     [(amount,"USB-"+port)])
            self.assertEqual(alternatives(lines),1)
            self.assertEqual(alternatives(lines,"A"),0)

    def test_only_reject_when_every_eligible_port_is_known_to_be_weak(self):
        for names in (("USB-A","USB-C"),("USB-A1","USB-A2")):
            lines=[names[0]+"输出：5V/1A",names[1]+"输出：5V/1.5A","额定输出：5V/3A"]
            self.assertEqual(rejects(check(*lines,socket=None)),{"output_current"})
            self.assertEqual(alternatives(lines),0)
            lines[1]=names[1]+"输出：5V/3A"
            self.assertEqual(alternatives(lines),1)
        self.assertEqual(rejects(check("USB-C输出：5V/1A、9V/3A",socket=None)),{"output_current"})
        lines=["USB-A输出：5V/1A","USB-C输出：9V/3A"]
        self.assertEqual(rejects(check(*lines,socket=None)),{"output_current"})
        self.assertEqual(rejects(check(*lines,socket="C")),{"output_voltage"})
        conditional=["USB-A输出：5V/1A","USB-C PD输出：5V/3A"]
        self.assertFalse(rejects(check(*conditional,socket=None)))
        self.assertEqual(rejects(check(*conditional,socket="A")),{"output_current"})
        self.assertEqual(alternatives(conditional),0)

    def test_shared_or_unidentified_second_port_and_conditional_outputs_are_undecided(self):
        for rows in (["输出接口：USB-A + USB-C","USB-A输出：5V/1A","双口合计：5V/3A"],
                     ["输出接口：USB-A + USB-C","输出电流：3A","共享输出：5V/3A"],
                     ["输出接口：USB-C","USB-C PD快充输出：5V/3A","输出电压：5V","输出电流：3A"],
                     ["输出接口：USB-A","USB-A输出：5V/3A（仅快充）","额定输出：5V/3A"],
                     ["输出接口：USB-A","USB-A输出：5V/1A","USB-A输出：5V/3A"],
                     ["输出接口：USB-A","USB-A输出：5V/3A","额定输出：5V/1A"],
                     ["输出接口：USB-A","USB-A输出：5V/3A","总输出：5V/1A"],
                     ["输出接口：USB-A","USB-A输出：5V/3A","输出电流(mA)：1000"],
                     ["输出接口：USB-A","USB-A输出：5V/3A","输出电流：1A"]):
            with self.subTest(rows=rows):
                self.assertFalse(rejects(check(*rows,socket=None)))
                self.assertFalse(facts_for(rows,context(None)))
                self.assertEqual(alternatives(rows),0)

    def test_output_pairs_are_not_independent_or_interchangeable(self):
        for text in ("额定输出：5V/1A、9V/2A","输出：5V⎓1A / 9V⎓2A",
                     "输出档位：9V 2A，5000mV 1000mA","额定输出：5伏1安、9伏2安"):
            result=check(text)
            self.assertEqual(rejects(result),{"output_current"},text)
            self.assertIn("5 V 档",active(result)["output_current"]["evidence"])
        self.assertEqual(rejects(check("额定输出：9V/1A")),{"output_voltage"})
        self.assertNotIn("output_current",active(check("额定输出：9V/1A")))
        self.assertFalse(rejects(check("额定输出：5V/2A、9V/1A")))
        self.assertFalse(rejects(check("额定输出：5V/1A、5V/2A")))

    def test_never_combine_different_output_ports(self):
        offer=("USB-A输出：5V 1A","USB-C输出：5V 3A")
        self.assertEqual(rejects(check(*offer)),{"output_current"})
        other=check(*offer,socket="C")
        self.assertFalse(rejects(other))
        self.assertIn("3.0A",active(other)["output_current"]["evidence"])
        self.assertFalse(rejects(check("输出接口：USB-A + USB-C","额定输出：5V/1A")))
        self.assertFalse(rejects(check("USB-C输出：5V/1A")))
        self.assertNotIn("output_current",active(check("USB-C输出：5V/1A")))

    def test_unscoped_scalar_cannot_hide_or_create_a_conflict_for_one_port(self):
        mixed=("USB-A输出：5V/1A","USB-C输出：5V/3A","输出电流：3A")
        for lines in (mixed,("额定输出：5V/1A、9V/2A","输出电流：2A")):
            self.assertEqual(rejects(check(*lines)),{"output_current"})
            fields=[dict(name=q.split("：")[0],value=q.split("：")[1],quote=q,unit="",
                         variant="一型",source="参数表") for q in lines]
            facts,_=fit._facts(dict(detail=dict(selected="一型",options=["一型"],fields=fields)),context(),[])
            self.assertEqual([f["value"] for f in facts if f["key"]=="output_current"],[1])
        self.assertNotIn("output_current",active(check("输出接口：USB-A + USB-C","输出电流：1A")))

    def test_connector_direction_and_kind(self):
        for name in ("USB-C","USB Type-C","Type-C 母座"):
            self.assertEqual(rejects(check("输出接口："+name)),{"usb_a_output"})
        self.assertFalse(active(check("输入接口：USB-C","下载接口：Type-C","输出接口：USB-C公头")))
        self.assertEqual(rejects(check("USB输出：USB-A",socket="C")),{"usb_c_output"})
        self.assertFalse(rejects(check("输出接口：USB-A 和 USB-C")))
        cable=dict(name="供电引线",part="",quantity="1 条",detail="",specs=[dict(value="USB-A公头",basis="design")])
        ctx=fit.context(cable,dict(items=[cable],design={},interfaces={},checks=[],requests=[]))
        for label,end,wanted in [("输入插头","Type-C 公头",True),("输入插头","USB Type-A 公头",False),
                                  ("设备端插头","USB-C公头",False),("输入接口","USB-C母座",False)]:
            r=visual.assess(dict(variant="一型",heading="一型",quotes=[label+"："+end]),ctx)
            self.assertEqual(bool(rejects(r)),wanted,(label,end))

    def test_unsafe_assumptions_and_incomplete_ratings(self):
        cases=("输入：5V/1A","功率：5W","多口总输出：5V/1A","USB总输出：5V/1A",
               "输出参数：5V/1A（仅快充）","输出档位：5V/1A、其他协议见注",
               "额定输出：5V/1MA","额定输出：5V 1000","峰值输出：5V/1A",
               "额定输出：5V - 9V 1A","额定输出：5V/1A 或其他","额定输出：0V/1A")
        for case in cases:
            self.assertNotIn("output_current",active(check(case)),case)
        self.assertFalse(output.collect([("额定输出","5V/1A")],dict(requirements=[])))
        ctx=context()
        for rule in ctx["requirements"]:
            if rule["key"]=="output_voltage":
                rule.update(hard=False)
        self.assertFalse(output.collect([("额定输出","5V/1A")],ctx))

    def test_match_remains_merchant_only_even_when_all_numbers_match(self):
        result=check("额定输出：5V/2A","输出接口：USB-A母座")
        self.assertEqual(result["status"],"blocked")
        self.assertTrue(all(x["status"]=="unknown" for x in result["checks"]))
        self.assertIn("仅有商家声明",active(result)["output_current"]["evidence"])
        self.assertFalse(rejects(check("额定输出：5V/1A","额定输出：5V/3A")))

    def test_screen_can_recommend_rereading_a_real_alternative_but_not_price_or_unselected_evidence(self):
        table=dict(link="https://item.jd.com/2024.html",title="USB 电源 入门款",selected="入门款",options=["入门款","标准款"],
                   sections=[dict(heading="入门款",lines=["输出接口：USB-A","额定输出：5V/1A、9V/2A"]),
                             dict(heading="标准款",lines=["输出接口：USB-A","额定输出：5V/2A"])])
        ctx=context()
        labels=[x["label"] for x in ctx["requirements"] if x["hard"]]
        orig=deepcopy(table)
        self.assertEqual(variants.screen(table,"JD",ctx,labels),
                         dict(conflicts=["输出电流≥2 A"],alternatives=1,layout_or_control=[]))
        self.assertEqual(orig,table)
        table["sections"][1]["lines"]=["输出接口：USB-C","额定输出：5V/3A"]
        self.assertEqual(variants.screen(table,"JD",ctx,labels)["alternatives"],0)

    def test_automatic_review_requires_quoted_variant_and_real_row(self):
        field=dict(name="额定输出",value="5V/1A、9V/2A",quote="额定输出：5V/1A、9V/2A",
                   variant="一型",source="参数表第2行",unit="")
        for changes,want in [({},True),({"source":"标题"},False),({"variant":"二型"},False),
                             ({"value":"5V/1A"},False),({"quote":"输入：5V/1A、9V/2A"},False)]:
            choice=dict(detail=dict(selected="一型",options=["一型","二型"],fields=[dict(field,**changes)]))
            facts,valid=fit._facts(choice,context(),[])
            self.assertTrue(valid)
            self.assertTrue(all(not f["authoritative"] for f in facts))
            self.assertEqual(any(f["key"]=="output_current" and f["value"]==1 for f in facts),want,changes)
