"""Load estimates guide comparison, without pinning a search or editing an old bill."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

import test_m2_order as orders
import test_m2_study as studies
import test_m2_visual_receipt as receipts
from test_m2_visual_assessment import section
from zhizao import m1, m2_fit, m2_order, m2_requirements as req, m2_sourcing as sourcing, m2_study
from zhizao.m2_variant_review import reference
from zhizao.m2_visual_assessment import assess
from zhizao.m2_visual_agent import VisualTask


def load(*extra, part="motor", role="actuator"):
    spec=[dict(value="工作电压5V",basis="design"),dict(value="逻辑电平3.3V",basis="design")]
    spec.extend(dict(value=text,basis=basis) for text,basis in extra)
    item=dict(name="直流电机",part=part,quantity="1 个",detail="",specified="",urls=[],
              specs=spec,query="直流电机 5V堵转电流不超过1.2A")
    component=dict(part=part,role=role,v=5,a=.45,peak_a=1.2,basis="按原型估算")
    design=dict(parts=[dict(id=part)],systems=dict(components=[component]),
                layout=dict(slots=[dict(part=part,size=[28,20,13])])) if part else {}
    values=dict(design=design,items=[item],requests=["仅检索京东"],interfaces={},checks=[])
    return item,values


def plan(item,values):
    return sourcing.search_plan(item,values,{})


class CurrentBudget(TestCase):
    def test_current_assumption_kept_in_line_only_and_represented_separately(self):
        item,values=load(("5V堵转电流不超过1.2A","assumption"))
        saved=deepcopy((item,values))
        query,ctx=plan(item,values)
        self.assertEqual(query,"直流电机")
        self.assertEqual({r["key"]:r["value"] for r in ctx["requirements"] if r["unit"]=="V" and r["hard"]},
                         {"voltage":5,"logic_voltage":3.3})
        self.assertEqual(ctx["public_need"]["specs"],item["specs"])
        # The screened terms remain available for refinement, separate from
        # the category sent to the marketplace on the first pass.
        self.assertEqual(sourcing.need(item,dict(requests=values["requests"]))["query"],
                         "直流电机 工作电压5V 逻辑电平3.3V")
        self.assertEqual([(r["key"],r["hard"]) for r in ctx["requirements"] if r["unit"]=="A"],
                         [("stall_current",False)])
        notes=reference(ctx,item=item)
        self.assertTrue(any("5 V 下持续 0.45 A、峰值 1.2 A" in n for n in notes))
        self.assertTrue(any("5 V 下堵转电流≤1.2 A" in n for n in notes))
        self.assertEqual((item,values),saved)

    def test_new_and_old_uninstalled_loads_preserve_hard_channel_and_rating(self):
        for text,key in (("启动电流≤900mA","starting_current"),("起动电流0.9A","starting_current"),
                         ("浪涌电流至少0.9A","inrush_current"),("峰值电流0.9A","peak_current"),
                         ("工作电流0.9A","operating_current"),("空载电流0.9A","no_load_current"),
                         ("峰值电流预算0.9A","peak_current"),("启动电流约900mA","starting_current"),
                         ("待机电流0.9A","standby_current")):
            with self.subTest(text=text):
                item,values=load((text,"assumption"),("额定电流至少2A","user"),part="")
                public,ctx=plan(item,values)
                self.assertNotIn("0.9",public)
                self.assertNotIn("900",public)
                self.assertIn("2A",public)
                self.assertNotIn("至少",public)
                self.assertIn("0.9 A",str(reference(ctx,item=item)))
                self.assertEqual([(r["key"],r["hard"]) for r in ctx["requirements"] if r["unit"]=="A"],
                                 [("current",True),(key,False)])
        # An assumed working voltage or a rated cable's ampacity is not
        # an estimate of the attached load's startup demand.
        self.assertFalse(req.provisional_current(dict(basis="assumption",value="5V供电")))
        self.assertFalse(req.provisional_current(dict(basis="assumption",value="额定电流至少2A")))
        self.assertFalse(req.provisional_current(dict(basis="assumption",value="触点额定电流2A")))

    def test_independent_hard_current_and_explicit_voltage_are_not_overridden(self):
        for basis in ("design","user"):
            for key,term in (("stall_current","堵转电流"),("starting_current","启动电流"),
                             ("peak_current","峰值电流")):
                with self.subTest(key=key,basis=basis):
                    item,values=load((term+"不超过1.2A","assumption"),(term+"不超过0.8A",basis))
                    query,ctx=plan(item,values)
                    self.assertNotIn("0.8A",query)
                    self.assertTrue(any(r["key"]==key and r["op"]=="<=" and r["value"]==.8 and r["hard"]
                                        for r in ctx["requirements"]))
                    self.assertNotIn("1.2",query)
                    self.assertEqual([(r["key"],r["value"]) for r in ctx["requirements"]
                                      if r["hard"] and r["unit"]=="A"],[(key,.8)])
                    self.assertNotIn(term+"≤1.2 A",str(reference(ctx,item=item)))
                    if key=="peak_current":
                        self.assertNotIn("峰值 1.2 A",str(reference(ctx,item=item)))
        item,values=load(("5V堵转电流不超过1.2A","assumption"),("5V堵转电流不超过1.2A","user"))
        query,ctx=plan(item,values)
        self.assertIn("5V",query)
        self.assertNotIn("1.2A",query)
        self.assertNotIn("堵转电流",str(reference(ctx,item=item)))
        self.assertTrue(any(r["key"]=="stall_current" and r["hard"] for r in ctx["requirements"]))

    def test_different_operating_conditions_are_never_treated_as_the_same_quantity(self):
        item,values=load(("5V堵转电流不超过1.2A","user"),("额定电流至少0.2A","design"))
        _,ctx=plan(item,values)
        for quote in ("堵转电流：≤1000mA(6V)，≤8000mA(4.8V)","起动电流：500mA",
                      "峰值电流：2A","Stall current: 2A","inrush current: 900 mA"):
            with self.subTest(quote=quote):
                review=assess(section(quote),ctx)
                self.assertEqual(review["status"],"blocked")
                self.assertIn(quote,review["power_check"])
                checks={r["key"]:r for r in review["checks"]}
                self.assertFalse(checks["current"]["quotes"])
                self.assertEqual(checks["stall_current"]["status"],"unknown")
        rule=next(r for r in ctx["requirements"] if r["key"]=="stall_current")
        for name in ("current","peak_current","stall_current"):
            fact=dict(key=name,authoritative=True,value=.9,unit="A",source="实测但无供电条件")
            self.assertEqual(m2_fit._check(rule,[fact])["status"],"unknown")

    def test_references_drop_unrelated_ambiguous_and_invalid_estimates(self):
        item,values=load(("6V启动电流1.5A","assumption"),("峰值电流0.2A","assumption"),
                         ("峰值电流0.3A","assumption"))
        _,ctx=plan(item,values)
        notes=str(reference(ctx,item=item))
        self.assertNotIn("1.5",notes)
        self.assertNotIn("0.2 A",notes)
        self.assertNotIn("0.3 A",notes)
        for change in ("other","supplier","duplicate","part","invalid"):
            current=deepcopy(ctx)
            components=current["installation"]["design"]["systems"]["components"]
            if change=="other":
                components[0]["part"]="other"
            elif change=="supplier":
                components[0]["role"]="supply"
            elif change=="duplicate":
                components.append(components[0])
            elif change=="part":
                current["installation"]["slot"]["part"]="other"
            else:
                components[0]["peak_a"]=True
            self.assertNotIn("电流预算",str(reference(current,item=item)))
            self.assertNotIn("power_check",assess(section("堵转电流：2A"),current))

    def test_old_receipt_does_not_become_a_new_search_or_rebind_the_bill(self):
        c=receipts.Candidate()
        c.setUp()
        self.addCleanup(c.doCleanups)
        state=c.store.read()
        item=state["purchase"]["items"][0]
        item["query"]+=" 5V堵转电流不超过1.2A"
        item["specs"].append(dict(value="5V堵转电流不超过1.2A",basis="assumption"))
        c.store.save(state)
        original=c.store.read()
        # Simulate the older planner which sent its entire expanded query.
        with patch.object(req,"provisional_current",return_value=False), \
                patch("zhizao.m2_market_terms.primary_query",side_effect=lambda item,q,**kw:q), \
                patch("zhizao.m2_market_terms.compact",side_effect=lambda item,ctx,q:q):
            sink,review=c.start()
            self.assertTrue(sink.commit(review))
            old=c.sheet()
            self.assertIn("visual_review",old["items"][0])
        raw=c.path.read_bytes()
        new=c.sheet()
        row=new["items"][0]
        self.assertNotEqual(old["id"],new["id"])
        self.assertEqual(item["query"],row["query"])
        self.assertNotIn("1.2A",row["next_query"])
        self.assertNotIn("visual_review",row)
        self.assertEqual(m2_order.identity(c.store.read()["purchase"]),m2_order.identity(original["purchase"]))
        with self.assertRaises(ValueError):
            VisualTask.from_purchase(c.store,revision=0,sheet_id=old["id"],part="drive",environment="JD")
        task=VisualTask.from_purchase(c.store,revision=0,sheet_id=new["id"],part="drive",environment="JD",retain=True)
        self.assertNotEqual(sink.target["query_digest"],task._visual_target["query_digest"])
        self.assertEqual(sink.target["binding"],task._visual_target["binding"])
        self.assertEqual(task.goal["query"],row["next_query"])
        self.assertEqual(c.store.read(),original)
        self.assertEqual(c.path.read_bytes(),raw)

    def test_unfinished_study_cannot_resume_old_screen_as_new_query(self):
        c=studies.StudyHost()
        c.setUp()
        self.addCleanup(c.doCleanups)
        c.items[0]["specs"]=[dict(value="内径3mm",basis="design"),
                             dict(value="启动电流不超过0.9A",basis="assumption")]
        with patch.object(req,"provisional_current",return_value=False), patch.object(studies.m2_resources,"MAX_TOOLS",2), \
                patch("zhizao.m2_market_terms.compact",side_effect=lambda item,ctx,q:q):
            partial=c.study(c.ask())
        old=partial["purchase"]["items"][0]
        self.assertEqual(old["study"]["stage"],"screened")
        self.assertIn("0.9A",old["query"])
        status=m1.execute(c.project,"status")
        shown=status["purchase"]["items"][0]
        self.assertEqual(shown["previous_query"],old["query"])
        self.assertEqual(shown["next_query"],"联轴器 内径3mm")
        self.assertEqual(shown["study"]["screen"],old["study"]["screen"])
        updated=c.study(status,"")["purchase"]["items"][0]
        job=c.store.read()["purchase_job"]
        self.assertEqual(job["tool_history"][0]["name"],"market_search")
        self.assertEqual(updated["study"]["search_query"],shown["next_query"])
        self.assertNotIn("previous_query",updated)
        self.assertEqual(updated["study"]["binding"],old["study"]["binding"])
        self.assertNotEqual(updated["study"]["screen"],old["study"]["screen"])

    def test_legacy_resume_records_refinement_on_the_original_row(self):
        c=orders.ContinueOrder()
        c.setUp()
        self.addCleanup(c.doCleanups)
        c.items[1]["specs"]=[dict(value="工作电压5V",basis="user"),
                             dict(value="启动电流不超过0.9A",basis="assumption")]
        with patch.object(req,"provisional_current",return_value=False), \
                patch("zhizao.m2_market_terms.primary_query",side_effect=lambda item,q,**kw:q), \
                patch("zhizao.m2_market_terms.compact",side_effect=lambda item,ctx,q:q):
            c.start()
        original=c.store.read()["purchase"]
        row=original["items"][1]
        self.assertIn("0.9A",row["query"])
        projected=m1.execute(c.base,"status")["purchase"]["items"][1]
        self.assertEqual(projected["previous_query"],row["query"])
        self.assertEqual(projected["next_query"],"位置舵机 工作电压5V")
        result=c.resume(m1.execute(c.base,"status"))
        self.assertEqual(c.queries[2],projected["next_query"])
        self.assertEqual(result["procurement"]["pending"],0)
        renewed=result["purchase"]["items"][1]
        self.assertEqual(renewed["query"],row["query"])
        self.assertNotIn("previous_query",renewed)
        self.assertEqual(renewed["channels"][0]["candidates"][0]["title"],c.queries[2])
        current=c.store.read()["purchase"]
        self.assertEqual(m2_study.binding(current["items"][1]),m2_study.binding(row))
        self.assertEqual(current["batch"],original["batch"])
