from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zhizao import inspections, project
from zhizao.reuse import file_hash


class EstimateTests(unittest.TestCase):
    def test_read_verified_slicing_record_and_compare_material(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            delivery = project.run(root,spec={"kind":"plate"})
            record = project.state(root)
            active = project.current(root,record)
            filename = active["artifacts"]["parts"]["plate"]["stl"]
            sha = active["hashes"][filename]
            cache = root / ".zhizao/slices/sample/print-preflight.json"
            project.write_json(cache,{"stl_sha256":sha,"settings":{"filament_type":"PETG","layer_height":0.2},
                                      "slicing":{"estimates":{"filament_g":8.54,"duration":"46m 44s"}}})
            record["print_inspections"] = {"sample":{"part":"plate","source_sha256":sha,"material":"PETG",
                                          "report":cache.relative_to(root).as_posix(),"report_sha256":file_hash(cache)}}
            project.write_json(root/".zhizao/state.json",record)
            text = "照上次的切片估算，10 克 PETG 够打印两件吗？大约多久？"
            result = project.run(root,text)
            self.assertEqual((result["filament_g"],result["margin_g"]),(17.08,-7.08))
            self.assertEqual(project.state(root),record)
            self.assertEqual(inspections.estimate_print(root,record,active,material="PLA")["status"],"estimate_unavailable")
            (root / delivery["delivery"] / filename).write_bytes(b"altered")
            self.assertEqual(project.run(root,text)["status"],"estimate_unavailable")

    def test_mixed_requests_are_left_to_the_planner(self):
        active = {"artifacts":{"parts":{"ring":{}}}}
        self.assertIsNone(inspections.estimate_intent("照上次的切片结果，修改内径后要多久？", active))
        self.assertIsNone(inspections.estimate_intent("上次切片估算打印十一件要多久？", active))
