import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cadquery as cq
from zhizao import materials as m


class MaterialTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out=Path(tmp.name)
        self.manifest=dict(kind="recipe",bom=[
            dict(id="p",name="支承件",action="print",qty=1,spec="按尺寸试装"),
            dict(id="n",name="M3 螺母",action="buy",qty=4,spec="配套"),
            dict(id="f",name="风扇",action="buy",qty=1,spec="5 V"),
            dict(id="s",name="托板",action="stock",qty=1,spec="按图加工")],
            artifacts={"parts":{"p":{"stl":"p.stl"}}})

    def generate(self):
        artifacts=m.write_materials(self.manifest,self.out)
        return json.loads((self.out/artifacts["materials_data"]).read_text("utf-8"))

    def test_material_grades_and_hdt_do_not_certify_a_load_or_service_temperature(self):
        self.manifest["material_requirements"]={"p":dict(grade="Prusament PETG",max_service_temp_c=75,load_n=20,cycles=400)}
        report=self.generate()
        self.assertEqual([a["route"] for a in report["items"]],["fff","standard_part","purchase","stock"])
        sel=report["items"][0]["selection"]
        self.assertEqual(sel["evidence"],"Prusament PETG v1.1")
        self.assertIsNone(report["grade_evidence"]["continuous_service_c"])
        self.assertTrue(any(f["state"]=="需要热验证" and "68" in f["detail"] for f in sel["findings"]))
        self.assertTrue(any(f["state"]=="需要实测" and "20 N" in f["detail"] for f in sel["findings"]))
        self.manifest["material_requirements"]["p"].update(grade="Prusament PETG V0",tds_url="https://example.com/candidate.pdf")
        self.assertIsNone(self.generate()["grade_evidence"])
        self.manifest["material_requirements"]["p"].update(grade="Prusament PETG")
        self.assertIsNone(self.generate()["grade_evidence"])

    def test_slice_digest_and_reference_default(self):
        (self.out/"p.stl").write_bytes(b"fixture-body")
        sha=hashlib.sha256(b"fixture-body").hexdigest()
        self.manifest["slice_evidence"]={"p":dict(source_stl="p.stl",stl_sha256=sha,settings={"filament_type":"PLA"},
                                                 slicing={"estimates":{"filament_g":4.7}})}
        self.assertEqual(self.generate()["items"][0]["selection"]["grade"],"PLA")
        self.manifest["slice_evidence"]["p"]["stl_sha256"]="0"*64
        self.assertIsNone(self.generate()["items"][0]["selection"]["slice"])
        self.manifest["kind"]="reference_printer"
        self.assertEqual(self.generate()["items"][0]["selection"]["grade"],"ABS / ASA")
        self.manifest["material_requirements"]={"absent":{"grade":"PETG"}}
        with self.assertRaises(ValueError):
            self.generate()

    def test_match_saved_profiles_by_both_grade_and_stl_without_reslicing(self):
        from zhizao import printability,project
        from zhizao.reuse import file_hash
        project.run(self.out,spec={"kind":"plate"})
        state=project.state(self.out)
        old=project.current(self.out,state)
        part,files=next(iter(old["artifacts"]["parts"].items()))
        stl=files["stl"]
        sha=old["hashes"][stl]
        receipts={}
        # This order reproduced the bug: the latest material used to replace the earlier material.
        for name,g,t in [("PETG",8.54,240),("PLA",8.34,210)]:
            path=self.out/".zhizao/slices"/name/"print-preflight.json"
            path.parent.mkdir(parents=True)
            data=dict(source_stl=Path(stl).name,stl_sha256=sha,settings=dict(filament_type=name,temperature=t),
                      slicing={"estimates":{"filament_g":g}})
            project.write_json(path,data)
            receipts[name]=dict(part=part,source_sha256=sha,material=name,report=path.relative_to(self.out).as_posix(),
                                report_sha256=file_hash(path))
        state['print_inspections']=receipts
        project.write_json(self.out/".zhizao/state.json",state)
        def select(grade):
            release=project.run(self.out,spec={"kind":"plate","material_requirements":{part:{"grade":grade}}})
            data= json.loads((self.out/release['delivery']/"materials.json").read_text('utf-8'))
            return next(r for r in data["items"] if r["id"]==part)["selection"]
        with patch.object(printability,"preflight_stl",side_effect=AssertionError("已保存的报告应只读")):
            self.assertEqual(select("Prusament PETG")["slice"]["estimates"]["filament_g"],8.54)
            self.assertEqual(select("PLA")["slice"]["settings"]["temperature"],210)
            unknown=select("Unknown PETG-CF")
            self.assertIsNone(unknown["slice"])
            self.assertTrue(any(x['subject']=='切片依据' and x['state']=='未匹配' for x in unknown['findings']))
            state=project.state(self.out)
            state['print_inspections']['PETG']['source_sha256']='0'*64
            project.write_json(self.out/".zhizao/state.json",state)
            self.assertIsNone(select("Prusament PETG")["slice"])

    def test_actual_bushing_study_preserves_baseline_and_adds_four_standard_parts(self):
        from zhizao.cad import build
        self.manifest=build("linear_axis",{},self.out)
        raw=(self.out/"base.step").read_bytes()
        baseline=self.generate()
        self.assertNotIn("study_parts",baseline["wear_option"])
        self.manifest["material_options"]={"linear_axis_bushings":True}
        study=self.generate()["wear_option"]
        self.assertEqual(study["procurement"]["add"],[{"model":"GSM-0405-04","qty":4}])
        self.assertEqual((self.out/"base.step").read_bytes(),raw)
        for piece in study["study_parts"]:
            old=cq.importers.importStep(str(self.out/(piece["part"]+".step"))).val()
            new=cq.importers.importStep(str(self.out/piece["file"])).val()
            self.assertEqual(len(new.Solids()),1)
            self.assertTrue(new.isValid())
            self.assertAlmostEqual(old.Volume()-new.Volume(),68.4239,places=3)

    def test_print_inventory_when_required_grade_changes(self):
        from zhizao import project
        def change(requirements,owned=None):
            project.run(self.out,spec={"kind":"plate","material_requirements":requirements,"owned":owned or []})
            s=project.state(self.out)
            return project.current(self.out,s)["bom"][0],self.out/s["delivery"]
        row,first=change({'*':{'grade':'PLA'}},[{'item':'plate','qty':1}])
        original=(first/'manifest.json').read_bytes()
        with patch.object(project,'build',side_effect=AssertionError('无需重建 CAD')):
            row,_=change({'plate':{'load_n':5}})
            self.assertEqual(row['owned_qty'],1)
            row,edition=change({'plate':{'grade':'PETG'}})
            self.assertEqual((row['owned_qty'],row['remaining_qty']),(0,1))
            self.assertEqual(row['material_stock_review'],dict(revision=2,grade='PLA',qty=1,required_grade='PETG'))
            self.assertIn('按本版牌号登记或重印',(edition/'index.html').read_text('utf-8'))
            pending,_=change({'plate':{'load_n':8}})
            self.assertEqual(pending['material_stock_review'],row['material_stock_review'])
            row,_=change({'plate':{'grade':'Prusament PETG'}},[{'item':'四孔安装板','qty':1}])
            self.assertNotIn('material_stock_review',row)
            self.assertEqual((row['owned_qty'],row['remaining_qty']),(1,0))
        self.assertEqual((first/'manifest.json').read_bytes(),original)

    def test_project_revision_reuses_published_geometry_and_optional_study(self):
        from zhizao import project
        first=project.run(self.out,spec={"kind":"linear_axis"})
        folder=self.out/first["delivery"]
        baseline=(folder/"base.step").read_bytes()
        with patch.object(project,"build",side_effect=AssertionError("不应重建基线")), patch.object(
                project,"tool_signature",return_value="newer-geometry-program"):
            req=project.run(self.out,"材料评估：滑块，牌号 Prusament PETG，最高环境温度60℃，载荷5N。")
            self.assertTrue(req["metrics"]["cad_reused"])
            opt=project.run(self.out,"生成滑台衬套研究")
            self.assertEqual((self.out/opt["delivery"]/"base.step").read_bytes(),baseline)
            with patch.object(m,"_machine_study",side_effect=AssertionError("不应重算研究件")):
                update=project.run(self.out,"材料评估：滑块，载荷6N。")
                self.assertTrue(update["metrics"]["material_study_reused"])
                repeat=project.run(self.out,"材料评估：滑块，载荷6N。")
                self.assertEqual(repeat["status"],"delivery_reused")
            disabled=project.run(self.out,"取消衬套研究")
            active=project.current(self.out,project.state(self.out))
            self.assertEqual(active["material_requirements"]["slider"]["max_ambient_temp_c"],60)
            self.assertEqual(active["material_requirements"]["slider"]["load_n"],6)
            self.assertFalse((self.out/disabled["delivery"]/"materials-study").exists())
            self.assertNotIn("igus GSM-0405-04",[p.get("model") for p in active["bom"]])
        self.assertEqual(project.verify(self.out)["status"],"verified")

    def test_recipe_material_envelope_does_not_enter_cad_params(self):
        from zhizao import project
        recipe={"name":"材料试片","parts":[dict(id="a",name="片",mode="print",shape="box",size=[10,10,3],offset=[0,0,0],spec="样片")],
                "steps":[dict(title="打印",instruction="贴床成形",parts=["a"])],
                "material_requirements":{"a":{"grade":"Prusament PETG","max_service_temp_c":60}}}
        result=project.run(self.out,spec={"kind":"recipe","recipe":recipe})
        self.assertNotIn("material_requirements",result["params"])
        active=project.current(self.out,project.state(self.out))
        self.assertEqual(active["material_requirements"],recipe["material_requirements"])
        self.assertIn("materials.md",(self.out/result["delivery"]/"index.html").read_text("utf-8"))
        # A replaced part must drop its requirements before fingerprinting the new release.
        replacement={**recipe,"parts":[{**recipe["parts"][0],"id":"b"}],
                     "steps":[{**recipe["steps"][0],"parts":["b"]}]}
        del replacement["material_requirements"]
        project.run(self.out,spec={"kind":"recipe","recipe":replacement})
        repeat=project.run(self.out,spec={"kind":"recipe","recipe":replacement})
        self.assertEqual(repeat["status"],"delivery_reused")
        self.assertFalse(project.current(self.out,project.state(self.out))["material_requirements"])
