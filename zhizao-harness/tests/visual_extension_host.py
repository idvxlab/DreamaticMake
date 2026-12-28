"""Temporary purchase. The optional model sees only the isolated fixture."""
import importlib.util
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import time

from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"tools")]
from zhizao import m1,m2_purchase,m2_visual_agent
import visual_loopback as bridge

spec=importlib.util.spec_from_file_location("visual_review",ROOT/"tools"/"visual-review.py")
live=importlib.util.module_from_spec(spec)
spec.loader.exec_module(live)


def main():
    retain="--retain" in sys.argv
    rejected="--reject" in sys.argv
    premature="--premature" in sys.argv
    cross="--cross-item" in sys.argv
    variant_url="--variant-url" in sys.argv
    unloaded="--unloaded" in sys.argv
    delisted="--delisted" in sys.argv or unloaded
    skip_feedback="unloaded_feedback" if unloaded else "unavailable_feedback"
    use_model="--real-model" in sys.argv
    native="--native" in sys.argv
    slow="--slow" in sys.argv
    single=sys.argv[sys.argv.index("--single")+1] if "--single" in sys.argv else None
    distant="--distant" in sys.argv
    groups="--groups" in sys.argv
    grid=single=="grid"
    compare_grid="--compare-grid" in sys.argv
    if compare_grid:
        assert grid and native and retain
    if grid:
        assert not any((distant,groups))
    if distant:
        assert single
    if single:
        assert single in ("model","selected","grid") and native and retain
        assert not any((rejected,premature,cross,variant_url,delisted,slow))
    if delisted and (not native or not retain or rejected or cross or variant_url or premature):
        raise ValueError("Delisted items use a separate native, isolated two-card fixture")
    if variant_url and (not retain or rejected or premature or cross or use_model):
        raise ValueError("SKU navigation is an isolated deterministic check")
    if cross and (not retain or rejected or not premature):
        raise ValueError("Cross-item checks use the offline purchase fixture")
    if use_model and (not retain or rejected):
        raise ValueError("Real decisions are limited to the positive retention test")
    with TemporaryDirectory() as tmp:
        store=m1.Store(Path(tmp)/"actuator")
        state=store.read()
        item=dict(name="微型电机",query="微型电机 12V",part="motor",quantity="1 件",detail="待确认",
                  specified="",urls=[],specs=[dict(value="12V供电",basis="user")])
        state["purchase"]=dict(revision=0,source_revision=0,platforms=["JD"],batch="a"*32,
                               entry=0,items=[item],receipts=[],notes=[])
        store.save(state)
        original=store.path.read_bytes()
        initial=m2_purchase.view(store,store.read(),{})[1]
        sheet=initial["id"]
        plan=[("input_query",110,108),("click",345,108),("click",133,110)]
        if premature:
            plan.append(("read_section",0,0))
        plan.extend([] if single else [("click",136,211)] if delisted else
                    [("back",0,0),("click",136,211)] if cross else [("click",135,111)])
        if variant_url or distant:
            plan.append(("scroll_down",0,0))
        plan.append(("read_section",0,0))
        if compare_grid:
            plan.extend([("back",0,0),("click",136,211),("read_section",0,0)])
        actions=iter(plan)
        calls=[]
        screen_hashes=[]
        def decide(request,png):
            screen_hashes.append(sha256(png).digest())
            assert request["query"]=="微型电机 12V" and "工作电压=12 V" in request["requirements"]
            assert not any(text in str(request) for text in ["item.jd.com","原文","24V","36V","产品尺寸","隐私"])
            with Image.open(BytesIO(png)) as im:
                assert im.size==(960,900 if groups else 600) and im.convert("RGB").getpixel((825,515))==(255,255,255)
                if native:
                    # A uniformly blank frame must not pass as successful capture.
                    assert im.convert("L").getextrema()[0]<180
            if native:
                live.log(captured=len(calls)+1)
            if single and not compare_grid:
                assert "AX-501" not in str(request)
                assert bool(request.get("single_section"))==bool(request.get("section_read"))
            if grid:
                assert not any(v in str(request) for v in ("2312","876543210111","试验样品","定位精度","额定功率"))
                assert bool(request.get("grid_excerpt"))==bool(request.get("single_section"))
                if not compare_grid:
                    assert bool(request.get("grid_excerpt"))==bool(request.get("section_read"))
            if compare_grid:
                info=request.get("excerpt_feedback")
                if info:
                    assert not request.get("single_section") and not request.get("grid_excerpt")
                    if info["on_saved_page"]:
                        assert not request.get("section_read") and "prior_click" not in info
                    live.log(excerpt_view=dict(on_saved_page=info["on_saved_page"],prior="prior_click" in info))
                if not use_model:
                    step=len(calls)+1
                    assert bool(request.get("grid_excerpt"))==(step==4)
                    assert bool(request.get("section_read"))==(step in (4,7))
                    assert bool(info)==(step>4)
                    if info:
                        assert info["on_saved_page"]==(step==5)
                        same=screen_hashes[-1]==screen_hashes[2]
                        assert info.get("prior_click")==({"x":133,"y":110} if same else None)
                        if step==6:
                            live.log(identical_list_on_return=same)
            if slow and not calls:
                time.sleep(45)
            if use_model:
                decision,metrics=m2_visual_agent.model(request,png)
                calls.append(decision["action"])
                live.log(model_step=dict(step=len(calls),action=decision["action"],
                                         skipped=(request.get(skip_feedback) or {}).get("count",0),
                                         conflicts=(request.get("variant_review") or {}).get("conflicts",[]),
                                         reviewed=bool(request.get("selection_feedback"))))
                live.log(inference=dict(model=metrics.get("model"),effort=metrics.get("effort"),
                                        usage=metrics.get("usage"),backend=metrics.get("backend")))
                return decision,metrics
            action,x,y=next(actions)
            wrong=bool(premature and len(calls)==3)
            if cross and len(calls)>=4:
                feedback=request["selection_feedback"]
                assert feedback["count"]==1 and feedback["conflicts"]==["工作电压=12 V"]
                if len(calls)==5:
                    assert "same_section" not in feedback and "same_product" not in feedback
                    # A returned list can differ in link style or rasterization.
                    # Only identical public pixels permit a prior click hint.
                    same=screen_hashes[-1]==screen_hashes[2]
                    live.log(identical_list_on_return=same)
                    if same:
                        assert feedback["prior_clicks_on_identical_frame"]==[dict(x=133,y=110)]
                    else:
                        assert "prior_clicks_on_identical_frame" not in feedback
                else:
                    assert feedback["same_section"]==feedback["same_product"]==(len(calls)==4)
                    assert "prior_clicks_on_identical_frame" not in feedback
            if delisted and len(calls)==3:
                assert request[skip_feedback]["count"]==1
                assert request["previous"][-1]["result"]==("detail_not_loaded" if unloaded else "item_unavailable")
            elif not single and (len(calls)==3 or premature and len(calls)==4):
                assert request["variant_review"]==dict(conflicts=["工作电压=12 V"],alternatives=0 if cross else 1,layout_or_control=[])
                if premature and len(calls)==4:
                    assert request["previous"][-1]["result"]==("reconsider_product" if cross else "reconsider_variant")
            else:
                assert "variant_review" not in request
            if not calls:
                time.sleep(.33)  # exercise long-poll without resending the frame
            calls.append(action)
            if (variant_url or distant) and action=="scroll_down":
                assert not request.get("section_read")
            if action=="read_section":
                assert request["section_read"]
            heading="商品详情" if request.get("grid_excerpt") else "AX-501" if single and not grid else "12V"
            return dict(action=action,state="ready",x=x,y=y,quotes=[],
                        variant="24V" if wrong else heading if action=="read_section" else ""),{}
        task=m2_visual_agent.VisualTask.from_purchase(store,revision=0,sheet_id=sheet,part="motor",
                                                       environment="JD",decide=decide,
                                                       limit=12 if compare_grid else 9 if use_model or cross else 6,retain=retain)
        # Only the test boundary substitutes the dedicated-window launcher.
        bridge._launch=lambda port:print(json.dumps(dict(port=port)),flush=True)
        review=live.Review(task,timeout=95 if native else 18)
        version=live.extension_review(store,task,review,bridge.serve_extension,retain=retain)
        assert store.path.read_bytes()==original
        if use_model:
            assert "input_query" in calls and "read_section" in calls and calls.count("click")>=(2 if single else 3),calls
        else:
            assert calls==[step[0] for step in plan],calls
        view=m2_purchase.view(store,store.read(),{})[1]
        assert view["id"]==sheet
        projected=view["items"][0].get("visual_review")
        if compare_grid:
            from zhizao import m2_visual_receipt
            row=view["items"][0]
            excerpt=row["visual_excerpt"]
            assert task._grid_step and review.serial==len(calls)==task.budget_used
            assert projected and projected["status"]=="candidate" and projected["retained"]
            assert projected["version"]==version and excerpt["version"]!=version
            assert excerpt["status"]=="excerpt" and "review" not in excerpt
            assert excerpt["quotes"]==["额定电流：1A","额定功率：1 W"]
            assert projected["quotes"]==["工作电压：12V","产品尺寸：20*30*40mm"]
            assert {projected["link"],excerpt["link"]}=={"https://item.jd.com/2312.html","https://item.jd.com/2512.html"}
            assert not projected.get("excluded") and not store.read()["purchase"]["receipts"]
            for current,is_excerpt in [(excerpt,True),(projected,False)]:
                saved=json.loads(m2_visual_receipt._receipt(store,0,excerpt=is_excerpt))
                claims,_=m2_visual_receipt._claims(saved,excerpt=is_excerpt)
                assert saved["version"]==current["version"] and saved["target"]==task._visual_target
                assert all(current[k]==v for k,v in claims.items())
            assert store.path.read_bytes()==original
            print(json.dumps(dict(unchanged=True,serial=review.serial,grid_step=task._grid_step,
                                  projected=projected,excerpt=excerpt)),flush=True)
            return
        if grid:
            from zhizao import m2_order,m2_visual_receipt
            row=view["items"][0]
            excerpt=row["visual_excerpt"]
            assert {k:v for k,v in row.items() if k!="visual_excerpt"}==initial["items"][0]
            assert "visual_review" not in row and "review" not in excerpt and version
            assert excerpt["status"]=="excerpt" and excerpt["variant"]=="默认" and excerpt["heading"]=="商品详情"
            assert excerpt["quotes"]==["额定电流：1A","额定功率：1 W"]
            folder=store.meta/"visual-candidates"
            saved=json.loads((folder/"1.excerpt.json").read_bytes())
            table=saved["table"]
            assert table["single"]=="grid" and table["item_number"]=="2312"
            assert table["link"]==excerpt["link"]=="https://item.jd.com/2312.html"
            assert table["selected"]=="默认" and table["options"]==["默认"]
            assert table["sections"]==[dict(heading="商品详情",lines=excerpt["quotes"])]
            assert not (folder/"1.json").exists() and not (folder/"1.catalog.json").exists()
            current=store.read()
            order=current["purchase"]
            assert not order["receipts"] and order==state["purchase"]
            work=dict(order_id=m2_order.identity(order),revision=0,source_items=order["items"])
            assert not m2_visual_receipt.guidance(store,current,{},work)
            order["items"][0]["quantity"]="3 件"
            assert "visual_excerpt" not in m2_purchase.view(store,current,{})[1]["items"][0]
            assert store.path.read_bytes()==original
            print(json.dumps(dict(unchanged=True,projected=None,excerpt=excerpt)),flush=True)
            return
        if retain and not rejected:
            assert projected and projected["status"]=="candidate" and projected["retained"]
            assert projected["version"]==version
            # The single-SKU fixture includes an exact model, but external
            # documents are disabled. The other fixtures lack that identity.
            technical=projected["review"]["technical"]
            assert technical["status"]==("restricted" if single else "unresolved"),technical
            if single:
                saved=json.loads((store.meta/"visual-candidates/1.json").read_bytes())
                assert saved["table"]["single"]==single
                assert projected["variant"]==projected["heading"]=="AX-501"
                assert projected["review"]["status"]=="blocked" and not state["purchase"]["receipts"]
            if variant_url:
                assert projected["link"]=="https://item.jd.com/6512.html"
                assert "2312.html" not in str(projected)
            if cross:
                assert projected["excluded"]==[dict(conflicts=["工作电压=12 V"],different_product=True)]
                assert projected["link"]=="https://item.jd.com/2512.html"
                assert "2312.html" not in str(projected)
            # Changing the order invalidates the projected merchant record,
            # even if the CAD revision, query and part ID are unchanged.
            changed=store.read()
            changed["purchase"]["items"][0]["quantity"]="3 件"
            assert "visual_review" not in m2_purchase.view(store,changed,{})[1]["items"][0]
        else:
            assert projected is None
            assert not version
            assert not (store.meta/"visual-candidates/1.catalog.json").exists()
        assert store.path.read_bytes()==original
        print(json.dumps(dict(unchanged=True,projected=projected)),flush=True)


if __name__=="__main__":
    main()
