"""Read-only audit of an isolated workbench run. The fixture never supplies CAD edits."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from zhizao import m1, m1_located, m2_interfaces


def inspect(base):
    store=m1.Store(base)
    state=store.read()
    work=state["work"]
    prior=m1.current(store,state)
    stage,report=m1.checked_candidate(store,state)
    assert work["status"]=="waiting" and state["revision"]==23 and report["revision"]==24
    assert work["metrics"]["calls"]==0 and work["metrics"]["builds"]==1
    assert not m1.failures(report) and not report["integration"]["gaps"]
    assert report["trial"]["available"]
    def pair(data):
        return {k[1]:v for k,v in m1_located._seats(data,"servo").items() if k[0]=="shaft_diameter"}
    before,after=pair(prior),pair(report)
    assert after==dict(before,body=dict(before["body"],diameter_mm=12,peer_diameter_mm=13.2))
    proofs=work["fit_changes"]
    assert {r["part"] for r in proofs}=={"body","servo"}
    assert all(r["status"]=="pass" and r["outside_mm3"]<1e-6 and r["missing_mm3"]<1e-6 for r in proofs)
    source=store.folder(state)
    unchanged=[]
    for p in prior["design"]["parts"]:
        pid=p["id"]
        if pid not in ("body","servo"):
            assert (source/(pid+".step")).read_bytes()==(stage/(pid+".step")).read_bytes()
            unchanged.append(pid)
    with ZipFile(stage/"trial.zip") as z:
        files=json.loads(z.read("checksums.json"))["sha256"]
        assert set(files)==set(z.namelist())-{"checksums.json"}
        assert all(sha256(z.read(f)).hexdigest()==h for f,h in files.items())
        book=json.loads(z.read("workshop.json"))
        assert book["physical_status"]=="untested"
        samples=[t["id"] for t in book["tests"] if t["id"].startswith("sample/") and "servo" in t.get("review_sources",[])]
        assert samples
        pin=m2_interfaces.pins(store)["servo"]
        for private in (pin["binding"],json.loads(pin["scope"])["text"],"offline-eval"):
            assert not any(private.encode() in z.read(f) for f in files)
    return dict(checks=Counter(r["status"] for r in report["checks"]),before=before,after=after,proofs=proofs,
                unchanged=unchanged,physical=book["physical_status"],recheck_samples=samples,zip_files=len(files))


if __name__=="__main__":
    print(json.dumps(inspect(sys.argv[1]),ensure_ascii=False))
