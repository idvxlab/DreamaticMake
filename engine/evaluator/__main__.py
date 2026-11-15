"""python -m engine.evaluator PROJECT --config POLICY.json"""
import argparse
import json
import sys
from element.io.load import read_record
from . import EvaluationRequest, evaluate_project


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project')
    parser.add_argument('--config', required=True, help='Explicit evaluation_policy/1 JSON file')
    args = parser.parse_args()
    try:
        policy = EvaluationRequest.model_validate_json(read_record(args.config))
        result = evaluate_project(args.project, policy)
        print(result.model_dump_json(indent=2))
        return 0
    except (ValueError, OSError) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
