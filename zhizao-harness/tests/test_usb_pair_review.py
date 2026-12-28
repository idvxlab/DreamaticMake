"""Download connector matching from published inputs and isolated, replayed receipts."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

import test_m2_manufacturer_ratings as ratings
import test_m2_study_sources as fixture
from zhizao import m2_fit, m2_sources_fields, m2_sourcing, m2_study


class DownloadCable(TestCase):
    def setUp(self):
        self.board=dict(name="控制器",part="ctrl",specs=[],detail="参考旧板，下载口待查",query="控制器")
        self.cable=dict(name="USB数据线",part="",query="Micro USB数据线",detail="用于电脑写入程序",
                        specs=[dict(basis="assumption",value="Micro USB数据传输")])
        self.values=dict(interfaces={},requests=[],items=[self.board,self.cable],checks=[],
                         design=dict(systems=dict(control=dict(controller="ctrl",board="参考型号"))))
        self.choice=fixture.candidate()
        self.choice["detail"]["verdict"]="candidate"
        self.data=field("Data transfer: Yes")
        self.plug=field("Connector type: USB-A to USB-C")
        self.merchant=dict(name="接口",value="USB-C 转 USB-C",variant=fixture.MODEL,
                           source="参数表",quote="接口 USB-C 转 USB-C",unit="")
        self.board_measurement=dict(kind="operator",version="v1",source="现场实测",binding="mounted",
                                    facts=dict(usb_download_port="USB Type-C 母座"))

    def ctx(self):
        return m2_fit.context(self.cable,self.values)

    def assess(self,*fields):
        return m2_fit._assess(self.choice,self.ctx(),[document(self.choice,*fields)],False)

    def test_provisional_plug_stays_local_and_old_receipts_keep_their_binding(self):
        work=dict(requests=["查一下数据线"],revision=3,batch="batch1")
        for hint in ("Micro USB数据传输","USB-C 转 Micro-B","Mini USB","Type-C数据传输"):
            with self.subTest(hint=hint):
                item=dict(self.cable,query="USB数据线 "+hint,specs=[dict(basis="assumption",value=hint)])
                before=deepcopy(item)
                self.assertEqual(m2_sourcing.need(item,work)["query"],"USB数据线")
                for layout in (None,dict(slots=[])):
                    values=dict(self.values,design=dict(self.values["design"],layout=layout))
                    query,ctx=m2_sourcing.search_plan(item,values,work)
                    self.assertEqual(query,"USB数据线")
                    self.assertEqual(ctx["public_need"]["specs"],item["specs"])
                    with m2_sourcing._search_scope(work,item,ctx,query,False):
                        receipt=m2_sourcing.scope_result(dict(query=query),work)
                    self.assertEqual(receipt["line_scope"],dict(binding=m2_study.binding(before),
                                     order="batch1",revision=3,query=query))
                    self.assertEqual(item,before)

    def test_hard_connectors_explicit_model_and_other_materials_keep_their_terms(self):
        work=dict(requests=["只找 ZX-999"])
        for basis in ("user","design"):
            item=dict(self.cable,specified="ZX-999",specs=[dict(value="USB-C",basis=basis),
                      dict(value="USB-C 转 Micro-B",basis="assumption"),dict(value="2A",basis="design")])
            public=m2_sourcing.need(item,work)
            self.assertEqual(public["query"],"USB数据线 USB-C 2A ZX-999")
            old=dict(item,query="USB数据线 USB-C 转 Micro-B 2A ZX-999")
            self.assertEqual(m2_fit.query(old,{}),public["query"])
        supply=dict(self.cable,name="USB供电引线",detail="",specs=[dict(value="USB-A公头",basis="assumption")])
        self.assertEqual(m2_sourcing.need(supply,work)["query"],"USB供电引线 USB-A公头")

    def test_data_only_and_provisional_port_never_establish_a_pair(self):
        self.choice["detail"]["fields"].append(self.merchant)
        self.choice["title"]="主控板编程线，Micro USB"
        ctx=self.ctx()
        self.assertIn("ctrl",[r["part"] for r in ctx["related"]])
        self.assertEqual({r["key"] for r in ctx["requirements"] if r["hard"]},{"data","usb_pair"})
        self.assertNotIn("Micro",str(ctx["requirements"]))
        self.assertEqual(self.assess(self.data)["status"],"blocked")
        self.assertEqual(self.assess(self.data,self.plug)["status"],"blocked")
        self.board["specs"]=[dict(basis="design",value="下载口: Micro-B")]
        self.assertEqual(self.assess(self.data)["status"],"mismatch")
        self.board["specs"]=[dict(basis="user",value="USB-C 编程口")]
        self.assertEqual(self.assess(self.data,self.plug)["status"],"blocked")

    def test_matching_pinned_interface_and_document_or_conflict(self):
        self.values["interfaces"]["ctrl"]=self.board_measurement
        self.assertEqual(self.assess(self.data)["status"],"blocked")
        self.assertEqual(self.assess(self.plug)["status"],"blocked")
        self.assertEqual(self.assess(self.data,self.plug)["status"],"verified")
        other=field("Device connector: USB Micro-B male")
        self.assertEqual(self.assess(self.data,other)["status"],"mismatch")
        self.assertEqual(self.assess(self.data,other,self.plug)["status"],"blocked")
        self.choice["detail"]["fields"].append(self.merchant)
        self.assertEqual(self.assess(self.data)["status"],"blocked")
        self.assertEqual(self.assess(self.data,other)["status"],"blocked")
        self.merchant["variant"]="OTHER"
        self.assertEqual(self.assess(self.data,other)["status"],"mismatch")
        self.values["interfaces"]["ctrl"]["source"]="尚未实测"
        self.assertEqual(self.assess(self.data,self.plug)["status"],"blocked")

    def test_changed_peer_binding_and_old_choice_fail_recheck(self):
        self.values["interfaces"]["ctrl"]=self.board_measurement
        study=project(self.choice)
        proof=report(document(self.choice,self.data,self.plug))
        m2_fit.review(study,self.ctx(),proof)
        self.assertTrue(study["verified"])
        self.assertFalse(m2_fit.release_gaps(self.ctx(),study,self.choice))
        self.board_measurement["binding"]="replaced"
        self.assertTrue(m2_fit.release_gaps(self.ctx(),study,self.choice))
        self.board_measurement["facts"]["usb_download_port"]="Micro USB-B"
        self.assertEqual(self.assess(self.data,self.plug)["status"],"mismatch")
        self.choice["detail"]["version"]="new"
        m2_fit.review(study,self.ctx(),proof)
        self.assertEqual(study["review"]["status"],"blocked")
        self.assertFalse(study["verified"])

    def test_ambiguous_roles_and_options_never_identify_connectors(self):
        for row in ("USB programming: Yes","USB output port: USB-C","Power input: USB Type-C",
                    "Programming port: USB","Programming port: Micro USB",
                    "Connector type: USB-A to USB-C / Micro-B","Connector type: USB-A female to USB-C",
                    "Device connector: Type-C female","Interface: USB-C","Connector type: Type-C",
                    "Connector type: USB-A to USB-C or Mini-B"):
            with self.subTest(row=row):
                self.assertNotEqual((m2_sources_fields._rating(row) or {}).get("kind"),"usb_connector")
        for name in ("USB供电引线","USB电源","手机数据线","舵机转接线"):
            with self.subTest(name=name),patch.dict(self.cable,name=name,detail=""):
                self.assertIsNone(self.ctx()["usb_link"])
        self.values["interfaces"]["ctrl"]=self.board_measurement
        self.values["design"]["systems"]["components"]=[dict(part="second",role="controller")]
        self.assertEqual(self.assess(self.data,self.plug)["status"],"blocked")

    def test_controller_proof_is_local_to_same_order_revision_and_unique_selection(self):
        board=fixture.candidate("PCB-990")
        board["url"]="https://item.taobao.com/item.htm?id=2"
        board["detail"]["version"]="board1"
        evidence=report(document(board,field("Programming port: USB Type-C")))
        def review_board(*choices):
            return m2_fit.review(dict(project(board),choices=list(choices)),
                                 m2_fit.context(self.board,self.values),evidence)
        def verdict(**change):
            study=dict(project(self.choice),**change)
            proof=dict(report(document(self.choice,self.data,self.plug)),revision=study["revision"])
            return m2_fit.review(study,self.ctx(),proof)["review"]["status"]
        self.assertTrue(review_board(board)["verified"])
        self.assertEqual(verdict(),"verified")
        self.assertEqual(verdict(revision=4),"blocked")
        self.assertEqual(verdict(order="new"),"blocked")
        review_board(board,deepcopy(board))
        self.assertEqual(verdict(),"blocked")
        board["detail"]["version"]="board2"
        review_board(board)
        self.assertEqual(verdict(),"blocked")

    def test_offline_snapshot_through_real_manufacturer_receipts(self):
        replay=ratings.ManufacturerRatings()
        replay.setUp()
        self.addCleanup(replay.doCleanups)
        self.addCleanup(replay.tearDown)
        proof=replay.observe("Data transfer: Yes","Cable connectors: USB-A to USB Type-C")
        self.values["interfaces"]["ctrl"]=self.board_measurement
        study=m2_fit.review(project(replay.choice),self.ctx(),proof)
        self.assertTrue(study["verified"],study["choices"][0]["review"])


def field(row):
    return dict(m2_sources_fields._rating(row),id="rating1",locator="specifications line 1",excerpt=row)


def document(choice,*fields):
    detail=choice["detail"]
    return dict(choice_url=choice["url"],selected=detail["selected"],model=detail["selected"],
                choice_version=detail["version"],matched=True,scope="manufacturer_specification",
                version="snapshot1",fields=list(fields))


def project(choice):
    return dict(choices=[choice],stage="read",order="order1",revision=3)


def report(document):
    return dict(revision=3,documents=[document])
