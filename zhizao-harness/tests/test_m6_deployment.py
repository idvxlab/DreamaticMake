"""Offline first-deployment handoff. No hardware, network or real project records."""
from io import BytesIO
from unittest import TestCase
from zipfile import ZipFile

from zhizao import m6_control, m6_trial
from zhizao.m6_types import file_hash
if __package__:
    from . import test_m6_isolation as fixture
else:
    import test_m6_isolation as fixture


class FirstDeployment(TestCase):
    def setUp(self):
        self.f=fixture.Isolation()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def packet(self):
        self.f.build()
        self.f.manual()
        data,_=m6_trial._pack(self.f.stage,self.f.report)
        with ZipFile(BytesIO(data)) as z:
            note=z.read("00-试制须知.txt").decode("utf-8-sig")
            guide=z.read("workshop.md").decode()
            files=z.namelist()
        fw=self.f.report["systems"]["firmware"]
        for text in (note,guide):
            self.assertIn(m6_control.deployment_brief(fw),text)
            self.assertIn("main.mpy 仅供核对编译结果",text)
            self.assertNotIn("只按目标板环境选用一种",text)
            self.assertIn("未烧录",text)
            self.assertIn("未做实机验证",text)
        self.assertFalse(fw["uploaded"])
        self.assertFalse(fw["tested_on_board"])
        self.assertIn("main.py",files)
        self.assertIn("main.mpy",files)
        return note,guide,files

    def test_offline_button_uses_actual_first_channel_and_checks_readback(self):
        self.f.spec["control"]["available_pins"]=[17,9]
        self.f.spec["control"]["outputs"][0]["pin"]=17
        note,guide,files=self.packet()
        first="calibration/GPIO17/main.py"
        self.assertIn(first,files)
        self.assertIn(first,note)
        self.assertLess(note.index("BENCH_PIN = 17"),note.index("BENCH_PIN = None"))
        self.assertNotIn("bench.py",note)
        steps=["USB 数据线","print(sys.implementation)","将板上原文件备份到电脑","另存到设备",
               "从设备文件列表重新打开","仅测控制板 logic","只接该路空载舵机"]
        self.assertEqual([guide.index(s) for s in steps],sorted(guide.index(s) for s in steps))

    def test_interactive_servo_uses_a_module(self):
        self.f.spec.pop("isolation")
        self.f.spec["control"].pop("enable")
        note,guide,files=self.packet()
        self.assertIn("另存为板上的 bench.py",note)
        self.assertIn("隔离通信接口",guide)
        self.assertIn("import bench",guide)
        self.assertIn("bench.run()",guide)
        self.assertNotIn("启动程序。",note)
        self.assertFalse(any(p.startswith("calibration/") for p in files))

    def test_without_servo_does_not_invent_calibration(self):
        self.f.spec.pop("isolation")
        self.f.spec["control"].pop("enable")
        self.f.spec["control"]["outputs"]=[dict(part="drive",port="signal",pin=8,
            kind="digital",period_ms=1200,duty_pct=30)]
        note,guide,_=self.packet()
        self.assertIn("复位时可能立即输出",note)
        self.assertNotIn("BENCH_PIN",guide)
        self.assertNotIn("bench.py",guide)

    def test_interactive_servo_does_not_accept_a_different_startup(self):
        self.f.spec.pop("isolation")
        self.f.spec["control"].pop("enable")
        self.f.build()
        self.f.manual()
        source=self.f.stage/"main.py"
        source.write_bytes(source.read_bytes()+b"\nrun()\n")
        self.f.report["systems"]["firmware"]["source_sha256"]=file_hash(source)
        with self.assertRaisesRegex(ValueError,"首次部署"):
            m6_trial._pack(self.f.stage,self.f.report)

    def test_missing_or_changed_deployment_section_stops_repack_even_after_rehash(self):
        self.f.build()
        guide=self.f.manual()
        path=self.f.stage/"workshop.md"
        for text in (guide.replace("另存到设备","仅在电脑运行"),guide.replace("先用 calibration/GPIO8","先用 calibration/GPIO7")):
            path.write_text(text,encoding="utf-8")
            self.f.report["workshop"]["guide_sha256"]=file_hash(path)
            with self.assertRaisesRegex(ValueError,"首次部署"):
                m6_trial._pack(self.f.stage,self.f.report)

    def test_no_deployment_for_uncompiled_source(self):
        self.f.build()
        fw=self.f.report["systems"]["firmware"]
        fw["compile"]={"status":"pending"}
        guide=self.f.manual()
        self.assertIn("不写入控制板",guide)
        self.assertNotIn("第一次连接控制板",guide)
        self.assertNotIn("保存为板上的",guide)
        self.assertEqual(m6_control.deployment_guide({"generated":False}),[])
