"""Rebuild a local fixture from signed marketplace operations, never a live page."""
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import test_m2_study_sources as fixture
from zhizao import m1_integration, m2_browser, m2_discovery, m2_fit, m2_loop, m2_purchase
from zhizao import m2_research, m2_resources, m2_study, m6_workshop


class BuildReview(TestCase):
    def setUp(self):
        self.case=case=fixture.StudySources()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.work=work=case.state["work"]
        case.state["revision"]=3
        self.item=case.item
        self.item.update(detail="工作电压5V",quantity="1块",query="控制板",urls=[])
        self.layout={"slots":[dict(part="main",role="controller",size=[35,23,8],mount="base")]}
        work.update(layout=self.layout,order_id="order1",source_items=[self.item],decision_pins={},requests=["查淘宝"])
        self.report=dict(project="purchase",base=3,revision=4,interfaces={},
            design=dict(parts=[dict(id="main"),dict(id="base")],rules=[],mates=[]),
            measurements=dict(parts={"main":dict(size=[32,20,6],local_size=[32,20,6]),"base":{}}),
            checks=[dict(id=k,parts=["main","base"],status="pass") for k in ("solids","overlap|base|main")],
            integration={"layout":self.layout})

    def source(self,*,height=True,second=False,measured=False):
        case=self.case
        work=self.work
        case.seed(fixture.PAGE+(b"  Height: 6 mm\n" if height else b""))
        products=[fixture.candidate()]
        if second:
            products.append(dict(fixture.candidate(),url=fixture.MARKET+"2"))
        for c in products:
            c["detail"].update(impact=[],unknown=[],reason="待核实")
        cards=[dict(url=c["url"],title=c["title"]) for c in products]
        screen=dict(stage="screen",revision=3,screen="screen1",order="order1",
                    binding=m2_study.binding(self.item),choices=cards,rejected=[],images=0)
        browser=SimpleNamespace(modes={"Taobao":"cua"},study=SimpleNamespace(attach=lambda data:dict(data,study=screen)))
        with patch.object(m2_discovery,"market",return_value=dict(status="ok",results=cards)), \
                patch.object(m2_browser,"current",return_value=browser):
            result=m2_resources.invoke(case.store,work,"market_search",dict(platform="Taobao",query="控制板",refresh=True))
            self.assertNotIn("error",result)
        work["offline"]=True
        evidence=case.lookup(*products)
        refs=[[t["id"],t["result_sha256"]] for t in work["tool_history"] if t["name"].startswith("market_")]
        raw=[m2_purchase._proof(case.store,*pair,3) for pair in refs]
        full=m2_study.project(raw,self.item,3,"order1")
        key=m2_fit.proof_key(full)
        if measured:
            interface=dict(kind="operator",source="操作者实测",version="v1",binding="pin1",
                           facts=dict(product_url=fixture.MARKET,variant=fixture.MODEL,voltage_v=5,
                                      length_mm=32,width_mm=20,height_mm=6))
            self.report["interfaces"]["main"]=interface
            work["decision_pins"]=deepcopy(self.report["interfaces"])
            evidence={}
        else:
            work["study_sources"]={key:{k:v for k,v in evidence.items() if k!="documents"}}
        ctx=m2_fit.context(self.item,dict(items=[self.item],requests=[],checks=self.report["checks"],
              design=dict(self.report["design"],layout=self.layout),interfaces=self.report["interfaces"],
              readback=dict(parts=dict(main=dict(local_size=[31,20,6],size=[31,20,6])))))
        m2_fit.review(full,ctx,evidence)
        self.assertEqual(full["review"]["status"],"blocked",full)
        self.assertIn("按所选款式调整占位并重查装配",full["review"]["gaps"])
        self.study=m2_study.compact(full)
        work["sourcing"]={"part:main":dict(part="main",study=self.study)}
        self.record=dict(revision=3,source_revision=3,batch="order1",items=[deepcopy(self.item)],
                         receipts=refs,platforms=["Taobao"],study_sources=deepcopy(work.get("study_sources",{})),
                         entry=0,notes=[])

    def recheck(self):
        report=m2_loop.recheck_build(self.case.store,self.case.state,self.report)["part:main"]
        row=m6_workshop._buy(self.work,3,self.report)[0]
        self.assertEqual(row["status"],report["status"],row)
        self.assertIsNone(row["unit_price_cny"])
        return report

    def test_raw_sources_allow_recheck_after_rebuild_and_again_after_resize(self):
        self.source()
        self.assertNotIn("options",self.study["choices"][0]["detail"])
        result=self.recheck()
        self.assertEqual((result["before"],result["status"]),("blocked","verified"),result)
        self.assertEqual(result["choices"][0]["selected"],fixture.MODEL)
        self.assertTrue(result["choices"][0]["checks"])
        self.assertEqual(m1_integration.sizing(self.work)["main"]["status"],"verified")
        self.report["measurements"]["parts"]["main"]["local_size"][0]=31
        self.assertEqual(self.recheck()["status"],"blocked")
        self.report["measurements"]["parts"]["main"]["local_size"][0]=32
        self.assertEqual(self.recheck()["status"],"verified")
        self.case.fetch.assert_not_called()

    def test_independent_same_revision_order_without_work_history(self):
        self.source()
        self.case.state["purchase"]=deepcopy(self.record)
        self.work.pop("tool_history")
        self.work.pop("study_sources")
        self.work.pop("batch")
        self.assertEqual(self.recheck()["status"],"verified")
        self.assertEqual(self.record,self.case.state["purchase"])
        self.case.state["purchase"]["source_revision"]=2
        self.assertEqual(self.recheck()["status"],"pending")
        self.assertNotIn("main",m1_integration.sizing(self.work))

    def test_incomplete_checks_wrong_envelope_and_failed_mate(self):
        self.source()
        self.report["checks"].pop()
        self.assertEqual(self.recheck()["status"],"blocked")
        self.report["checks"].append(dict(id="overlap|base|main",parts=["main","base"],status="pass"))
        self.report["design"]["mates"]=[dict(kind="gap",a="main",b="base")]
        self.assertEqual(self.recheck()["status"],"blocked")
        self.report["checks"].append(dict(id="mate/0/gap/main/base",parts=["main","base"],status="fail"))
        self.assertEqual(self.recheck()["status"],"blocked")
        self.report["checks"][-1]["status"]="pass"
        self.report["measurements"]["parts"]["main"]["size"]=[20,32,6]
        self.assertEqual(self.recheck()["status"],"blocked")
        self.layout["slots"][0]["size"]=[23,35,8]
        self.assertEqual(self.recheck()["status"],"verified")

    def test_partial_axes_are_not_full_approval(self):
        self.source(height=False)
        self.assertEqual(self.recheck()["status"],"blocked")
        self.assertNotIn("height",m1_integration.sizing(self.work)["main"]["dimensions"])

    def test_no_arbitrary_pick_among_two_possible_choices(self):
        self.source(second=True)
        self.assertEqual(self.recheck()["status"],"blocked")
        self.assertNotIn("main",m1_integration.sizing(self.work))
        # Losing a document cannot select the other product as a side effect.
        next(iter(self.work["study_sources"].values()))["receipts"].pop()
        self.assertEqual(self.recheck()["status"],"blocked")
        self.assertNotIn("main",m1_integration.sizing(self.work))
        self.assertEqual(self.recheck()["status"],"blocked")

    def test_operator_measurement_requires_same_pin_and_binding(self):
        self.source(measured=True)
        self.assertEqual(self.recheck()["status"],"verified")
        self.report["interfaces"]["main"]["binding"]="replacement"
        self.assertEqual(self.recheck()["status"],"pending")

    def test_missing_or_altered_technical_proof(self):
        self.source()
        self.work.pop("study_sources")
        self.assertEqual(self.recheck()["status"],"blocked")
        self.assertNotIn("main",m1_integration.sizing(self.work))

    def test_expired_manufacturer_snapshot_and_new_requirements(self):
        self.source()
        self.report["design"]["systems"]=dict(components=[dict(part="main",role="controller",v=12)])
        self.assertNotEqual(self.recheck()["status"],"verified")
        self.report["design"].pop("systems")
        with patch.object(m2_research,"freshness",return_value="expired"):
            self.assertEqual(self.recheck()["status"],"blocked")
            self.assertNotIn("main",m1_integration.sizing(self.work))

    def published_study(self,record=None,report=None):
        state=dict(revision=4,purchase=dict(record or self.record,revision=4))
        sheet=m2_purchase.view(self.case.store,state,report or self.report)[1]
        return sheet["items"][0]["study"]

    def test_published_warning_only_applies_to_same_design_receipts_and_choice(self):
        self.source()
        self.report["checks"].pop()
        self.assertEqual(self.recheck()["status"],"blocked")
        self.report["resources"]=dict(fit_rechecks=deepcopy(self.work["fit_rechecks"]))
        self.report["checks"].append(dict(id="filament/0",status="pending",parts=["base"]))
        before=deepcopy(self.report)
        checked=self.published_study()
        self.assertFalse(checked["verified"])
        self.assertIn("本版 STEP 实体、干涉及配合检查完整通过",checked["review"]["gaps"])
        self.assertEqual(before,self.report)
        read=m2_purchase._proof
        def changed_receipt(*args):
            data=read(*args)
            return dict(data,_receipt=["separate-selection","new"]) if data.get("tool")=="market_search" else data
        with patch.object(m2_purchase,"_proof",side_effect=changed_receipt):
            self.assertTrue(self.published_study()["verified"])
        # The live verdict cannot inherit an unrelated draft's old rejection.
        updated=deepcopy(self.report)
        updated["checks"].append(dict(id="overlap|base|main",parts=["main","base"],status="pass"))
        self.assertTrue(self.published_study(report=updated)["verified"])
        for field,value in (("basis","other"),("revision",8),("base_revision",2)):
            altered=deepcopy(self.report)
            altered["resources"]["fit_rechecks"]["part:main"][field]=value
            self.assertTrue(self.published_study(report=altered)["verified"])
        for field,value in (("selected","different"),("version","other")):
            altered=deepcopy(self.report)
            altered["resources"]["fit_rechecks"]["part:main"]["choices"][0][field]=value
            self.assertTrue(self.published_study(report=altered)["verified"])

    def test_ready_draft_sync_cannot_inherit_an_older_design_or_override_expiry(self):
        self.source(second=True)
        self.assertEqual(self.recheck()["status"],"blocked")
        self.work.update(draft=self.report["design"],ready={"id":"trial"},
                         observations=[dict(checks=self.report["checks"],measurements=self.report["measurements"])])
        self.case.state.update(purchase=self.record)
        def current():
            return m2_purchase.view(self.case.store,self.case.state,{})[1]["items"][0]["study"]
        self.assertFalse(current()["verified"])
        self.assertIn("需唯一确定本次改模对应的款式",current()["review"]["gaps"])
        self.work["draft"]["title"]="与上次不同的草稿"
        self.assertTrue(current()["verified"])
        self.work["ready"]=None
        self.assertFalse(current()["verified"])

    def test_published_pass_never_overrides_later_expiry_or_missing_proof(self):
        self.source()
        self.assertEqual(self.recheck()["status"],"verified")
        self.report["resources"]=dict(fit_rechecks=deepcopy(self.work["fit_rechecks"]))
        self.assertTrue(self.published_study()["verified"])
        with patch.object(m2_research,"freshness",return_value="expired"):
            self.assertFalse(self.published_study()["verified"])
        self.assertFalse(self.published_study(dict(self.record,study_sources={}))["verified"])
        self.assertFalse(self.published_study(dict(self.record,receipts=self.record["receipts"][:1]))["verified"])

    def test_product_receipt_must_be_current_same_line_and_exact_selection(self):
        self.source()
        original=deepcopy(self.work)
        for case in ("expired","screen","variant","binding","order","sku","hash"):
            with self.subTest(case):
                self.work.clear()
                self.work.update(deepcopy(original))
                study=self.work["sourcing"]["part:main"]["study"]
                detail=study["choices"][0]["detail"]
                if case=="expired":
                    detail["observed_at"]="2000-01-01T00:00:00+00:00"
                if case=="screen":
                    self.work["tool_history"].pop(0)
                if case=="variant":
                    detail["selected"]="other option"
                if case=="binding":
                    study["binding"]="other_line"
                if case=="order":
                    study["order"]="other_order"
                if case=="sku":
                    detail["version"]="f"*64
                if case=="hash":
                    self.work["tool_history"][1]["result_sha256"]="0"*64
                self.assertEqual(self.recheck()["status"],"pending")
                self.assertNotIn("main",m1_integration.sizing(self.work))
