"""Fast intent and carrier-relative identity tests. No model or CAD execution."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from zhizao import m1_passage as passage


ASK="按刚才的11×7毫米插头改为直插"
SIZE=[11.,7.]


class Intent(unittest.TestCase):
    def test_unrelated_restrictions_do_not_hide_the_requirement(self):
        for text in (ASK+"，不必联网采购", "不用换主板，"+ASK,
                     "沿用刚才的11×7毫米插头通道，不用换主板",
                     "按刚才的参考件，调整到11mm x 7mm的包胶可以直插，别用胶水"):
            self.assertEqual(passage.requested(text),SIZE,text)
        for text in ("不要"+ASK, "请不要，"+ASK, "别按刚才的参考件，调整到11×7毫米插头直插",
                     ASK+"，不要保留该插头通道", ASK+"吗", ASK+"，是否可行"):
            self.assertIsNone(passage.requested(text),text)

    def test_reject_unit_and_third_dimension_on_either_side(self):
        item=dict(section_mm=SIZE)
        for expr in ("11×7厘米", "11×7 英寸", "11×7cm", '11×7"', "11×7μm",
                     "11×7×3", "11 mm × 7 mm × 3 mm", "2 × 11 × 7 mm", "2cm × 11×7"):
            self.assertIsNone(passage.requested("按刚才的插头"+expr+"设计直插通道"),expr)
            self.assertIsNone(passage._released("取消插头"+expr+"通道要求",[item]),expr)

    def test_release_must_identify_a_single_matching_section_in_its_own_clause(self):
        item=dict(section_mm=SIZE)
        for text in ("保留11×7毫米插头直插通道，取消工具通道检查",
                     "取消工具通道检查，保留11×7毫米插头通道",
                     "保留11×7毫米插头直插通道；取消电池通道约束",
                     "取消11×7毫米螺丝的插头通道要求",
                     "取消11×7毫米插头通道要求，保留原来的通道",
                     "请不要 取消11×7毫米插头通道要求",
                     "请不要，取消11×7毫米插头通道要求",
                     "能否取消11×7毫米插头通道要求", "取消11×7毫米插头通道要求吗",
                     "不再保留7×11毫米插头通道检查"):
            self.assertIsNone(passage._released(text,[item]),text)
        for text in ("请取消原来的11×7毫米插头通道约束，保持动作",
                     "不再保留11×7mm 插头通道要求", "取消插头11×7毫米通道限制"):
            self.assertIs(passage._released(text,[item]),item,text)
            self.assertIsNone(passage._released(text,[item,item]))


def trial(revision,x=0,y=0,z=0,*,lateral=0,length=13):
    part=dict(id="socket",code="box",offset=[x,y,z])
    row=dict(part="socket",project="unit",revision=revision,contacts=["socket"],
             candidate_mm=dict(min=[x-2,y-8,z-6],max=[x+2,y+8,z+6]),
             assembly_sha256=f"{revision:064x}",candidate="a"*64,candidate_sha256="b"*64,
             reference_only=True,offset=[x,y,z],rotation=[0,0,0],
             probe=[x+2,y-5.5+lateral,z-3.5,x+2+length,y+5.5+lateral,z+3.5],
             receipt=f"{revision:032x}",result_sha256=f"{revision+1000:064x}")
    return dict(design=dict(parts=[part])),row


class Inheritance(unittest.TestCase):
    def test_repeated_translated_probe_keeps_one_stable_inspection(self):
        retained=[]
        for revision in range(1,8):
            active,row=trial(revision,revision*.1,-revision*2,revision*3,length=10+revision)
            active["design"]["passages"]=deepcopy(retained)
            work=dict(requests=[ASK])
            with patch("zhizao.m1_prior_trials.recent",return_value=[row]):
                passage.prepare(None,{},active,work)
            passage.configure(active,work,{})
            self.assertEqual(len(work["passages"]),1)
            if retained:
                self.assertEqual(work["passages"],retained)
            retained=work["passages"]
        self.assertEqual(retained[0]["source_revision"],1)
        self.assertIsNotNone(passage._released("取消11×7毫米插头通道约束",retained))

    def test_recovery_keeps_other_ports_and_deduplicates_same_port(self):
        active,r=trial(1)
        old=passage.adopt(active,[r],SIZE)
        active,r=trial(2,1,2,3)
        state=dict(work=dict(passages=[old],passage_unresolved=SIZE))
        with patch("zhizao.m1_prior_trials.current",return_value=[r]):
            passage.recover(None,state,active)
        self.assertEqual(state["work"],dict(passages=[old]))
        for other in (trial(2,1,2,3,lateral=.2)[1],dict(r,offset=[1.1,2,3]),
                      dict(r,candidate="c"*64),dict(r,rotation=[90,0,0])):
            fresh=passage.adopt(active,[other],SIZE)
            self.assertEqual(passage._retain([old],fresh),[old,fresh])

    def test_only_a_probe_trace_or_verified_legacy_receipt_arms_recovery(self):
        active,row=trial(1)
        for trace in (dict(name="measure"),dict(name="measure",probe_trial=1),
                      dict(name="measure",probe_trial=True)):
            work=dict(requests=[ASK])
            with patch("zhizao.m1_prior_trials.recent",return_value=[]):
                passage.prepare(None,dict(last_run=dict(tools=[trace])),active,work)
            self.assertEqual("passage_unresolved" in work,trace.get("probe_trial") is True)
        with patch("zhizao.m1_prior_trials.recent",return_value=[row]):
            work=dict(requests=[ASK])
            passage.prepare(None,dict(last_run=dict(tools=[dict(name="measure")])),active,work)
        self.assertEqual(len(work["passages"]),1)
