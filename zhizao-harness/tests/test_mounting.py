import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zhizao.recipe import build_recipe, normalize_recipe


def assembly():
    def plate(key, at, size):
        return {"id":key, "name":key, "shape":"box", "size":size, "mode":"print", "spec":"孔位试板",
                "holes":[{"id":name,"axis":"z","at":[x,at[1]],"diameter":3.4}
                         for name,x in zip(("left","right"),(at[0],at[0]+20))]}
    lower = {**plate("base",[12,9],[52,30,4]), "offset":[25,41,7]}
    upper = {**plate("board",[3,5],[32,18,2]), "parent":"base", "mount":{"face":"top","gap":6,"pin_diameter":3,
             "pairs":[{"parent_hole":k,"child_hole":k} for k in ("left","right")]}}
    return {"name":"双孔叠板","parts":[upper,lower],
            "steps":[{"title":"放底座","instruction":"打印底座","parts":["base"]},
                     {"title":"装上板","instruction":"对准左右孔","parts":["board"]}]}


class MountingTests(unittest.TestCase):
    def test_named_hardware_is_linked_without_guessing_ambiguous_bolts(self):
        spec = assembly()
        spec["materials"] = [{"id":"spacer","name":"6 mm 隔套","qty":2,"spec":"现有"}]
        spec["steps"][-1]["instruction"] = "先套上隔套，再把上板落到孔位。"
        self.assertIn("spacer",normalize_recipe(spec)["steps"][-1]["parts"])
        spec["materials"].append({"id":"long_spacer","name":"12 mm 隔套","qty":1,"spec":"现有"})
        with self.assertRaisesRegex(ValueError,"未引用"):
            normalize_recipe(spec)
    def test_plate_follows_named_holes_and_faces(self):
        from zhizao.recipe import _poses
        spec = assembly()
        upper, lower = spec["parts"]
        with TemporaryDirectory() as tmp:
            result = build_recipe(spec,Path(tmp))
            rows = json.loads((Path(tmp) / result["artifacts"]["mounts"]).read_text("utf-8"))
            self.assertEqual(rows[0]["assembly_origin_mm"],[34,45,17])
            self.assertEqual(rows[0]["offset_mm"],[9,4,10])
            self.assertEqual([p["axis_error_mm"] for p in rows[0]["pairs"]],[0,0])
        for hole in lower["holes"]:
            hole["at"][0] += 3
        upper["mount"]["face"] = "bottom"
        self.assertEqual(_poses(normalize_recipe(spec)["parts"])["board"][0],(37,45,-1))

    def test_conflict_is_not_hidden_by_independent_numeric_offsets(self):
        spec = assembly()
        upper, lower = spec["parts"]
        lower["holes"][1]["at"][0] += 2
        with self.assertRaisesRegex(ValueError,"错开 2 mm"):
            normalize_recipe(spec)
        lower["holes"][1]["at"][0] -= 2
        upper["mount"]["pin_diameter"] = 4
        with self.assertRaisesRegex(ValueError,"超过"):
            normalize_recipe(spec)
        upper["offset"] = [0,0,0]
        with self.assertRaisesRegex(ValueError,"一项"):
            normalize_recipe(spec)

    def test_existing_board_survives_pose_change_with_a_fit_check(self):
        from zhizao import project
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            spec = assembly()
            board, base = spec["parts"]
            board["mode"] = "buy"
            project.run(root,spec={"kind":"recipe","recipe":spec,"owned":[{"item":"board","qty":1}]})
            for hole in base["holes"]:
                hole["at"][0] += 3
            board["spec"] = "用户已有的板，安装时右移"
            revised = project.run(root,spec={"kind":"recipe","recipe":spec})
            shopping = project.assistance(root,project.state(root),"shopping")
            self.assertEqual(1,revised["inventory"]["board"])
            self.assertFalse(shopping["items"])
            self.assertTrue(any("已有 1 件" in s for s in shopping["to_confirm"]))
            # A real change of the purchased board's holes needs a new fit and inventory decision.
            board["holes"][0]["diameter"] = 3.1
            edited = project.run(root,spec={"kind":"recipe","recipe":spec})
            self.assertEqual(0,edited["inventory"].get("board",0))
