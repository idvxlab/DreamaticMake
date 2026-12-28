"""An option-only trial is never a listing measurement or recommendation."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

import test_desktop_selection as fixture
from zhizao import m2_desktop_proof as proof
from desktop_native import Hold


class OptionProof(TestCase):
    label="轴承 宽度 8 mm"

    def read(self,mode="valid"):
        f=fixture.DesktopSelection.attached_script()
        self.f=f
        f.has_tab=False
        f.task.scope="a"*64
        f.task._source.update(part="bearing",revision=2,sheet_id="s1")
        f.task._desktop_item=2
        f.task._desktop_queries=(fixture.QUERY,)
        f.task._desktop_survey=True
        defaults=f.model
        def model(stage,data,picture):
            if stage!="read_selection":
                return defaults(stage,data,picture)
            self.assertEqual(data,{})
            f.calls.append(stage)
            out=dict(count=2,index=2,label=self.label,marker="border")
            if mode=="different":
                out["label"]="轴承 宽度 6 mm"
            if mode=="other":
                out["index"]=1
            if mode=="loading":
                f.color="green"
            if mode=="gate":
                f.gates["detail"].append(Hold("account_abnormal"))
            if mode=="ambiguous":
                out["marker"]="ambiguous"
            return out,{}
        f.runner.model=model
        if mode=="details":
            f.runner.read_specs=lambda:([dict(field="宽度",value="8 mm")],self.label)
        label="R8" if mode=="bare" else self.label
        with patch.object(fixture,"VARS",("轴承 宽度 6 mm",label)):
            result=f.runner.run()
        return result

    def test_native_selection_needs_blind_read_and_remains_separate(self):
        result=self.read()
        self.assertEqual(self.f.calls.count("read_selection"),1)
        self.assertFalse(result["rows"])
        self.assertFalse(result["decision"]["recommended"])
        item=result["reviewed"][0]
        self.assertEqual(item["option_reference"]["rows"],[dict(field="宽度",value="8 mm")])
        self.assertEqual(item["option_reference"]["label"],self.label)
        self.assertEqual(item["heading"],"")
        self.f.runner._clear_detail()
        self.assertIsNone(self.f.runner.option_reference)

    def test_unstable_other_or_unmarked_option_gets_no_credit(self):
        for case in ("different","other","loading","ambiguous","bare","details"):
            with self.subTest(case=case):
                result=self.read(case)
                self.assertNotIn("option_reference",result["reviewed"][0])
                if case=="bare":
                    self.assertNotIn("read_selection",self.f.calls)
        with self.assertRaisesRegex(Hold,"account_abnormal"):
            self.read("gate")

    def test_trial_requires_separate_worker_record_and_exact_line(self):
        result=self.read()
        with TemporaryDirectory() as root:
            store=NS(base=Path(root),meta=Path(root)/".m1")
            store.meta.mkdir()
            now=datetime.now(timezone.utc)
            run=dict(result,project=store.base.name,id="s1",revision=2,item=2,part="bearing",
                     platform="JD",started_at=(now-timedelta(minutes=1)).isoformat(),finished_at=now.isoformat())
            self.assertFalse(list(proof.recover_option(store,run)))
            proof.record(store,self.f.task,result)
            self.assertFalse(list(proof.recover(store,run)))
            ref=list(proof.recover_option(store,run))
            self.assertEqual(len(ref),1)
            self.assertEqual(ref[0][1]["variant"],self.label)
            self.assertFalse((store.meta/"desktop-proof").exists())
            for edit in [dict(revision=1),dict(item=1),dict(part="other"),dict(status="stopped"),
                         dict(stage="unconfirmed"),dict(id="new"),dict(observation="warning")]:
                self.assertFalse(list(proof.recover_option(store,dict(run,**edit))))
            for key,value in [("index",1),("label","其它"),("group_id","2"*64),("count",True),
                              ("figure_id","b"*64),("rows",[dict(field="宽度",value="10 mm")])]:
                changed=deepcopy(run)
                changed["reviewed"][0]["option_reference"][key]=value
                self.assertFalse(list(proof.recover_option(store,changed)))
