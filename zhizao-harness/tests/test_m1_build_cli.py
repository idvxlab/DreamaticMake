"""Exercise the CLI parser without starting model sessions or opening projects."""
from contextlib import redirect_stderr
import io
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch


CLI = Path(__file__).resolve().parents[1] / "tools" / "zhizao.py"


class BuildLimitCli(unittest.TestCase):
    def invoke(self, *argv):
        with patch.object(sys, "path", sys.path[:]), patch.object(sys, "argv", [str(CLI), *argv]):
            main = runpy.run_path(str(CLI))["main"]
            with patch("zhizao.m1.execute", return_value={}) as execute:
                main()
                return execute.call_args

    def test_ask_resume_and_unconfigured(self):
        call = self.invoke("--project", "sample", "--revision", "2", "--request-id", "abc",
                           "--max-builds", "8", "m1", "ask", "--", "--max-builds 1")
        self.assertEqual(call.args, (Path("sample").resolve(), "ask", "--max-builds 1"))
        self.assertEqual(call.kwargs, {"expected": 2, "request_id": "abc", "max_builds": 8})
        self.assertEqual(self.invoke("--max-builds=1", "m1", "resume").kwargs["max_builds"], 1)
        self.assertIsNone(self.invoke("m1", "ask", "--", "生成模型").kwargs["max_builds"])

    def test_reject_wrong_operation_or_non_integer(self):
        for argv in (("3", "status"), ("2", "m1", "cancel"), ("1.5", "m1", "resume")):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
                self.invoke("--max-builds", *argv)
            self.assertEqual(exc.exception.code, 2)
