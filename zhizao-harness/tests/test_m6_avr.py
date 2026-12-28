"""Controller-target boundary, including genuine AVR compilation where pinned tools exist."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
import os
import shutil

from zhizao import m6_avr, m6_avr_tools as tools, m6_control, m6_virtual_io

ROOT=Path(os.environ.get("ZHIZAO_AVR_TOOLS") or tools.DEFAULT)
READY=(os.name=="nt" and shutil.which("node") and all((ROOT/p).exists() for p in tools.PACKS))


def declarations():
    raw=dict(board=m6_avr.BOARD,controller="ctrl",available_pins=[2,9],
             outputs=[dict(part="motor",kind="servo",port="signal",pin=9,period_ms=2000,
                           low_us=1200,high_us=1760,joint=0,reverse=True)],
             enable=dict(part="key",port="NO",pin=2,dry_contact=True,mode="once_low",cycles=1))
    parts=dict(ctrl=dict(role="controller",v=5,logic_v=5,terminals={"pos":"+5V","neg":"GND"},name=m6_avr.BOARD),
               motor=dict(role="actuator",v=5,logic_v=5,terminals={"pos":"VCC","neg":"GND"}))
    motion=dict(period_s=2,joints=[dict(kind="rotate",parts=["arm"],law="sine",range=[-25,25],phase=.25,
                                        cycles=1,time_law="rest_ends")])
    report=dict(design=dict(parts=[dict(id="ctrl")],systems={}),
                measurements=dict(parts={"ctrl":{"min":[0,0,0],"max":[18,45,18.6]}}))
    return raw,parts,motion,report


class Avr(TestCase):
    def setUp(self):
        d=TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.stage=Path(d.name)
        self.raw,self.parts,self.motion,self.report=declarations()
        self.checks=[]

    def build(self):
        return m6_control.build(self.stage,self.raw,self.parts,self.checks,motion=self.motion,report=self.report)

    def test_auto_exact_only_and_explicit_target(self):
        self.assertTrue(m6_avr.selected(self.raw))
        self.assertTrue(m6_avr.selected(dict(target=m6_avr.TARGET)))
        self.assertFalse(m6_avr.selected({"board":"Raspberry Pi Pico"}))
        self.assertFalse(m6_avr.selected({}))
        for raw in (dict(board="Nano V3 CH340"),dict(board="Arduino Nano 33"),
                    dict(board="Pico",target=m6_avr.TARGET),dict(board=m6_avr.BOARD,target="micropython")):
            with self.assertRaises(ValueError):
                m6_avr.selected(raw)

    def test_wrong_board_domain_and_stale_wiring(self):
        for key,value in (("logic_v",3.3),("v",3.3),("name","Nano CH340"),("name","Nano 兼容板"),
                          ("terminals",{"pos":"VSYS"})):
            self.parts=declarations()[1]
            self.parts["ctrl"][key]=value
            with self.subTest(key=key,value=value), self.assertRaises(ValueError):
                self.build()
        self.parts=declarations()[1]
        for pos,neg in (("VIN","GND"),("+5V","3V3"),("GND","+5V"),("VBUS","GND")):
            self.report["design"]["systems"]["isolation"]=[dict(part="ctrl",pins=dict(pos=pos,neg=neg))]
            with self.subTest(pos=pos,neg=neg), self.assertRaisesRegex(ValueError,"隔离点"):
                self.build()
        self.assertFalse(list(self.stage.iterdir()))

    def test_invalid_channels_or_servo_limit(self):
        for k, v in [("pin",0),("pin",2),("pin",13),("high_us",2450),("low_us",505)]:
            self.raw=declarations()[0]
            self.raw["outputs"][0][k]=v
            with self.subTest(k=k,v=v), self.assertRaises(ValueError):
                self.build()
        self.raw=declarations()[0]
        self.raw["enable"]["cycles"]=2
        with self.assertRaises(ValueError):
            self.build()

    def test_old_pico_shape_never_accepted_as_nano(self):
        self.report["measurements"]["parts"]["ctrl"]["max"]=[21,51,6]
        fw=self.build()
        self.assertFalse(fw["generated"])
        self.assertEqual(fw["compile"]["status"],"skipped")
        self.assertEqual(next(c for c in self.checks if c["id"]=="system/avr_body")["status"],"fail")

    def test_missing_compiler_leaves_only_reviewable_source(self):
        with patch.dict(os.environ,ZHIZAO_AVR_TOOLS=str(self.stage/"absent")):
            fw=self.build()
        self.assertEqual(fw["compile"]["status"],"pending")
        self.assertEqual(fw["virtual_io"]["status"],"pending")
        self.assertEqual(fw["runtime"],m6_avr.TARGET)
        self.assertTrue((self.stage/fw["source"]).exists())
        self.assertFalse((self.stage/m6_avr.HEX).exists())
        self.assertFalse((self.stage/"main.py").exists())
        self.assertFalse(m6_control.commissioning(fw))

    def test_corrupt_tool_archive_is_not_run(self):
        name=next(iter(tools.PACKS))
        (self.stage/name).write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError,"摘要"):
            tools._archive(self.stage,name)

    @skipUnless(READY,"Windows offline Arduino packages and Node.js required")
    def test_compiled_image_and_reinspection(self):
        fw=self.build()
        self.assertEqual(fw["compile"]["status"],"pass")
        src=(self.stage/fw["source"]).read_bytes()
        image=(self.stage/fw["compile"]["file"]).read_bytes()
        self.assertEqual(sha256(image).hexdigest(),fw["compile"]["sha256"])
        self.assertFalse(fw["uploaded"] or fw["tested_on_board"])
        self.assertEqual(fw["virtual_io"],m6_virtual_io.evaluate(fw,src,image=image))
        self.assertEqual(m6_virtual_io.evaluate(fw,src+b"x",image=image)["status"],"fail")
        self.assertEqual(m6_virtual_io.evaluate(fw,src,image=image+b"x")["status"],"fail")
        self.assertEqual(m6_virtual_io.evaluate(fw,src)["status"],"pending")
        wrong=deepcopy(fw)
        wrong["outputs"][0]["reverse"]=False
        self.assertEqual(m6_virtual_io.evaluate(wrong,src,image=image)["status"],"fail")
        self.assertEqual([r["step"] for r in m6_control.commissioning(fw)],["download","signals","unloaded"])
        text="\n".join(m6_control.deployment_guide(fw))
        m6_control.verify_deployment(fw,src,text)
        with self.assertRaises(ValueError):
            m6_control.verify_deployment(fw,src,text.replace("Mini-B","Micro-B"))
        self.assertFalse("main.py" in text or "MicroPython" in text)
