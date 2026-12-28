"""Persistent engineering CLI process for a sequence of monitored local requests."""
import io
import json
import os
from pathlib import Path
import runpy
import sys
import traceback
from contextlib import redirect_stdout


def invoke(cli, argv):
    # Use the same CLI parser, exit codes and error responses as a standalone invocation.
    # Imported CAD libraries stay resident. Arguments, stdout and sys.path are per request.
    original_argv, original_path = sys.argv, sys.path[:]
    data = io.BytesIO()
    text = io.TextIOWrapper(data, encoding="utf-8", write_through=True)
    code = 0
    try:
        with redirect_stdout(text):
            sys.argv = [str(cli), *argv]
            runpy.run_path(str(cli), run_name="__main__")
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else int(exc.code is not None)
    except Exception:
        traceback.print_exc(file=sys.stderr)
        code = 1
    finally:
        sys.argv, sys.path[:] = original_argv, original_path
    text.flush()
    return {"stdout": data.getvalue().decode("utf-8"), "exitCode": code}


def main():
    cli = Path(__file__).resolve().parents[2] / "tools" / "zhizao.py"
    # CAD libraries may write progress at native fd 1. Reserve our own descriptor
    # for transport, keeping that output out of the JSON stream.
    with os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8") as wire:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        for line in sys.stdin:
            request = json.loads(line)
            os.environ["ZHIZAO_STAGE_CALL_ID"] = request.get("traceId", "")
            result = invoke(cli, request["argv"])
            wire.write(json.dumps({"id": request["id"], **result}, ensure_ascii=False) + "\n")
            wire.flush()


if __name__ == "__main__":
    main()
