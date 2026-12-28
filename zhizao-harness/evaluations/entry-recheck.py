"""Check a good external route and a design that needs another decision on disposable copies."""
import json
from pathlib import Path
from runpy import run_path
import sys
from zipfile import ZipFile

verify=run_path(str(Path(__file__).with_name("reserve-recheck.py")))["verify"]


def main(folder,source):
    root,source=Path(folder).resolve(),Path(source).resolve()
    if root==source or source in root.parents:
        raise ValueError("请使用工程目录以外的新验收目录")
    root.mkdir(parents=True)
    results=[]
    for key in ("flipper-1221","foam-1222","lop-1222"):
        row=verify(source/key,root,expected_task="head_seat/" if key=="flipper-1221" else None)
        if key=="flipper-1221":
            task,=row["tasks"]
            assert set(task["parts"])=={"body","back","servo"}
            assert "第 10 项" in task["action"] and task["summary"].count("0.2 mm")==2
        else:
            with ZipFile(root/row["package"]) as z:
                data=json.loads(z.read("workshop.json"))
                steps=data["walkthrough"]["steps"]
                row["routes"]=[{"step":i,"part":s["part"],"entry":s["entry_mm"],"via":s["offset_mm"],
                                 "action":s["action"]} for i,s in enumerate(steps,1) if s.get("entry_mm")]
                text=z.read("workshop.md").decode()
                assert all(r["action"] in text for r in row["routes"])
                if key=="foam-1222":
                    assert [(r["part"],r["entry"],r["via"]) for r in row["routes"]]==[
                        ("nut",[0,0,-44],[0,0,-35]),("horn",[10,0,12.5],[10,0,0])]
                    bill=z.read("purchase.csv").decode("utf-8-sig").splitlines()[2]
                    assert "峰值电流≤1.3 A" in bill and "1.5A" not in bill
                    assert any("先接线再贴" in n for n in steps[6]["notes"])
                else:
                    assert not row["routes"]
        results.append(row)
        (root/"results.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf8")
        print(row["project"],row["revision"],row["seconds"],row.get("package","blocked"),flush=True)


if __name__=="__main__":
    main(*sys.argv[1:])
