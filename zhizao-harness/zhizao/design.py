"""Parameter contract shared by the planner, engineering tools, and UI. Units are mm."""

import math
from copy import deepcopy


def dimension(default, lower, upper, description):
    return dict(type="number", default=default, min=lower, max=upper, unit="mm", description=description)


_CATALOG = {
    "stepper_slide": {
        "description": "京东物料的桌面空载滑台，用5 V步进电机、曲柄槽和USB控制板往返。",
        "parameters": {"travel": dimension(32, 8, 32, "两实测端点之间的水平行程")},
    },
    "plate": {
        "description": "独立四孔安装板；以中心对称矩形孔距定位，不假定外接设备。",
        "parameters": {
            "width": dimension(70, 12, 240, "板宽 X"),
            "height": dimension(50, 12, 240, "板长 Y"),
            "thickness": dimension(4, 1.2, 20, "板厚 Z"),
            "pitch_x": dimension(56, 5, 230, "同一行的左右孔中心距"),
            "pitch_y": dimension(36, 5, 230, "同一列的前后孔中心距"),
            "hole_d": dimension(3.4, 1.8, 12, "通孔直径"),
        },
    },
    "fan_duct": {
        "description": "40 mm 风扇转接风道，四孔法兰、偏心矩形出口和固定电压三针风扇。非手持整机。",
        "parameters": {
            "fan_pitch": dimension(32, 24, 34, "正方形安装孔中心距；除32以外须用户实测确认"),
            "outlet_width": dimension(24, 10, 45, "出口内宽 X"),
            "outlet_height": dimension(12, 5, 30, "出口内高 Y"),
            "length": dimension(35, 20, 100, "从法兰外表面至出口的高度"),
            "offset": dimension(8, -25, 25, "出口中心相对入口的 X 偏移，可为负"),
            "wall": dimension(2, 1.2, 3, "设计侧壁水平截面厚度"),
        },
    },
    "linear_axis": {
        "description": "桌面水平直线滑台。选用50 mm RC型电动推杆、打印滑道与滑块、6通道USB控制板，指定可用行程。",
        "parameters": {
            "travel": dimension(35, 5, 46, "实际指令行程；50 mm执行器两端各留至少2 mm"),
            "clearance": dimension(0.35, 0.15, 1.0, "滑块每侧与打印侧轨之间的间隙"),
        },
    },
}


def catalog():
    return deepcopy(_CATALOG)


def normalize(kind, params=None):
    if kind not in _CATALOG:
        raise ValueError(f"未知机型 {kind!r}，支持 {', '.join(_CATALOG)}")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ValueError("params 须为参数名到数值的映射")
    spec = _CATALOG[kind]["parameters"]
    unknown = set(params).difference(spec)
    if unknown:
        raise ValueError("未知尺寸 " + ", ".join(sorted(unknown)))
    p = {}
    for name, field in spec.items():
        value = params.get(name, field["default"])
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{name} 需要有限数值（mm）")
        if not field["min"] <= value <= field["max"]:
            raise ValueError(f"{name} 需要在 {field['min']}–{field['max']} mm 内，收到 {value}")
        p[name] = float(value)
    if kind == "plate":
        for size, pitch in (("width", "pitch_x"), ("height", "pitch_y")):
            if p[size] - p[pitch] - p["hole_d"] < 3:
                raise ValueError(f"{size} 太小：{pitch} 加孔径后，每边至少再留 1.5 mm 板料。")
        if min(p["pitch_x"], p["pitch_y"]) < p["hole_d"] + 1.5:
            raise ValueError("相邻通孔之间的板料不足 1.5 mm。")
    return p
