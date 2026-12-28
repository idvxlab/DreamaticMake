"""Edit an active engineering bill in memory. No browser, model or saved project."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from zhizao import m1, m2_fit, m2_loop, m2_order, m2_purchase, m2_sourcing as sourcing, m2_study


def need(n,**updates):
    row=dict(name=f"配套线束{n}",part="",quantity="1套",detail=f"第{n}组附两侧护套和标识贴",
             specs=[dict(value="两芯防反插",basis="design")],specified="",urls=[])
    return {**row,**updates}


class PurchaseRevision(TestCase):
    def setUp(self):
        self.work=dict(revision=7,order_id="same",requests=["仅在淘宝采购"],study_mode=False,layout={"slots":[]})
        self.old=[sourcing.need(need(n),self.work) for n in range(1,17)]
        self.old[0].update(part="pump",specified="Example03",query="原指定泵 Example03",
                           detail="含支架及三根引线",urls=["https://item.taobao.com/item.htm?id=12"])
        self.old[9].update(name="盘头自攻螺钉",quantity="6颗",query="盘头自攻螺钉 PH0",detail="2颗装泵，4颗装盖")
        self.old[14]["detail"]="线各留125mm，不含第16项"
        self.work["source_items"]=self.old
        self.work["sourcing"]={sourcing.key(item):dict(item,attempts=[],
            study=dict(order="same",revision=7,binding=m2_study.binding(item))) for item in self.old}
        self.change=need(10,line=10,name="盘头自攻螺钉",quantity="4颗",detail="四颗仅装盖，头下计长",
                         specs=[dict(basis="design",value="直径2.6mm")])
        self.add=need(17,line=0,name="窄头螺钉",quantity="2颗",detail="两颗装泵，先试拧",
                      specs=[dict(basis="design",value="头径3.8mm")])

    def prepare(self,*items,mode="update"):
        return sourcing.prepare(list(items),self.work,[],False,mode=mode)

    def test_first_binding_of_generic_material_is_not_a_transfer_of_old_receipts(self):
        self.work["layout"]["slots"]=[dict(part="liner")]
        row=need(8,line=8,part="liner")
        bill=self.prepare(row)
        self.assertEqual(bill[7]["part"],"liner")
        self.assertEqual(len(bill),16)
        self.assertFalse(self.old[7]["part"])
        self.assertNotIn(sourcing.key(bill[7]),sourcing.current_rows(dict(self.work,source_items=bill)))
        for edit in (dict(row,part="unknown"),dict(row,name="另一种零件"),dict(row,line=1)):
            with self.assertRaises(ValueError):
                self.prepare(edit)
        with self.assertRaises(ValueError):
            self.prepare(row,need(9,line=9,part="liner"))

    def test_one_line_and_append_preserve_the_other_fifteen_in_place_and_search_only_edits(self):
        before=deepcopy(self.old)
        bill=self.prepare(self.add,self.change)
        self.work["source_items"]=bill
        self.assertEqual(len(bill),17)
        self.assertEqual((bill[9]["quantity"],bill[16]["quantity"]),("4颗","2颗"))
        self.assertEqual(bill[14]["detail"],self.old[14]["detail"])
        self.assertEqual(len(sourcing.current_rows(self.work)),15)
        calls=[]
        def observe(session,state,action,**kwargs):
            args=json.loads(action["calls"][0]["arguments"])
            calls.append(args)
            self.work["tool_history"].append(dict(name="market_search",status="no_match",**args))
        context=dict(items=bill,design={"layout":self.work["layout"]},checks=[],interfaces={},requests=[])
        with patch.object(m1,"current",return_value={}),patch.object(m2_fit,"inputs",return_value=context), \
                patch.object(m2_loop,"tools",side_effect=observe):
            count=sourcing.run(SimpleNamespace(store=None,save=lambda state:None),{"work":self.work},bill)
        self.assertEqual(count,2)
        self.assertEqual([c["query"] for c in calls],[bill[9]["query"],bill[16]["query"]])
        self.assertEqual({c["platform"] for c in calls},{"Taobao"})
        self.assertNotIn("Example03",str(calls))
        self.assertNotIn("护套",str(calls))
        self.assertEqual(self.old,before)
        for n,item in enumerate(self.old):
            if n!=9:
                self.assertEqual(item,bill[n])
                self.assertIn("study",sourcing.current_rows(self.work)[sourcing.key(item)])
        self.assertEqual(json.loads(json.dumps(bill)),list(bill))
        self.assertNotIn("submitted",json.dumps(bill))
        bill[3]["specs"][0]["value"]="修改副本"
        self.assertEqual(before,self.old)

    def test_checkpoint_carries_only_unchanged_unique_row_receipts_in_this_order(self):
        record=dict(items=deepcopy(self.old),platforms=["Taobao"],batch="same",entry=0,
                    revision=7,source_revision=7,receipts=[["old","proof"]],notes=[])
        state=dict(revision=7,purchase=record,entries=[])
        self.work["source_items"]=self.prepare(self.change)
        m2_order.checkpoint(state,self.work)
        current=state["purchase"]
        history,=current["history"]
        self.assertEqual(len(current["items"]),16)
        self.assertEqual(len(history["rows"]),15)
        self.assertNotIn(m2_purchase._binding(self.old[9]),history["rows"])
        self.assertEqual(current["items"][0],record["items"][0])
        self.assertEqual(current["items"][9]["urls"],[])
        self.assertEqual(record["items"],self.old)

    def test_live_ordinal_projection_removes_private_fields_and_does_not_rewrite_order(self):
        self.work["source_items"]=self.prepare(self.add,self.change)
        self.work["source_items"][1].update(line=44,detail="用[说明](https://example.invalid/secret)核对")
        self.work["source_items"][2]["specs"][0]["url"]="https://example.invalid"
        rows=sourcing.current_purchase(self.work,[need(88)])
        self.assertEqual([r["line"] for r in rows],list(range(1,18)))
        self.assertEqual(rows[1]["detail"],"用说明核对")
        self.assertEqual(rows[-1]["name"],self.add["name"])
        self.assertEqual(rows[9]["quantity"],"4颗")
        for field in ("Example03","https://","urls","query","specified"):
            self.assertNotIn(field,str(rows))
        changed=self.prepare(dict(rows[-1],quantity="3颗"))
        self.assertEqual(changed[-1]["quantity"],"3颗")
        self.assertEqual(changed[:16],self.work["source_items"][:16])

    def test_technical_reference_does_not_become_a_pin_or_move_to_a_changed_item(self):
        prior=[dict(self.old[0],reference="[图纸代号](https://example.invalid/page)")]
        shown=sourcing.current_purchase(self.work,prior)
        self.assertEqual(shown[0]["reference"],"图纸代号")
        self.assertNotIn("specified",shown[0])
        self.assertNotIn("reference",self.old[0])
        self.work["source_items"]=self.prepare(dict(shown[0],name="替代水泵",detail="另配端子",specified=""))
        self.assertNotIn("图纸代号",self.work["source_items"][0]["query"])
        self.assertNotIn("reference",sourcing.current_purchase(self.work,prior)[0])

    def test_reject_ambiguous_or_unauthorized_changes_without_mutating_the_live_bill(self):
        before=deepcopy(self.work)
        for items in ([self.change,self.change],[dict(self.change,line=17)],[dict(self.change,line=-1)],
                      [dict(self.change,line=True)],[dict(self.change,part="pump")],
                      [dict(self.add,part="pump")],[dict(self.change,specified="Example03")],
                      [dict(line=10,name="缺少说明")],[need(8)]):
            with self.subTest(items=items),self.assertRaises(ValueError):
                self.prepare(*items)
        self.assertEqual(self.work,before)
        with self.assertRaises(ValueError):
            self.prepare(need(42),mode=None)
        with self.assertRaises(ValueError):
            self.prepare(self.change,mode="delete")
        with self.assertRaises(ValueError):
            self.prepare(*(need(n,line=0) for n in range(33)))

    def test_replace_and_legacy_full_calls_keep_existing_queue_semantics(self):
        self.assertEqual(len(self.prepare(self.add,mode="replace")),1)
        self.assertEqual(len(self.prepare(self.add,mode=None)),17)
        self.assertEqual(len(self.prepare(self.change,mode=None)),16)
        for rows in ([need(n) for n in range(16)],[need(n,line=0) for n in range(16)]):
            self.assertEqual(len(self.prepare(*rows,mode=None)),16)
        self.work["readonly"]=True
        self.assertEqual(len(self.prepare(self.add)),1)
        self.work["requests"]=["整单重查"]
        with self.assertRaisesRegex(ValueError,"整单重查"):
            sourcing.prepare([self.add],self.work,sourcing.current_purchase(self.work,[]),False,mode="replace")

    def test_reorder_then_edit_cannot_overwrite_another_items_ledger_key(self):
        self.work["source_items"]=self.prepare(need(7,line=7),need(1,line=1),mode="replace")
        shown=sourcing.current_purchase(self.work,[])
        self.assertEqual([r["line"] for r in shown],[1,2])
        self.assertEqual([r["name"] for r in shown],["配套线束7","配套线束1"])
        # Historical snapshots could keep the original line on a moved
        # row and no line key at all on the new first entry.
        rows=self.work["source_items"]
        rows[0].pop("line")
        rows[1]["line"]=1
        revised=self.prepare(dict(shown[0],quantity="3套"))
        self.assertNotEqual(sourcing.key(revised[0]),sourcing.key(revised[1]))
        self.assertEqual(revised[1],rows[1])
        self.assertEqual(sourcing.current_purchase(dict(source_items=revised),[])[0]["quantity"],"3套")
