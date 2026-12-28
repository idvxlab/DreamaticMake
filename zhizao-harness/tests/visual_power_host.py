"""Opt-in visual stress case. Only the current release and order enter the disposable project."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from PIL import Image
from visual_extension_host import bridge, live, m1, m2_purchase, m2_visual_agent
from zhizao import codex_backend, m2_variant_review


def main():
    preflight=sys.argv[1:]==["--preflight"]
    servo=os.environ.get("ZHIZAO_NATIVE_SERVO")=="1"
    kind="SERVO" if servo else "POWER"
    revision,index,part=(31,0,"servo") if servo else (3,3,"usb")
    if not preflight:
        assert sys.argv[1:]==["--retain","--real-model","--native"]
        assert all(os.environ.get(key)=="1" for key in (
            "ZHIZAO_NATIVE_EXTENSION_TEST","ZHIZAO_NATIVE_"+kind,"ZHIZAO_TEST_REAL_VISUAL"))
        assert os.environ.get("ZHIZAO_LIVE_RESEARCH")=="0"
        assert codex_backend.configured_model()=="gpt-6.3-astra"
        assert codex_backend.REASONING_EFFORT=="high" and codex_backend.quota_floor()>=50
    # Never construct a Store, acquire a lock or create a receipt in the source project.
    src=Path(os.environ["ZHIZAO_NATIVE_"+kind+"_SOURCE"]).resolve(strict=True)
    assert src.name==("flipper-1221" if servo else "orange-wave")
    source=src/".m1"/"state.json"
    previous=source.read_bytes()
    fixture=json.loads(Path(__file__).with_name("visual-"+kind.lower()+"-fixture.json").read_bytes())
    query=fixture.pop("query")
    with TemporaryDirectory() as tmp:
        store=m1.Store(Path(tmp)/src.name)
        store.path.write_bytes(previous)
        state=store.read()
        order=state["purchase"]
        assert state["revision"]==order["revision"]==revision and order["items"][index]["part"]==part
        folder=(src/state["active"]).resolve(strict=True)
        assert folder.parent==src/"deliveries" and folder.name.startswith(f"r{revision:03d}-")
        shutil.copytree(folder,store.base/state["active"])
        assert store.verify(state)["ok"]
        active=m1.current(store,state)
        order.update(offline=False,platforms=["JD"])
        store.save(state)
        before=store.path.read_bytes()
        sheet=m2_purchase.view(store,state,active)[1]
        calls=[]
        requirements=["输出电压=5 V","输出电流≥2 A","USB 供电输出接口","USB-A 输出口","过流保护"]
        def decide(request,png):
            assert not preflight
            assert request["query"]==query and set(request["requirements"])==set(requirements)
            # The host may report a conflict count, never target text or coordinates.
            assert not any(v in str(request) for v in [*fixture["options"],"item.jd.com","9V/2A","隐私"])
            if servo and request.get("variant_review"):
                ref=request["servo_reference"]
                assert ref["supply_v"]==5 and abs(ref["conservative_s_per_60"]-.197365)<.00001
                assert abs(ref["sampled_s_per_60"]-.24171)<.00001
                live.log(speed_reference=ref)
            with Image.open(BytesIO(png)) as im:
                assert im.size==(960,600) and im.convert("RGB").getpixel((825,515))==(255,255,255)
                assert im.convert("L").getextrema()[0]<180
            live.log(captured=len(calls)+1)
            decision,metrics=m2_visual_agent.model(request,png)
            assert (metrics["model"],metrics["effort"])==("gpt-6.3-astra","high")
            calls.append(decision["action"])
            live.log(model_step=dict(step=len(calls),action=decision["action"],state=decision["state"],
                                    variant_review=request.get("variant_review"),frame=sha256(png).hexdigest()))
            live.log(inference={k:metrics.get(k) for k in ("model","effort","backend","quota_before","usage")})
            return decision,metrics
        task=m2_visual_agent.VisualTask.from_purchase(store,revision=revision,sheet_id=sheet["id"],part=part,
                    environment="JD",decide=decide,limit=9,retain=True)
        if servo:
            requirements=task.goal["requirements"]
            assert "工作电压=5 V" in requirements and "舵机可控总摆角≥64 °" in requirements,requirements
            assert any("0.1974" in t for t in m2_variant_review.reference(task._fit_context))
        assert task.goal["query"]==query and set(task.goal["requirements"])==set(requirements),task.goal
        meta=dict(project=src.name,revision=revision,line=index+1,part=part,query=query,requirements=task.goal["requirements"],
                  order_source_revision=order["source_revision"],manifest=state["history"][revision-1]["sha256"])
        if preflight:
            hint=m2_variant_review.screen(fixture,"JD",task._fit_context,task.goal["requirements"])
            expected=dict(conflicts=[],alternatives=1,layout_or_control=["servo_speed"]) if servo else dict(
                conflicts=["输出电流≥2 A"],alternatives=1,layout_or_control=[])
            assert hint==expected,hint
            assert source.read_bytes()==previous
            live.log(preflight=meta,hint=hint)
            return
        # Replace only the launcher so the native test can pair its isolated Chrome.
        bridge._launch=lambda port:live.log(port=port)
        review=live.Review(task,timeout=95)
        version=live.extension_review(store,task,review,bridge.serve_extension,retain=True)
        assert source.read_bytes()==previous and store.path.read_bytes()==before
        assert store.verify(store.read())["ok"]
        assert "input_query" in calls and "read_section" in calls and calls.count("click")>=3,calls
        view=m2_purchase.view(store,store.read(),active)[1]
        assert view["id"]==sheet["id"]
        projected=view["items"][index].get("visual_review")
        assert projected and projected["status"]=="candidate" and projected["retained"]
        assert version and projected["version"]==version
        assert all(not r.get("visual_review") for i,r in enumerate(view["items"]) if i!=index)
        assert projected["link"]==fixture["link"]
        assert projected["variant"]==fixture["options"][2] and projected["quotes"]==fixture["sections"][2]["lines"]
        fit=projected["review"]
        assert fit["technical"]["status"]=="unresolved" and fit["status"]=="blocked",fit
        checks={r["key"]:r for r in fit["checks"] if r["hard"]}
        if servo:
            assert checks["position_control"]["quotes"]==["控制方式：位置控制"],checks
            assert "仅有商家声明" in checks["position_control"]["evidence"],checks
            assert all(c["status"]=="unknown" for c in checks.values()),checks
            signal,=[s for item in fit["design_reviews"] if item["area"]=="control"
                     for s in item["signals"] if s["kind"]=="servo_speed"]
            assert signal["comparison"]=="screen_only" and signal["voltage_v"]==5
            assert signal["marked_s_per_60"]==.18 and signal["status"]=="check"
        else:
            assert {"output_voltage","output_current","usb_a_output","overcurrent_protection"}<=checks.keys()
            assert all(row["status"]=="unknown" for row in checks.values()),checks
            assert "5 V 档为 2.0A" in checks["output_current"]["evidence"],checks
        live.log(unchanged=True,source_unchanged=True,public_input=meta,projected=projected)


if __name__=="__main__":
    main()
