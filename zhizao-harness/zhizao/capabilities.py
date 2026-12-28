"""Dispatch a design to a reusable catalogue, a declarative assembly, or an upstream release."""
from . import design
from .handheld import PARAMETERS as HANDHELD_PARAMETERS
from .recipe import normalize_recipe


def catalog():
    items = design.catalog()
    items["recipe"] = {"description": "自定义零件装配。支持方块、圆柱、多截面放样、开槽、通孔、法兰、平移及单转轴运动，支持成品低压直流模块接线核对。",
                       "parameters": {}, "input": "recipe_json"}
    items["reference_printer"] = {"description": "原版 Voron V0.2r1 自制 3D 打印机。以锁定的上游发行版、清单和手册交付。",
                                 "parameters": {}}
    items["handheld_fan"] = {"description": "握在手里吹风，握把与四孔风扇安装框为同一个可打印实体，只需一份 STL。复用 50 mm 成品 USB 风扇、前后护网、线控开关、外部 USB-A 5 V 电源。无需焊接。",
                             "parameters": HANDHELD_PARAMETERS.copy()}
    return items


def normalize(kind, params):
    if kind == "handheld_fan":
        from .handheld import normalize_handheld
        return normalize_handheld(params)
    if kind == "recipe":
        return normalize_recipe(params)
    if kind == "reference_printer":
        if params:
            raise ValueError("上游版本的固定设计不能直接改尺寸，请说明定制需求。")
        return {}
    return design.normalize(kind, params)


def build(kind, params, destination):
    if kind == "handheld_fan":
        from .handheld import build_handheld
        return build_handheld(params, destination)
    if kind == "reference_printer":
        from .reference import build_reference
        return build_reference(destination)
    if kind == "recipe":
        from .recipe import build_recipe
        return build_recipe(params, destination)
    from .cad import build as build_catalog
    return build_catalog(kind, params, destination)
