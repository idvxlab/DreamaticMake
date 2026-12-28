"""Exercise the same constraints at search, card selection, review and project replay."""
from copy import deepcopy
import json
import unittest

from zhizao import m2_fit as fit, m2_requirements, m2_study, m2_study_vision as vision

URL="https://item.taobao.com/item.htm?id=314"
ITEM=dict(part="driver",name="驱动模块",quantity="1 件",detail="宽度不超过20mm，必须免焊",query="驱动模块",
          specs=[{"basis":"user","value":"免焊"}],specified="")
SELECT="BRD203"
CHOICE={"url":URL,"title":"商家标题不是依据",
        "detail":{"selected":SELECT,"options":[SELECT],"verdict":"candidate","unknown":[],"fields":[],
                  "version":"3"*64,"selection":None}}
MEASURED={"source":"操作者用卡尺实测实物并记录插接结果","kind":"operator","version":"2"*64,
          "facts":{"model":SELECT,"width_mm":19,"solderless":True}}


def context(interface=None):
    return fit.context(ITEM,dict(items=[ITEM],design={},checks=[],requests=["整机高度不超过150mm"],
                                  interfaces={"driver":interface or {}}))


def review(ctx,choice=CHOICE,stage="read"):
    return fit.review({"choices":[deepcopy(choice)],"stage":stage,"revision":2},ctx)


class Fit(unittest.TestCase):
    def test_measured_model_only_cannot_select_between_shared_board_variants(self):
        def selected(label,groups=None):
            c=deepcopy(CHOICE)
            c["detail"].update(selected=label,options=["裸板","带端子"],fields=[
                dict(name="整板型号",value=SELECT,variant=label,source="参数表",quote="型号 "+SELECT)])
            if groups:
                c["detail"].update(options=[label],sku_review=dict(status="confirmed",groups=groups))
            return c
        pinned=dict(MEASURED,binding="pin",facts=dict(MEASURED["facts"],product_url=URL,variant="裸板"))
        for label in ("裸板","带端子"):
            choice=selected(label)
            self.assertFalse(review(context(MEASURED),choice)["verified"])
            self.assertEqual(review(context(pinned),choice)["verified"],label=="裸板")
        multi=selected("版本=裸板 | 排针=未焊",[
            dict(name="版本",options=["裸板","带端子"],selected="裸板"),
            dict(name="排针",options=["未焊","已焊"],selected="未焊")])
        self.assertFalse(review(context(MEASURED),multi)["verified"])
        exact=dict(pinned,facts=dict(pinned["facts"],variant=multi["detail"]["selected"]))
        self.assertTrue(review(context(exact),multi)["verified"])
        single=selected("裸板",[dict(name="版本",options=["裸板"],selected="裸板")])
        single["detail"]["sku_review"]["status"]="single"
        self.assertTrue(review(context(MEASURED),single)["verified"])

    def test_review_is_bound_to_complete_measurement_version_pin_and_selected_choice(self):
        pin=dict(MEASURED,binding="one")
        checked=m2_study.compact(review(context(pin)))
        self.assertTrue(fit.current_review(checked,pin))
        width=checked["choices"][0]["review"]["dimensions"]["width"]
        self.assertEqual((width["version"],width["binding"]),(pin["version"],"one"))
        for other in (None,{},dict(pin,binding="two"),dict(pin,version=pin["version"][:-1]+"4")):
            self.assertFalse(fit.current_review(checked,other))
        for field in ("version","selected"):
            changed=deepcopy(checked)
            changed["choices"][0]["detail"][field]="changed"
            self.assertFalse(fit.current_review(changed,pin))
        checked["review"].pop("interface_basis")
        self.assertFalse(fit.current_review(checked,None))

    def test_previous_scope_rules_require_replay_without_losing_document_identity(self):
        for kind,old in (("confirmed","installed-parts-v3"),("single","installed-parts-v2")):
            selected=deepcopy(CHOICE)
            selected["detail"]["sku_review"]={"status":kind}
            checked=m2_study.compact(review(context(MEASURED),selected))
            key=fit.proof_key(checked)
            self.assertTrue(fit.current_review(checked,MEASURED))
            checked["review"]["choice_basis"]=fit.digest([old,checked.get("order"),key,[SELECT]])
            self.assertFalse(fit.current_review(checked,MEASURED))
            self.assertEqual(key,fit.proof_key(checked))

    def test_query_keeps_one_equivalent_bound_and_omits_assembly_spec(self):
        from zhizao import m2_sourcing
        item=dict(ITEM,specs=[dict(basis="design",value=text) for text in ("整机高度150mm","宽度不超过2cm")])
        public=m2_sourcing.need(item,dict(requests=["找驱动模块"]))
        self.assertEqual(fit.query(public,context()),"驱动模块 宽度不超过2cm")
        self.assertEqual(fit.query(dict(ITEM,query="模块 15V"),{"terms":["5V"]}),"模块 15V 5V")

    def test_discovery_omits_reverse_logic_and_repeated_output_without_merging_rails(self):
        board="控制板 5V供电 3.3V逻辑"
        self.assertEqual(fit.query(dict(ITEM,query=board),dict(terms=["逻辑电平3.3V"])),board)
        self.assertIn("逻辑电平5V",fit.query(dict(ITEM,query=board),dict(terms=["逻辑电平5V"])))
        power="电源 USB-A输出 直流5V"
        ctx=dict(terms=["输出电压5V"],requirements=[dict(hard=True,key="output_voltage")])
        self.assertEqual(fit.query(dict(ITEM,query=power),ctx),power)
        for other in ("电源 直流5V 输入 USB-A输出","电源 USB-A输出 直流15V","电源 输入电压5V"):
            self.assertIn("输出电压5V",fit.query(dict(ITEM,query=other),ctx))

    def test_summary_prioritizes_fit_and_never_borrows_a_different_variant(self):
        c=deepcopy(CHOICE)
        c["detail"]["fields"]=[dict(name=k,value=v,unit=u,variant=variant,source="详情图1")
            for k,v,u,variant in (("板卡名称","电机驱动","",SELECT),("颜色","蓝色","",SELECT),
                                  ("宽度","4","mm","其他款"),("外形尺寸","30*19","mm",SELECT))]
        for expired in (False,True):
            c["detail"]["stale"]=expired
            r=review(context(),c)
            s=r["choices"][0]["review"]["summary"]
            self.assertIn("30 × 19 mm",s)
            self.assertNotIn("宽度 4",s)
            self.assertFalse(r["verified"])
            if expired:
                self.assertIn("上次",s)

    def test_public_query_and_screen_keep_assembly_limits_separate(self):
        ctx=context()
        q=fit.query(ITEM,ctx)
        self.assertIn("20mm",q)
        self.assertNotIn("150",q)
        screen=m2_study.Capture({"revision":2},ITEM,context=ctx,search_query=q)
        event={"stage":"screen","platform":"Taobao","images":[],"cards":[
            {"title":"外壳宽度25mm","url":URL},{"title":"小模块","url":URL+"1"}]}
        payload,_=vision._request(screen.need,event)
        self.assertIn("150",str(payload["need"]["envelope"]))
        self.assertNotIn("150",str(payload["need"]["constraints"]))
        screen.accept(event,dict(choices=[dict(index=i,reason="可比较") for i in (0,1)],rejected=[]))
        self.assertEqual([c["url"] for c in screen.result["choices"]],[URL+"1"])
        self.assertIn("20",screen.result["rejected"][0]["reason"])
        self.assertEqual(screen.result["search_query"],q)
        self.assertEqual(screen.accept(dict(stage="variant",options=["模块宽度25mm"]),dict(index=0,reason="略")),-1)

    def test_exact_measurement_and_versioned_source_are_required(self):
        self.assertTrue(review(context(MEASURED))["verified"])
        for patch_ in (dict(source="商品页"),dict(source="未实测"),dict(source="unmeasured"),dict(version=""),
                       dict(facts=dict(MEASURED["facts"],product_url=URL+"1")),
                       dict(facts=dict(MEASURED["facts"],model="BRD2")),
                       dict(facts=dict(MEASURED["facts"],solderless="未知"))):
            self.assertFalse(review(context({**MEASURED,**patch_}))["verified"])
        self.assertFalse(review(context(MEASURED),stage="historical")["verified"])
        c=deepcopy(CHOICE)
        c["detail"]["stale"]=True
        self.assertFalse(review(context(MEASURED),c)["verified"])
        ctx=context(MEASURED)
        ctx["has_design"]=True
        self.assertFalse(review(ctx)["verified"])
        ctx["part_present"]=True
        ctx["failed_checks"]=["干涉"]
        self.assertFalse(review(ctx)["verified"])
        ctx["failed_checks"]=[]
        self.assertTrue(review(ctx)["verified"])

    def test_seller_can_warn_about_mismatch_never_verify_compatibility(self):
        c=deepcopy(CHOICE)
        f={"name":"宽度","value":"2.1","unit":"cm","variant":SELECT,"source":"参数表第2行"}
        c["detail"]["fields"]=[f]
        r=review(context(),c)
        self.assertEqual(r["review"]["status"],"mismatch")
        self.assertTrue(fit.needs_alternative([c],context()))
        self.assertFalse(r["verified"])
        f["variant"]="另一款"
        self.assertEqual(review(context(),c)["review"]["status"],"blocked")
        f.update(variant=SELECT,value="1.9")
        self.assertFalse(review(context(),c)["verified"])
        self.assertTrue(review(context(MEASURED),c)["verified"])
        f.update(value="1.8")
        self.assertFalse(review(context(MEASURED),c)["verified"])

    def test_followup_bound_to_same_sku_new_images_and_nonconflicting_values(self):
        capture=m2_study.Capture({"revision":2},ITEM,context=context())
        event=dict(stage="detail",title="板卡",url=URL,options=[SELECT],selected=SELECT,parameters=[],
                   images=[dict(index=i,width=80,height=80,png=str(i)) for i in range(4)])
        row=dict(name="宽度",value="20",unit="mm",source="详情图1",variant=SELECT,quote="宽度20mm")
        decision=dict(verdict="unknown",reason="缺参数",fields=[row],unknown=["接口"],impact=[])
        self.assertEqual(capture.accept(event,decision),0)
        extra=dict(event,stage="supplement",images=[dict(index=0,width=80,height=80,png="fresh")])
        for bad in (dict(extra,selected="另一款"),dict(extra,url=URL+"1"),dict(extra,images=event["images"])):
            self.assertFalse(capture.can_supplement(bad))
        self.assertTrue(capture.can_supplement(extra))
        second=dict(row,name="长度",value="30",quote="长度30mm")
        capture.accept(extra,dict(decision,fields=[dict(row,value="25",quote="宽度25mm"),second]))
        self.assertFalse(capture.can_supplement(extra))
        d=capture.result["detail"]
        self.assertEqual(d["fields"],[dict(second,source="详情图5")])
        self.assertEqual(len(d["images"]),5)
        self.assertIn("冲突",d["unknown"][0])
        self.assertNotIn("fresh",json.dumps(d))

    def test_power_path_alone_cannot_prove_load_capacity(self):
        def run(detail,**facts):
            item=dict(ITEM,specs=[],detail=detail)
            ctx=fit.context(item,dict(items=[item],design={},checks=[],requests=[],
                interfaces={"driver":dict(MEASURED,facts=dict(model=SELECT,power_path=True,**facts))}))
            return review(ctx)
        self.assertFalse(run("需要供电通路")["verified"])
        self.assertFalse(run("需要供电通路，输出电流至少1A",input_current_a=2)["verified"])
        self.assertTrue(run("需要供电通路，输出电流至少1A",output_current_ma=1200)["verified"])

    def test_voltage_role_and_inequality_boundaries(self):
        def check(op,value,unit="mm"):
            return fit._compare(dict(kind="limit",unit="mm",op=op,value=20),dict(value=value,unit=unit))
        self.assertFalse(check("<",20))
        self.assertTrue(check("<=",2,"cm"))
        self.assertFalse(check(">",20))
        self.assertTrue(check(">=",2,"cm"))
        self.assertIsNone(check(">=",200,"V"))
        self.assertNotEqual(m2_requirements.normalize_name("输入电压"),m2_requirements.normalize_name("输出电压"))
