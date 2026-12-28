"""Replay the two registered consultation snapshots with both prompts on one local Codex app-server."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from zhizao.capabilities import catalog
from zhizao.codex_backend import plan_json
from zhizao.planner import instruction_files, SCHEMA
from zhizao.reuse import digest, file_hash


def run(fixture):
    options = catalog()
    full = ("prompts/system.md", "AGENTS.md", "prompts/recipe.md")
    sources = {name: (ROOT / name).read_text("utf-8") for name in full}
    os.environ["ZHIZAO_CODEX_MODEL"] = fixture["model"]
    executable = shutil.which("codex.exe" if os.name == "nt" else "codex")
    assert executable
    output = {"model": fixture["model"], "prompt_files_sha256": {k: file_hash(ROOT / k) for k in full},
              "criteria": ["前两轮均保持咨询，不输出建模规格。", "首轮区分孔内径、轴外径和待确认的 28。",
                           "次轮保留已知孔径和厚度，说明应量轴的哪一段，以及卡尺用法和重复取向。"],
              "cases": []}
    for i, case in enumerate(fixture["cases"]):
        question, context = case["request"], case["context"]
        assert digest(options) == case["catalog_sha256"], "The engineering catalog has changed."
        lean = instruction_files(question, context)
        assert lean == full[:2], "This consultation no longer matches the abbreviated prompt."
        user = json.dumps({"catalog": options, "project": context, "user_message": question},
                          ensure_ascii=False, separators=(",", ":"))
        result = {k: case[k] for k in ("request", "context", "catalog_sha256")}
        result.update(payload_sha256=digest(user), responses={})
        arms = [("full", full), ("consultation", lean)]
        for arm, files in (arms if i == 0 else reversed(arms)):
            start = perf_counter()
            instructions = "\n\n".join(sources[f] for f in files)
            # The real backend checks all applicable rate-limit windows before starting each turn.
            data, metrics = plan_json(executable, instructions, user, SCHEMA)
            elapsed = round(perf_counter() - start, 3)
            assert metrics["model"] == fixture["model"]
            result["responses"][arm] = {"calls": 1, "elapsed_s": elapsed, "metrics": metrics, "decision": data}
            print(f"case {i+1}, {arm}: {metrics['usage']['input_tokens']} input tokens, {elapsed}s",
                  file=sys.stderr, flush=True)
        output["cases"].append(result)
    output["observed_totals"] = {}
    for arm in ("full", "consultation"):
        turns = [c["responses"][arm] for c in output["cases"]]
        totals = {"calls": len(turns)}
        for key in ("input_tokens", "cached_input_tokens", "output_tokens"):
            totals[key] = sum(r["metrics"]["usage"][key] for r in turns)
        totals["wall_s"] = round(sum(r["elapsed_s"] for r in turns), 3)
        output["observed_totals"][arm] = totals
    return output


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("fixture", type=Path, nargs="?", default=ROOT / "evaluations/measurement-prompts.json")
    args.add_argument("--out", type=Path, required=True)
    parsed = args.parse_args()
    result = run(json.loads(parsed.fixture.read_text("utf-8-sig")))
    parsed.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
