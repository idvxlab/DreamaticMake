"""Versioned, read-only evaluation policy and two-level result contracts."""
from typing import Annotated, Literal
from pydantic import Field, model_validator
from element.base.contract import Contract, Sha256
from element.base.frame import Pose, Quaternion
from engine.execution import ExecutionResult
from engine.tools.contracts import CollisionOptions, PoseOptions, TrajectoryCollisionOptions


class LowerIsBetter(Contract):
    best: float = Field(ge=0)
    worst: float = Field(gt=0)

    @model_validator(mode='after')
    def ordered(self):
        if self.worst <= self.best:
            raise ValueError('worst must be greater than best')
        return self


class CommonSpec(Contract):
    id: str | None = Field(default=None, min_length=1, max_length=128)
    scope: tuple[str, ...] = ()
    weight: float = Field(default=1., gt=0)
    hard_gate: bool = True

    @property
    def result_id(self):
        return self.id or self.metric


class CollisionSpec(CommonSpec):
    metric: Literal['collision'] = 'collision'
    options: CollisionOptions = CollisionOptions()


class ClearanceOptions(CollisionOptions):
    minimum_m: float = Field(gt=0)


class ClearanceSpec(CommonSpec):
    metric: Literal['clearance'] = 'clearance'
    options: ClearanceOptions


class TrajectorySpec(CommonSpec):
    metric: Literal['trajectory_collision'] = 'trajectory_collision'
    options: TrajectoryCollisionOptions


class GeometrySpec(CommonSpec):
    metric: Literal['geometry_validity'] = 'geometry_validity'


class MaterialSpec(CommonSpec):
    metric: Literal['material_volume'] = 'material_volume'
    hard_gate: bool = False
    normalization: LowerIsBetter | None = None


class SpaceSpec(CommonSpec):
    metric: Literal['occupied_space'] = 'occupied_space'
    hard_gate: bool = False
    options: PoseOptions = PoseOptions()
    normalization: LowerIsBetter | None = None


class ElectricalSpec(CommonSpec):
    metric: Literal['electrical_rules'] = 'electrical_rules'

    @model_validator(mode='after')
    def whole_project(self):
        if self.scope:
            raise ValueError('Electrical rules currently require the whole project')
        return self


class MotionSpec(CommonSpec):
    metric: Literal['joint_limits'] = 'joint_limits'
    options: PoseOptions = PoseOptions()


class SupplyVoltageSpec(ElectricalSpec):
    metric: Literal['supply_voltage'] = 'supply_voltage'
    ground_pins: dict[str, str] = Field(default_factory=dict)


class GpioBinding(Contract):
    path: tuple[str, ...] = Field(min_length=1, max_length=8)
    pin: str
    peer_pin: str


class ConfigValueCheck(Contract):
    path: tuple[str, ...] = Field(min_length=1, max_length=8)
    expected: int | None = None
    instance: str | None = None
    parameter: str | None = None

    @model_validator(mode='after')
    def one_basis(self):
        if (self.expected is not None) == (self.instance is not None or self.parameter is not None):
            raise ValueError('Choose expected integer or instance/parameter')
        if self.expected is None and not (self.instance and self.parameter):
            raise ValueError('Both instance and parameter are required')
        return self


class GpioMappingSpec(ElectricalSpec):
    metric: Literal['gpio_mapping'] = 'gpio_mapping'
    software_project: str
    config_file: str
    inventory: dict[str, Sha256] = Field(min_length=1, max_length=512)
    numbering: Literal['rp2040_gp'] = 'rp2040_gp'
    bindings: tuple[GpioBinding, ...] = Field(min_length=1, max_length=128)
    values: tuple[ConfigValueCheck, ...] = Field(default=(), max_length=128)


class ChargeCurrentCheck(Contract):
    charger_pin: str
    battery_pin: str
    charger_parameter: str
    battery_parameter: str


class ChargeCurrentSpec(ElectricalSpec):
    metric: Literal['charge_current'] = 'charge_current'
    checks: tuple[ChargeCurrentCheck, ...] = Field(min_length=1, max_length=64)


class LogicSpec(CommonSpec):
    metric: Literal['logic_scenario'] = 'logic_scenario'
    scenario_ref: str = Field(min_length=1)


class PrintSpec(CommonSpec):
    # Printing is opt-in per physical part; do not treat all assembly links as printable.
    scope: tuple[str, ...] = Field(min_length=1, max_length=64)


class PrintGeometrySpec(PrintSpec):
    metric: Literal['print_geometry'] = 'print_geometry'


class OrientedPrintSpec(PrintSpec):
    orientations: dict[str, Quaternion] = Field(min_length=1, max_length=64)

    @model_validator(mode='after')
    def rotations(self):
        for rotation in self.orientations.values():
            Pose(rotation_xyzw=rotation)
        return self


class PrintBuildVolumeSpec(OrientedPrintSpec):
    metric: Literal['print_build_volume'] = 'print_build_volume'
    build_volume_m: tuple[Annotated[float, Field(gt=0)], Annotated[float, Field(gt=0)], Annotated[float, Field(gt=0)]]
    xy_margin_m: float = Field(default=0., ge=0)
    top_margin_m: float = Field(default=0., ge=0)

    @model_validator(mode='after')
    def usable_volume(self):
        x, y, z = self.build_volume_m
        if min(x, y) <= 2 * self.xy_margin_m or z <= self.top_margin_m:
            raise ValueError('Printer margins leave no usable build volume')
        return self


class PrintOverhangSpec(OrientedPrintSpec):
    metric: Literal['print_overhang'] = 'print_overhang'
    hard_gate: bool = False
    max_overhang_from_vertical_deg: float = Field(gt=0, lt=90)
    bed_tolerance_m: float = Field(gt=0, le=.001)
    normalization: LowerIsBetter | None = None


MetricSpec = Annotated[CollisionSpec | ClearanceSpec | TrajectorySpec | GeometrySpec |
    MaterialSpec | SpaceSpec | ElectricalSpec | MotionSpec | LogicSpec | PrintGeometrySpec |
    PrintBuildVolumeSpec | PrintOverhangSpec | SupplyVoltageSpec | GpioMappingSpec |
    ChargeCurrentSpec, Field(discriminator='metric')]


class EvaluationRequest(Contract):
    schema_version: Literal['evaluation_policy/1'] = 'evaluation_policy/1'
    metrics: tuple[MetricSpec, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode='after')
    def unique_ids(self):
        ids = [m.result_id for m in self.metrics]
        if len(set(ids)) != len(ids):
            raise ValueError('Metric result IDs must be unique; use explicit id for repeated metrics')
        return self


class Coverage(Contract):
    expected: int = Field(ge=0)
    evaluated: int = Field(ge=0)
    omissions: tuple[str, ...] = ()

    @model_validator(mode='after')
    def bounded(self):
        if self.evaluated > self.expected:
            raise ValueError('Evaluated coverage exceeds expected coverage')
        return self

    @property
    def complete(self):
        return self.expected > 0 and self.evaluated == self.expected and not self.omissions


Status = Literal['pass', 'fail', 'unknown', 'needs_input', 'unsupported', 'error', 'cancelled']


class MetricResult(Contract):
    id: str
    metric: str
    status: Status
    scalar: float | None = Field(default=None, ge=0, le=1)
    value: float | None = None
    unit: str | None = None
    normalization: dict = Field(default_factory=dict)
    coverage: Coverage
    details: tuple[dict, ...] = ()
    limitations: tuple[str, ...] = ()
    evidence: tuple[ExecutionResult, ...] = ()
    source_map: dict = Field(default_factory=dict)

    @model_validator(mode='after')
    def no_incomplete_score(self):
        if self.scalar is not None and (not self.coverage.complete or self.status not in ('pass', 'fail')):
            raise ValueError('A scalar requires complete coverage and a conclusive model result')
        return self


class EvaluationResult(Contract):
    schema_version: Literal['evaluation_result/1'] = 'evaluation_result/1'
    subject_snapshot_id: Sha256
    policy_hash: Sha256
    policy: EvaluationRequest
    status: Status
    scalar: float | None = Field(default=None, ge=0, le=1)
    scored_weight_fraction: float = Field(ge=0, le=1)
    metrics: tuple[MetricResult, ...]
    limitations: tuple[str, ...] = ('Scores describe declared models and selected scenarios, not manufactured hardware.',)
