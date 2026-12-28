import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]


class MaterialSpecCliTests(unittest.TestCase):
    def test_material_fields_and_unknown_keys_at_the_cli_boundary(self):
        with TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            prefix = [sys.executable, str(ROOT / "tools/zhizao.py"), "--project", str(project), "run", "--spec"]

            def invoke(argument):
                result = subprocess.run(prefix + [argument], capture_output=True, encoding="utf-8",
                                        env={**os.environ,'PYTHONIOENCODING':'utf-8'}, check=False)
                return result.returncode, json.loads(result.stdout)

            spec = {"kind":"linear_axis", "material_requirements":{"slider":{"grade":"Prusament PETG","load_n":5}},
                    "material_options":{"linear_axis_bushings":True}}
            path = Path(tmp) / "materials.json"
            path.write_text(json.dumps(spec), encoding="utf-8-sig")
            code, result = invoke("@" + str(path))
            self.assertEqual(code, 0, result)
            folder = project / result["delivery"]
            manifest = json.loads((folder/"manifest.json").read_text("utf-8"))
            self.assertEqual(manifest["material_requirements"], spec["material_requirements"])
            self.assertEqual(manifest["material_options"], spec["material_options"])
            self.assertTrue((folder/"materials-study/slider-bushing-seat.step").is_file())
            state = project / ".zhizao/state.json"
            original = state.read_bytes()
            for invalid in (["material_options"], {**spec,"material_option":{}}):
                code, result = invoke(json.dumps(invalid))
                self.assertNotEqual(code, 0)
                self.assertEqual(result["status"], "error")
                self.assertEqual(state.read_bytes(), original)
            code, result = invoke(json.dumps({**spec,"material_options":{"linear_axis_bushings":"true"}}))
            self.assertNotEqual(code, 0)
            self.assertEqual(result["status"], "error")
            self.assertEqual(json.loads(state.read_text('utf-8'))['revision'], 1)
