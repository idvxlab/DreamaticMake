"""Use the existing tool lifecycle and hash-verified registered artifacts."""
import base64
import json
import uuid
from engine.execution import ExecutionResult
from engine.tools import ToolRequest, prepare, run
from engine.tools.host import artifact
from engine.tools.source import kind
from .contracts import Coverage, MetricResult


class Session:
    def __init__(self, context):
        self.context = context
        self.cache = {}

    def tool(self, tool, operation, scope=(), options=None, scenario_ref=None):
        options = options or {}
        key = json.dumps([tool, operation, scope, options, scenario_ref], sort_keys=True)
        if key not in self.cache:
            request = ToolRequest.model_validate_json(json.dumps({
                'request_id': str(uuid.uuid4()), 'tool_id': tool, 'operation': operation,
                'snapshot_id': self.context.snapshot_id, 'source_kind': kind(self.context.source),
                'scope': scope, 'options': options, 'scenario_ref': scenario_ref}))
            job = prepare(request, self.context)
            result = run(job, self.context)
            self.cache[key] = (job, result)
        return self.cache[key]

    def data(self, result, field):
        item = next((a for a in result.artifacts if a['path'] == f'artifacts/{field}.json'), None)
        if item is None:
            return []
        registered = artifact(self.context, result.evidence['run_id'], item['id'])
        return json.loads(base64.b64decode(registered['data_base64'], validate=True))


def evidence(result):
    return ExecutionResult.model_validate_json(json.dumps(result.evidence))


def omissions(result):
    return tuple(sorted({s for c in result.coverage_items for s in c.get('omissions', [])}))


def unavailable(spec, message, *, status='needs_input', evidence_items=(), details=()):
    return MetricResult(id=spec.result_id, metric=spec.metric, status=status,
        coverage=Coverage(expected=0, evaluated=0, omissions=(message,)),
        details=details or ({'code': 'evaluation.' + status, 'message': message},), evidence=evidence_items)


def tool_failure(spec, job, result):
    if result.evidence['execution'] == 'completed':
        return None
    status = {'unsupported': 'unsupported', 'cancelled': 'cancelled'}.get(result.evidence['execution'], 'error')
    if job.status in ('needs_input', 'invalid'):
        status = 'needs_input'
    return unavailable(spec, '; '.join(job.requirements) or 'Tool execution did not complete',
        status=status, evidence_items=(evidence(result),), details=tuple(result.findings))


def make(spec, *, coverage, status, scalar=None, value=None, unit=None,
         normalization=None, details=(), limitations=(), evidence_items=(), source_map=None):
    if not coverage.complete:
        scalar = None
        if status == 'pass':
            status = 'unknown'
    return MetricResult(id=spec.result_id, metric=spec.metric, status=status, scalar=scalar,
        value=value, unit=unit, normalization=normalization or {}, coverage=coverage,
        details=tuple(details), limitations=tuple(limitations), evidence=tuple(evidence_items), source_map=source_map or {})
