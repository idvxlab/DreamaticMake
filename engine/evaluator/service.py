"""Read-only policy evaluation over a frozen native v3 ToolContext."""
import json
from element.io.records import record_hash
from engine.tools.source import kind, project_context
from . import collision, clearance, trajectory, geometry, material, space, electrical, motion, logic
from . import print_geometry, print_build_volume, print_overhang
from . import supply_voltage, gpio_mapping, charge_current
from .common import Session, unavailable
from .contracts import EvaluationRequest, EvaluationResult
from .normalization import clamp


EVALUATORS = {
    'collision': collision.evaluate, 'clearance': clearance.evaluate,
    'trajectory_collision': trajectory.evaluate, 'geometry_validity': geometry.evaluate,
    'material_volume': material.evaluate, 'occupied_space': space.evaluate,
    'electrical_rules': electrical.evaluate, 'joint_limits': motion.evaluate,
    'logic_scenario': logic.evaluate,
    'print_geometry': print_geometry.evaluate, 'print_build_volume': print_build_volume.evaluate,
    'print_overhang': print_overhang.evaluate,
    'supply_voltage': supply_voltage.evaluate, 'gpio_mapping': gpio_mapping.evaluate,
    'charge_current': charge_current.evaluate,
}


def evaluate(context, request):
    """No model writes, approval decisions, implicit goals or firmware claims."""
    if not isinstance(request, EvaluationRequest):
        request = EvaluationRequest.model_validate_json(json.dumps(request, allow_nan=False))
    session = Session(context)
    results = []
    for spec in request.metrics:
        if context.cancelled():
            result = unavailable(spec, 'Evaluation cancelled', status='cancelled')
        elif kind(context.source) != 'design_v3':
            result = unavailable(spec, 'Evaluator v1 requires a native DesignPackageV3', status='unsupported')
        else:
            try:
                result = EVALUATORS[spec.metric](spec, session)
            except NotImplementedError as error:
                result = unavailable(spec, str(error), status='unsupported')
            except ImportError as error:
                result = unavailable(spec, str(error), status='unsupported')
            except ValueError as error:
                result = unavailable(spec, str(error))
            except OSError as error:
                result = unavailable(spec, str(error), status='error')
        if any(e.subject_snapshot_id != context.snapshot_id for e in result.evidence):
            raise ValueError('Evaluation evidence belongs to another design snapshot')
        results.append(result)
    # Rescale weights first to avoid overflow for otherwise valid finite policy inputs.
    scale = max(s.weight for s in request.metrics)
    weights = [s.weight / scale for s in request.metrics]
    total = sum(weights)
    scored = sum(w for w, r in zip(weights, results) if r.scalar is not None)
    scalar = None
    if all(r.scalar is not None for r in results):
        scalar = clamp(sum(w * r.scalar for w, r in zip(weights, results)) / total)
        if any(s.hard_gate and r.status == 'fail' for s, r in zip(request.metrics, results)):
            scalar = 0.
    status = 'fail' if any(r.status == 'fail' for r in results) else (
        'pass' if all(r.status == 'pass' for r in results) else 'unknown')
    return EvaluationResult(subject_snapshot_id=context.snapshot_id,
        policy_hash=record_hash(request, 'evaluation-policy-v1'), policy=request, status=status,
        scalar=scalar, scored_weight_fraction=clamp(scored / total), metrics=tuple(results))


def evaluate_project(path, request, *, workspace=None):
    return evaluate(project_context(path, workspace=workspace), request)
