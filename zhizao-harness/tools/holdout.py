"""Run the four pre-registered natural-language cases through one real DSH host."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from time import monotonic, strftime


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT/"evaluations/holdout-cases.json"


def dump(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")


def run(destination, mode="initial"):
    recover = mode == "recover"
    recheck = mode == "recheck"
    cold_replay = mode == "first-turn"
    if mode == "initial":
        destination.mkdir(parents=True,exist_ok=False)
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    digest = hashlib.sha256(CASES.read_bytes()).hexdigest()
    quota = subprocess.run(["node","tools/usage.cjs"],cwd=ROOT,capture_output=True,text=True,encoding="utf-8",check=True)
    prefix = {"initial":"","recover":"recovery-","recheck":"recheck-","first-turn":"first-turn-"}[mode]
    dump(destination/(prefix+"registration.json"),{"protocol":cases["protocol"],"sha256":digest,"started":strftime("%Y-%m-%dT%H:%M:%S%z"),
                                        "remaining":json.loads(quota.stdout)["remaining"]})
    with (destination/(prefix+"host.ndjson")).open("w",encoding="utf-8") as log:
        host = subprocess.Popen(["node","tools/dsh-run.cjs","--serve"],cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                stderr=log,text=True,encoding="utf-8")
        try:
            for case in cases["cases"]:
                folder = destination/case["id"]
                if cold_replay:
                    if case["id"] != "inventory-after-print":
                        continue
                    folder = destination/"fresh-first-turn"/case["id"]
                    folder.mkdir(parents=True,exist_ok=False)
                    messages = case["utterances"][:1]
                elif recheck:
                    # Fresh DSH worker on the original projects. Replay only the
                    # defective inventory intent and the original slide-fit job.
                    if case["id"] == "inventory-after-print":
                        messages = case["utterances"][2:]
                    elif case["id"] == "guide-pin":
                        messages = case["utterances"]
                    else:
                        continue
                elif recover:
                    if case["id"] != "inventory-after-print":
                        continue
                    initial = json.loads((folder/"tour.json").read_text(encoding="utf-8"))
                    if initial[0]["response"].get("status") != "clarify":
                        raise ValueError("该补充对话仅适用于首次请求被要求澄清。")
                    messages = ["哦，安装框和手柄连成一个打印件就行。成品模块我还没挑，你替我选带双面网的 USB 款，"
                                "配外置移动电源，长度和宽度按我刚说的。现在出图吧。", *case["utterances"][1:]]
                else:
                    folder.mkdir()
                    messages = case["utterances"]
                results = []

                def call(label, args):
                    message = {"id":case["id"]+"-"+label,"argv":["--project",str(folder),*args]}
                    start = monotonic()
                    host.stdin.write(json.dumps(message,ensure_ascii=False)+"\n")
                    host.stdin.flush()
                    packet = json.loads(host.stdout.readline())
                    if packet.get("id") != message["id"]:
                        raise RuntimeError("DSH 响应与当前请求不一致")
                    data = json.loads(packet["stdout"]) if packet.get("stdout") else {"error":packet.get("error")}
                    event_path = folder/".zhizao/events.jsonl"
                    latest = json.loads(event_path.read_text(encoding="utf-8").splitlines()[-1]) if event_path.is_file() else {}
                    results.append({"label":label,"args":args,"callId":packet.get("callId"),"exitCode":packet.get("exitCode"),
                                    "elapsedMs":packet.get("elapsedMs"),"wallS":round(monotonic()-start,3),
                                    "response":data,"lastEvent":latest})
                    dump(folder/(prefix+"tour.json"),results)
                    print(case["id"],label,data.get("status"),data.get("revision"),flush=True)
                    return data

                for i, message in enumerate(messages,1):
                    data = call(f"turn-{i}",["run",message])
                    if "已停止新模型调用" in str(data.get("message","")):
                        raise RuntimeError("Codex 剩余用量触及停止条件")
                    if not recheck and case["id"] == "inventory-after-print" and i == 1 and not data.get("delivery"):
                        break
                state = call("status",["status"])
                if state.get("delivery"):
                    call("verify",["verify"])
                    browser = subprocess.run(["node","tools/check-delivery.cjs",str(folder)],cwd=ROOT,capture_output=True,
                                             text=True,encoding="utf-8",timeout=55)
                    dump(folder/(prefix+"browser.json"),{"exitCode":browser.returncode,"stdout":browser.stdout,"error":browser.stderr})
        finally:
            host.stdin.close()
            try:
                host.wait(timeout=12)
            except subprocess.TimeoutExpired:
                host.kill()
                host.wait()
    print(destination)


if __name__ == "__main__":
    mode = {"--continue-inventory":"recover","--post-fix":"recheck","--repeat-first":"first-turn"}.get(sys.argv[2],"initial") if len(sys.argv)>2 else "initial"
    run(Path(sys.argv[1]).resolve() if len(sys.argv)>1 else ROOT/".runs"/("holdout-"+strftime("%Y%m%d-%H%M%S")),mode)
