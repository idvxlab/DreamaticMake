import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import project, receipts


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.work = self.folder/".zhizao"
        self.first = {"kind":"plate","params":{"thickness":3}}
        self.second = {"kind":"plate","params":{"thickness":4}}

    def run_spec(self, spec, key, rev=None):
        return project.run(self.folder,spec=spec,request_id=key,expected_revision=rev)

    def test_replay_after_new_revision_and_conflicting_bytes(self):
        a = self.run_spec(self.first,"session-1",0)
        self.run_spec(self.second,"session-2",1)
        self.assertEqual(a,self.run_spec(self.first,"session-1",0))
        with self.assertRaises(receipts.RequestConflict):
            self.run_spec(self.second,"session-1",0)
        with self.assertRaises(receipts.RequestConflict):
            self.run_spec(self.first,"session-1",1)
        self.assertEqual(2,project.state(self.folder)["revision"])
        self.assertEqual(2,len((self.work/"events.jsonl").read_text(encoding="utf-8").splitlines()))

    def test_known_failure_has_stable_receipt(self):
        with self.assertRaises(ValueError) as first:
            self.run_spec({"kind":"plate","params":{"width":1}},"bad-size")
        with self.assertRaises(ValueError) as second:
            self.run_spec({"kind":"plate","params":{"width":1}},"bad-size")
        self.assertEqual(str(first.exception),str(second.exception))
        self.assertEqual(1,len((self.work/"events.jsonl").read_text(encoding="utf-8").splitlines()))

    def test_uncertain_inflight_never_replays_unpublished_artifact(self):
        write = project.write_json
        def interrupt(path, data):
            if path==self.work/"state.json" and data.get("revision")==1 and receipts.local_state(self.folder) is not None:
                raise SystemExit("simulated worker loss before preparing response")
            return write(path,data)
        with patch.object(project,"write_json",interrupt), self.assertRaises(SystemExit):
            self.run_spec(self.first,"interrupted")
        with self.assertRaises(receipts.RequestInterrupted):
            self.run_spec(self.first,"interrupted")
        self.assertEqual(0,project.state(self.folder)["revision"])
        self.assertEqual([],list((self.folder/"deliveries").iterdir()))
        self.assertEqual(1,len(list((self.work/"interrupted").glob("*/*/manifest.json"))))
        self.assertEqual(1,self.run_spec(self.first,"new-explicit-key")["revision"])

    def test_recover_each_publication_boundary_before_later_writer(self):
        for boundary in ("prepared","state","event","receipt"):
            with self.subTest(boundary=boundary),TemporaryDirectory() as folder:
                root=Path(folder)
                work=root/".zhizao"
                put=project.write_json
                events=receipts._restore_events
                def write(path,data):
                    put(path,data)
                    should_crash = (
                        (boundary=="prepared" and path==work/"request-journal.json" and data.get("phase")=="prepared") or
                        (boundary=="state" and path==work/"state.json" and receipts.local_state(root) is None) or
                        (boundary=="receipt" and path.parent==work/"requests" and data.get("phase")=="complete")
                    )
                    if should_crash:
                        raise SystemExit("simulated process loss after durable write")
                def append(path,key,value):
                    events(path,key,value)
                    if boundary=="event":
                        raise SystemExit("simulated process loss after event")
                with patch.object(project,"write_json",write),patch.object(receipts,"_restore_events",append),self.assertRaises(SystemExit):
                    project.run(root,spec=self.first,request_id="old",expected_revision=0)
                # Even a different, unkeyed writer completes the old journal first.
                self.assertEqual(2,project.run(root,spec=self.second,expected_revision=1)["revision"])
                replay=project.run(root,spec=self.first,request_id="old",expected_revision=0)
                self.assertEqual(1,replay["revision"])
                self.assertEqual(3,replay["params"]["thickness"])
                self.assertFalse((work/"request-journal.json").exists())
                self.assertEqual(2,len(list((root/"deliveries").iterdir())))
                self.assertEqual(2,len((work/"events.jsonl").read_text(encoding="utf-8").splitlines()))

    def test_concurrent_processes_same_request_once(self):
        cli = Path(__file__).resolve().parents[1]/"tools/zhizao.py"
        args=[sys.executable,str(cli),"--project",str(self.folder),"--revision","0","--request-id","shared",
              "run","--spec",json.dumps(self.first)]
        children=[subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE) for _ in range(2)]
        outputs=[p.communicate(timeout=35) for p in children]
        self.assertEqual([0,0],[p.returncode for p in children],outputs)
        self.assertEqual(json.loads(outputs[0][0]),json.loads(outputs[1][0]))
        self.assertEqual(1,len(list((self.folder/"deliveries").iterdir())))
        self.assertEqual(1,len((self.work/"events.jsonl").read_text(encoding="utf-8").splitlines()))


if __name__=="__main__":
    unittest.main()
