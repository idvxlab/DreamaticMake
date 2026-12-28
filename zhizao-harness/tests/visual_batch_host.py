"""Isolated two-line order. Scripted decisions unless a native model test opts in."""
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from PIL import Image

from visual_extension_host import bridge, live, m1, m2_purchase
from zhizao import codex_backend, m2_visual_agent, m2_visual_receipt as receipts


ROWS = [
    ("微型电机", "motor", 12, "标准款 12V", "2312", "20*30*40mm"),
    ("微型水泵", "pump", 5, "小型款 5V", "5105", "15*16*18mm"),
]


def main():
    restart = "--restart" in sys.argv
    empty = "--empty" in sys.argv
    continuous = "--continuous" in sys.argv
    real = "--real-model" in sys.argv
    if real:
        assert continuous and not restart and not empty
        assert all(os.environ.get(k)=="1" for k in
                   ("ZHIZAO_TEST_REAL_VISUAL","ZHIZAO_NATIVE_EXTENSION_TEST","ZHIZAO_NATIVE_CONTINUOUS"))
        assert os.environ["ZHIZAO_LIVE_RESEARCH"]=="0" and codex_backend.quota_floor()>=50
        assert codex_backend.configured_model()=="gpt-6.3-astra" and codex_backend.REASONING_EFFORT=="high"
    with TemporaryDirectory() as tmp:
        store = m1.Store(Path(tmp) / "batch-fixture")
        state = store.read()
        items = [dict(name=name, query=f"{name} {v}V", part=part, quantity="1 件", detail="待确认",
                      specified="", urls=[], specs=[dict(value=f"{v}V供电", basis="user")])
                 for name, part, v, *_ in ROWS]
        state["purchase"] = dict(revision=0, source_revision=0, platforms=["JD"], batch="b"*32,
                                 entry=0, items=items, receipts=[], notes=[])
        store.save(state)
        before = store.path.read_bytes()
        sheet = m2_purchase.view(store, store.read(), {})[1]["id"]
        queries = [item["query"] for item in items]
        calls, runs = [], []
        choices=[[],[]]

        def decide(request, png):
            index = queries.index(request["query"])
            voltage = ROWS[index][2]
            assert request["requirements"] == [f"工作电压={voltage} V"]
            assert all(word not in str(request) for word in
                       [queries[1-index], "item.jd.com", "隐私", "产品尺寸", "20*30", "15*16"])
            with Image.open(BytesIO(png)) as im:
                assert im.size == (960, 600)
                assert im.convert("RGB").getpixel((825, 515)) == (255, 255, 255)
                if real:
                    assert im.convert("L").getextrema()[0]<180
            if real:
                # No fixture actions or option labels are passed to the model.
                # Assert row isolation using only its own prior decisions.
                past=choices[index]
                assert not runs and len(past)<9
                assert [s["action"] for s in request["previous"]]==past[-6:]
                if not past:
                    assert not any(request.get(k) for k in
                                   ("same_public_image","variant_review","selection_feedback","section_read"))
                assert not any(row[3] in str(request) for row in ROWS)
                live.log(batch_capture=dict(line=index+1,query=request["query"],step=len(past)+1,
                    prior=len(request["previous"]),hint=request.get("variant_review"),frame=sha256(png).hexdigest()))
                decision,metrics=m2_visual_agent.model(request,png)
                assert metrics["model"]=="gpt-6.3-astra" and metrics["effort"]=="high"
                calls.append(index)
                past.append(decision["action"])
                live.log(batch_inference=dict(line=index+1,step=len(past),action=decision["action"],
                       **{k:metrics.get(k) for k in ("model","effort","backend","quota_before","usage")}))
                return decision,metrics
            # Use different positions on the second list and detail pages.
            actions = [("input_query", 110, 108), ("click", 345, 108),
                       ("click", 133 + 300 * index, 110), ("click", 135 + 300 * index, 111),
                       ("read_section", 0, 0)]
            step = len(request["previous"])
            assert step == calls.count(index), "previous actions leaked across lines"
            assert [v["action"] for v in request["previous"]] == [a[0] for a in actions[:step]]
            action, x, y = actions[step]
            calls.append(index)
            if empty and index == 0 and step == 2:
                assert "section_read" not in request
                return dict(action="stop", state="empty", x=0, y=0, quotes=[], variant=""), {}
            if action == "read_section":
                assert request["section_read"]
            return dict(action=action, state="ready", x=x, y=y, quotes=[],
                        variant=f"{voltage}V" if action == "read_section" else ""), {}

        def launch(port):
            print(json.dumps(dict(port=port, attempt=len(runs))), flush=True)

        bridge._launch = launch

        def run():
            calls.clear()
            result = live.batch_review(store, revision=0, sheet_id=sheet, indices=[0, 1],
                                       serve=bridge.serve_extension, limit=9 if real else 6, decide=decide,
                                       catalog=False,continuous=continuous and not runs)
            assert store.path.read_bytes() == before, "main state / purchase history changed"
            assert result["status"] == "batch"
            runs.append(dict(calls=calls.copy(), attempted=result["attempted"],
                             total=result["total"], versions=result["versions"], empty=result.get("empty", [])))

        run()
        first = receipts._receipt(store, 0)
        if empty:
            assert first is None and receipts._receipt(store, 0, catalog=True) is None
            assert calls == [0]*3 + [1]*5 and runs[0]["total"] == runs[0]["attempted"] == 2
            assert runs[0]["empty"] == [0] and set(runs[0]["versions"]) == {"1"}
        elif restart:
            assert first and json.loads(first)["target"]["line"] == 1
            assert set(runs[0]["versions"]) == {"0"} and receipts._receipt(store, 1) is None
            assert calls == [0]*5 + [1]
            run()
            assert calls == [1]*5 and runs[-1]["total"] == runs[-1]["attempted"] == 1
            assert set(runs[-1]["versions"]) == {"1"}
            assert first == receipts._receipt(store, 0), "resuming rewrote the accepted first row"
        else:
            if real:
                assert calls==sorted(calls)
                for actions in choices:
                    assert 5<=len(actions)<=9 and "input_query" in actions and actions.count("click")>=3
                    assert actions[-1]=="read_section"
            else:
                assert calls == [0]*5 + [1]*5
            assert runs[0]["total"] == runs[0]["attempted"] == 2
            assert set(runs[0]["versions"]) == {"0", "1"}

        view = m2_purchase.view(store, store.read(), {})[1]
        assert view["id"] == sheet
        proofs = []
        for index, (_, _, voltage, variant, sku, size) in enumerate(ROWS):
            if empty and index == 0:
                assert not view["items"][0].get("visual_review")
                continue
            data = json.loads(receipts._receipt(store, index))
            claims, _ = receipts._claims(data)
            candidate = view["items"][index]["visual_review"]
            assert data["target"]["line"] == index + 1 and data["target"]["sheet"] == sheet
            assert candidate["retained"] and candidate["status"] == "candidate"
            assert candidate["version"] == data["version"] == runs[index if restart else 0]["versions"][str(index)]
            assert candidate["link"] == claims["link"] == f"https://item.jd.com/{sku}.html"
            assert candidate["variant"] == claims["variant"] == variant
            assert candidate["quotes"] == claims["quotes"] == [f"工作电压：{voltage}V", "产品尺寸：" + size]
            assert receipts._receipt(store, index, catalog=True) is None
            assert candidate["review"]["status"]=="blocked"
            proofs.append(dict(line=index+1, variant=variant, link=claims["link"], scope=data["scope"],
                               digest=data["frame_sha256"], version=data["version"],quotes=claims["quotes"],
                               review=candidate["review"]["status"]))
        if empty:
            # An empty observation can advance this pass, but must not be
            # promoted into a lasting result or hide the row from a future run.
            retry = live.Batch(store, 0, sheet, [0, 1], 6, decide, None)
            assert retry.queries == (queries[0],)
            assert store.path.read_bytes() == before
        else:
            assert all(proofs[0][key] != proofs[1][key] for key in ("scope", "digest", "version"))
            bridge._launch = lambda _: (_ for _ in ()).throw(AssertionError("all rows are already verified"))
            run()
            assert not calls and not runs[-1]["versions"] and runs[-1]["attempted"] == 0
        print(json.dumps(dict(batch_test=True,unchanged=True,proofs=proofs,runs=runs,
                              real=real,continuous=continuous)),flush=True)


if __name__ == "__main__":
    main()
