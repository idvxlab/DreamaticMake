"""Sequential trial, never touching external stores. The same semantic choices
are executed again by other drivers. Run only in an unlocked, idle desktop.
"""
from pathlib import Path
import argparse
import json
import os
import secrets
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from evaluations.desktop_routes import WORK,run_one

PRIMARY=[("native","servo","a"),("hcu","board","b"),("cuadriver","cable","a"),
         ("native","bearing","b"),("hcu","power","a")]
ROUTES=("native","hcu","cuadriver")


def matrix():
    for original,case,layout in PRIMARY:
        for route in (original,*(r for r in ROUTES if r!=original)):
            yield route,case,layout,"normal","model" if route==original else "reuse"
    for mode in ("challenge","scroll","missing","conflict"):
        for route in ROUTES:
            policy="mixed" if route=="native" and mode in ("missing","conflict") else "reuse"
            yield route,"servo","a",mode,policy


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--replay",action="store_true",help="Only use existing semantic decisions. Never call the model.")
    cli.add_argument("--previous",action="append",default=[],help="Also count completed records in these previous batch directories.")
    args=cli.parse_args()
    os.environ['ZHIZAO_QUOTA_MIN']=str(max(62,int(os.environ.get('ZHIZAO_QUOTA_MIN','62'))))
    batch=secrets.token_hex(5)
    print(batch,flush=True)
    prev=[WORK/"reports"/p for p in args.previous]
    for route,case,layout,mode,policy in matrix():
        name="-".join([route,case,layout,mode])+".json"
        if any((p/name).is_file() and json.loads((p/name).read_text(encoding='utf8')).get('state')
               in ('candidate','handoff','conflict','insufficient') for p in prev):
            continue
        record=run_one(route,case,layout,mode,batch,"reuse" if args.replay else policy)
        if (record.get("reason") in ("focus_changed","user_input","wrong_window","obscured","pointer_moved")
                or record.get("error") in ("QuotaUnavailable","Unavailable","_Dispatched")):
            print("Stopped at user input or unavailable model. No further desktop work.",flush=True)
            return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
