"""The agent proposes what to buy. Only the host supplies navigation."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zhizao import m1, m2_purchase as buying, m2_resources as tools, m2_discovery
from zhizao.m1_store import Store


URL = "https://item.jd.com/999000.html"
ALT = "https://detail.tmall.com/item.htm?id=1234567"
SHEET = "https://docs.example.org/technical/1006"


def material(name,urls=()):
    return {"name":name, "query":name, "quantity":"1 件", "part":"", "detail":"核对孔径", "urls":list(urls)}


def answer(*items):
    return {"action":"answer","message":f"[厂家资料]({SHEET}) [卖家]({URL})", "purchases":list(items)}


class Purchase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name)/"gear")

    def ask(self,text,*actions):
        sequence=iter(actions)
        return m1.execute(self.store.base,"ask",text,planner=lambda _: (next(sequence),{}))

    def test_listing_read_error_is_distinct_from_no_match_and_verification(self):
        item=dict(material("轴套"),specs=[])
        for reason in ("listing_timeout","no_extractable_listing"):
            record=dict(tool="market_search",platform="JD",query="轴套",status="unavailable",
                        reason=reason,observed_at=datetime.now(timezone.utc).isoformat())
            result=buying._channel("JD",item,[record])
            self.assertEqual(result["status"],reason)
            earlier=dict(record,status="ok",reason=None,results=[{"title":"轴套","url":URL}])
            result=buying._channel("JD",item,[earlier,record])
            self.assertEqual(result["last_status"],reason)
            self.assertEqual(result["candidates"][0]["url"],URL)

    def test_legacy_projection_restores_items_and_deferrals_without_writing(self):
        work={"revision":0}
        with patch.object(m2_discovery,"_probe",return_value={"status":"site_challenge"}) as browser:
            for q in ("example 1006 轴承","锁紧套 9003","隔圈 不锈钢"):
                tools.invoke(self.store,work,"market_search",{"query":q})
            browser.assert_called_once()
        question={"revision":0,"role":"user","text":"给我看看要买什么"}
        reply={"role":"assistant","revision":0,"text":f"""| 品名 | 数量 | 规格 |
|---|---|---|
| [Example #1006 轴承]({SHEET}) | 1 个 | 先核对安装面 |
| 锁紧套 #9003 | 2 个 | 需试装 |
| 不锈钢隔圈 | 1 套 | 核对厚度 |
| 平垫片 | 8 个 | M4 |
**辅料** 绝缘胶带"""}
        s=self.store.read()
        s.update(entries=[question,reply],message=reply["text"],last_run={"tools":work["tool_history"]})
        self.store.save(s)
        before=self.store.path.read_bytes()
        result=m1.execute(self.store.base,"status")
        self.assertEqual(before,self.store.path.read_bytes())
        self.assertNotIn("https://",result["message"])
        self.assertEqual(result["entries"][-1]["purchase_id"],result["purchase"]["id"])
        rows=result["purchase"]["items"]
        self.assertEqual(4,len(rows))
        self.assertEqual(["site_challenge","deferred","deferred","not_searched"],
                         [r["channels"][0]["status"] for r in rows])
        self.assertTrue(all(r["channels"][1]["status"]=="not_searched" for r in rows))
        self.assertTrue(all(not c["candidates"] for r in rows for c in r["channels"]))
        self.assertEqual("8 个",rows[3]["quantity"])
        self.assertIn("绝缘胶带",result["purchase"]["notes"][0])
        follow=self.ask("只问一下装配顺序",{"action":"answer","message":"先检查配合面。"})
        self.assertEqual(result["purchase"]["id"],follow["purchase"]["id"])
        self.assertIn(SHEET,self.store.read()["entries"][1]["text"])

    def test_enforce_single_platform_offline_and_no_fabricated_products(self):
        with patch.object(m2_discovery,"_probe",side_effect=AssertionError("not allowed")):
            work={"revision":0,"requests":["只查淘宝，给购买链接"]}
            blocked=tools.invoke(self.store,work,"market_search",{"query":"轴承","platform":"JD"})
            self.assertEqual("platform_not_allowed",blocked["reason"])
            self.assertEqual("platform_not_allowed",tools.invoke(self.store,work,"market_read",{"url":URL})["reason"])
            result=self.ask("离线，只给我淘宝采购清单",answer(material("旋钮",[URL,ALT,SHEET])))
        self.assertEqual([{"platform":"Taobao","status":"not_searched","candidates":[]}],
                         result["purchase"]["items"][0]["channels"])
        self.assertNotIn("https://",result["message"])
        self.assertNotIn("https://",json.dumps(result["purchase"]))
        self.assertEqual(["JD"],buying.platforms("只要京东，不要淘宝"))
        self.assertEqual(["Taobao"],buying.platforms("不用京东，去天猫看看"))
        self.assertEqual(["JD","Taobao"],buying.platforms("要买什么"))
        self.assertEqual(["Amazon"],buying.platforms("只查亚马逊"))

    def test_unconfirmed_link_never_becomes_a_button(self):
        result=self.ask("给我采购清单",answer(),answer(material("外购配件",[URL])))
        self.assertEqual(2,result["metrics"]["calls"])
        self.assertTrue(all(not c["candidates"] for c in result["purchase"]["items"][0]["channels"]))
        self.assertNotIn(URL,result["message"])
        new=self.ask("只看京东的购买链接",answer(material("另一零件")))
        self.assertNotEqual(result["purchase"]["id"],new["purchase"]["id"])
        self.assertNotIn("purchase_id",new["entries"][1])

    def test_match_item_platform_revision_and_fresh_receipt(self):
        call={"action":"tools","message":"查商品","calls":[{"name":"market_search","arguments":json.dumps(
            {"platform":"JD","query":"6mm 旋钮"})}]}
        with patch.object(m2_discovery,"_probe",return_value={"status":"results_observed",
                      "candidates":[{"title":"候选旋钮","url":URL},{"title":"其他规格","url":"https://item.jd.com/11.html"}]}):
            result=self.ask("只查采购链接",call,answer(material("6mm 旋钮",[URL,ALT]),material("螺钉",[URL])))
        sheet=result["purchase"]
        self.assertEqual([{"url":URL,"title":"候选旋钮"}],sheet["items"][0]["channels"][0]["candidates"])
        self.assertEqual(datetime.fromisoformat(result["research"]["tools"][0]["observed_at"])+timedelta(minutes=15),
                         datetime.fromisoformat(sheet["next_expiry"]))
        self.assertFalse(sheet["items"][1]["channels"][0]["candidates"])
        self.assertFalse(sheet["items"][0]["channels"][1]["candidates"])
        self.assertEqual(sheet,m1.execute(self.store.base,"status")["purchase"])
        state=self.store.read()
        state["revision"]=1
        self.assertIsNone(buying.view(self.store,state,{})[1])
        with patch.object(buying,"datetime",wraps=datetime) as clock:
            clock.now.return_value=datetime.now(timezone.utc)+timedelta(hours=1)
            stale=m1.execute(self.store.base,"status")["purchase"]
        saved=stale["items"][0]["channels"][0]
        self.assertEqual("candidates",saved["status"])
        self.assertTrue(saved["stale"])
        self.assertEqual([URL],[hit["url"] for hit in saved["candidates"]])
        self.assertTrue(saved["candidates"][0]["stale"])
        self.assertIn("observed_at",saved["candidates"][0])
        self.assertNotIn("unfiltered",saved["candidates"][0])
        self.assertEqual(sheet["id"],stale["id"])
        self.assertNotIn("next_expiry",stale)
        receipt=self.store.meta/"operations"/(result["research"]["tools"][0]["id"]+".json")
        fake=json.loads(receipt.read_bytes())
        fake["result"]["results"][0]["title"]="被替换"
        receipt.write_text(json.dumps(fake),encoding="utf8")
        changed=m1.execute(self.store.base,"status")["purchase"]
        self.assertFalse(changed["items"][0]["channels"][0]["candidates"])
        self.assertNotEqual(sheet["id"],changed["id"])

    def _order(self,items,probes=(),revision=0,source=None):
        source = revision if source is None else source
        work = {"revision":source,"requests":["仅在淘宝检索"]}
        with patch.object(m2_discovery,"_probe",side_effect=[result for query,result in probes]) as browser:
            for query,result in probes:
                tools.invoke(self.store,work,"market_search",dict(platform="Taobao",query=query,refresh=True))
            self.assertEqual(len(probes),browser.call_count)
        record=buying.prepare("仅在淘宝检索","",items,work.get("tool_history",[]),revision,source)
        return {**record,"entry":1}

    def _channels(self,record,store=None):
        state={"entries":[],"revision":record["revision"],"purchase":record}
        sheet=buying.view(store or self.store,state,{})[1]
        return [row["channels"][0] for row in sheet["items"]]

    def test_expired_listing_stays_distinct_from_interrupted_and_deferred(self):
        rows=[dict(material(n),specs=[]) for n in ("控制板","舵机","线缆")]
        hits=[{"title":"候选 "+str(i),"url":"https://item.taobao.com/item.htm?id="+str(723100+i)}
              for i in range(8)]
        record=self._order(rows,[("控制板",dict(status="results_observed",candidates=hits)),
                                 ("舵机",dict(status="cua_target_changed"))])
        before=deepcopy(record)
        with patch.object(buying,"datetime",wraps=datetime) as clock:
            clock.now.return_value=datetime.now(timezone.utc)+timedelta(minutes=17)
            found,interrupted,waiting=self._channels(record)
        self.assertEqual(before,record)
        self.assertEqual(["candidates","cua_target_changed","deferred"],
                         [v["status"] for v in (found,interrupted,waiting)])
        self.assertEqual([h["url"] for h in hits],[h["url"] for h in found["candidates"]])
        self.assertTrue(all(h["stale"] and h["unfiltered"] for h in found["candidates"]))
        self.assertNotIn("last_status",found)

    def test_history_keeps_selection_on_failure_then_distinguishes_new_results(self):
        row=dict(material("套筒",[ALT]),part="sleeve",specs=[])
        unlocked=dict(row,urls=[])
        first=self._order([row],[("套筒",dict(status="results_observed",
                          candidates=[{"title":"原候选","url":ALT}]))],revision=1,source=0)
        repeat=self._order([unlocked],[("套筒",dict(status="cua_target_changed"))],revision=1)
        original=[deepcopy(first),deepcopy(repeat)]
        second=buying.inherit(repeat,first)
        self.assertEqual(original,[first,repeat])
        self.assertEqual([ALT],second["items"][0]["urls"])
        channel=self._channels(second)[0]
        self.assertTrue(channel["stale"])
        self.assertEqual("cua_target_changed",channel["last_status"])
        self.assertEqual(ALT,channel["candidates"][0]["url"])
        self.assertNotIn("unfiltered",channel["candidates"][0])
        new_url="https://item.taobao.com/item.htm?id=333335"
        third=buying.inherit(self._order([unlocked],[("套筒",dict(status="results_observed",
                             candidates=[{"title":"新候选","url":new_url}]))],revision=1),second)
        refreshed=self._channels(third)[0]
        self.assertNotIn("last_status",refreshed)
        self.assertNotIn("stale",refreshed)
        old,new=refreshed["candidates"]
        self.assertTrue(old["stale"])
        self.assertEqual(ALT,old["url"])
        self.assertEqual({"url":new_url,"title":"新候选","unfiltered":True},new)
        fourth=buying.inherit(self._order([unlocked],[("套筒",dict(status="results_observed",
                              candidates=[{"title":"原候选再现","url":ALT}]))],revision=1),third)
        self.assertEqual([{"title":"原候选再现","url":ALT}],self._channels(fourth)[0]["candidates"])

    def test_full_refresh_due_is_bound_to_row_and_site_and_keeps_past_links(self):
        rows=[dict(material("电机",[ALT]),part=part,specs=[]) for part in ("left","right")]
        rows.append(dict(material("电机支架"),part="mount",specs=[]))
        order=self._order(rows,[("电机",dict(status="results_observed",candidates=[{"title":"旧候选","url":ALT}])),
                                ("电机支架",dict(status="no_results"))])
        order["platforms"].append("JD")
        order["refresh_due"]={buying._binding(row):["Taobao"] for row in order["items"][1:]}
        state={"revision":0,"purchase":order}
        before=deepcopy(order)
        sheet=buying.view(self.store,state,{})[1]
        self.assertEqual(before,order)
        left,right,empty=[row["channels"][0] for row in sheet["items"]]
        self.assertNotIn("last_status",left)
        self.assertNotIn("stale",left)
        self.assertEqual("candidates",right["status"])
        self.assertTrue(right["stale"])
        self.assertEqual("deferred",right["last_status"])
        old=right["candidates"][0]
        self.assertTrue(old["stale"])
        self.assertIn("observed_at",old)
        self.assertEqual(ALT,old["url"])
        self.assertEqual("deferred",empty["status"])
        self.assertTrue(all(row["channels"][1]["status"]=="not_searched" for row in sheet["items"]))
        self.assertIn("next_expiry",sheet)
        order["refresh_due"][buying._binding(order["items"][0])]=["Taobao"]
        self.assertNotIn("next_expiry",buying.view(self.store,state,{})[1])
        del order["refresh_due"]
        _,recovered,empty=self._channels(order)
        self.assertNotIn("stale",recovered)
        self.assertNotIn("last_status",recovered)
        self.assertEqual("no_match",empty["status"])

    def test_refresh_due_does_not_hide_a_new_interruption(self):
        row=dict(material("电机",[ALT]),part="motor",specs=[])
        previous=self._order([row],[("电机",dict(status="results_observed",
                             candidates=[{"title":"旧候选","url":ALT}]))])
        latest=self._order([row],[("电机",dict(status="cua_target_changed"))])
        record=buying.inherit(latest,previous)
        record["refresh_due"]={buying._binding(record["items"][0]):["Taobao"]}
        channel=self._channels(record)[0]
        self.assertTrue(channel["stale"])
        self.assertEqual("cua_target_changed",channel["last_status"])
        self.assertEqual(ALT,channel["candidates"][0]["url"])

    def test_inherited_receipts_are_bound_to_order_rows_revision_and_project(self):
        old=dict(material("阀门",[ALT]),part="inlet",specs=[])
        accepted=dict(old,urls=[])
        other=dict(accepted,part="outlet")
        first=self._order([old],[("阀门",dict(status="results_observed",candidates=[{"title":"进水","url":ALT}]))])
        record=buying.inherit(self._order([other,accepted],revision=1,source=0),first)
        no,yes=self._channels(record)
        self.assertFalse(no["candidates"])
        self.assertEqual([ALT],[x["url"] for x in yes["candidates"]])
        self.assertEqual([],record["items"][0]["urls"])
        self.assertEqual([ALT],record["items"][1]["urls"])
        self.assertFalse(self._channels(record,Store(self.store.base.parent/"unrelated"))[1]["candidates"])
        wrong=deepcopy(record)
        wrong["items"][1]["part"]="motor"
        self.assertFalse(any(c["candidates"] for c in self._channels(wrong)))
        for revision in (-1,1,2,False):
            forged=deepcopy(record)
            forged["history"][0]["source_revision"]=revision
            self.assertFalse(self._channels(forged)[1]["candidates"])
        missing=deepcopy(record)
        del missing["history"][0]["rows"]
        self.assertFalse(self._channels(missing)[1]["candidates"])
        later=buying.inherit(self._order([accepted],revision=2,source=1),record)
        self.assertFalse(self._channels(later)[0]["candidates"])
        other_order=buying.inherit(dict(self._order([accepted]),batch="new"),dict(first,batch="original"))
        self.assertFalse(self._channels(other_order)[0]["candidates"])
        foreign=deepcopy(record)
        foreign["batch"]="foreign"
        self.assertFalse(self._channels(foreign)[1]["candidates"])

    def test_a_new_selection_preserves_only_the_receipted_previous_choice(self):
        unproved="https://item.taobao.com/item.htm?id=238721"
        chosen="https://item.taobao.com/item.htm?id=466480"
        row=dict(material("小型电机",[ALT,unproved]),part="motor",specs=[])
        first=self._order([row],[("小型电机",dict(status="results_observed",
                          candidates=[{"title":"旧候选","url":ALT}]))])
        new=self._order([dict(row,urls=[chosen])],[("小型电机",dict(status="results_observed",
                         candidates=[{"title":"新候选","url":chosen}]))])
        record=buying.inherit(new,first)
        self.assertEqual([chosen],record["items"][0]["urls"])
        channel=self._channels(record)[0]
        fresh,old=channel["candidates"]
        self.assertEqual({"url":chosen,"title":"新候选"},fresh)
        self.assertEqual(ALT,old["url"])
        self.assertTrue(old["stale"])
        self.assertNotIn("unfiltered",old)
        self.assertNotIn(unproved,json.dumps(channel))

    def test_corrupt_historical_cache_and_tampered_receipt_stay_unusable(self):
        row=dict(material("锁片",[ALT]),part="lock",specs=[])
        first=self._order([row],[("锁片",dict(status="results_observed",
                          candidates=[{"title":"候选","url":ALT}]))])
        record=buying.inherit(self._order([dict(row,urls=[])]),first)
        with patch.object(buying,"datetime",wraps=datetime) as clock:
            clock.now.return_value=datetime.now(timezone.utc)+timedelta(hours=1)
            self.assertTrue(self._channels(record)[0]["stale"])
            wrong=deepcopy(record)
            wrong["history"][0]["receipts"][0][1]="0"*64
            self.assertFalse(self._channels(wrong)[0]["candidates"])
            with closing(sqlite3.connect(self.store.meta/"research"/"evidence.sqlite3")) as db, db:
                db.execute("UPDATE observations SET body='{}'")
            self.assertFalse(self._channels(record)[0]["candidates"])

    def test_any_authored_technical_answer_keeps_its_evidence(self):
        text=f"参见[技术资料]({SHEET})"
        status=self.ask("只查接口规格",{"action":"answer","message":text,"purchases":[]})
        self.assertEqual(text,status["message"])
        self.assertIsNone(status["purchase"])


if __name__=="__main__":
    unittest.main()
