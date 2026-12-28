"""Read-only workbench preflight. Never place raw merchant data in a command line."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zhizao import m1, m2_desktop_plan


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--project", required=True, type=Path)
    p.add_argument("--revision", type=int, required=True)
    p.add_argument("--sheet", required=True)
    p.add_argument("--batch-id")
    args = p.parse_args()
    store = m1.Store(args.project.resolve(strict=True))
    with store.lock():
        state = store.read()
        plan = m2_desktop_plan.prepare(store, state, m1.current(store, state), args.revision, args.sheet,
                                       batch_id=args.batch_id)
    plan.pop("sources", None)
    plan.pop("option_references", None)
    print(json.dumps(plan, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
