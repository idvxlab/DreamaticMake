"""Detailed model findings and fixed-policy normalized scalar scores."""
from .contracts import EvaluationRequest, EvaluationResult, MetricResult


def evaluate(context, request):
    from .service import evaluate as run
    return run(context, request)


def evaluate_project(path, request, *, workspace=None):
    from .service import evaluate_project as run
    return run(path, request, workspace=workspace)


__all__ = ['evaluate', 'evaluate_project', 'EvaluationRequest', 'EvaluationResult', 'MetricResult']
