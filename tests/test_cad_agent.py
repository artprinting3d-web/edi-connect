from printerp_bridge.cad_agent import (
    build_cad_messages,
    extract_scad,
    format_dfam_guidance,
    load_dfam_rules,
)


def test_extract_scad_from_code_block():
    txt = "Ето модела:\n```openscad\ncube([10,10,10]);\n```\nГотово."
    assert extract_scad(txt) == "cube([10,10,10]);"


def test_extract_scad_plain_fallback():
    assert "cube" in extract_scad("cube([1,1,1]);")


def test_format_dfam_guidance_uses_rule_ids_not_memorized():
    rules = [{
        "id": "dfam.fdm.wall_thickness", "parameter": "wall_thickness",
        "constraint": {"op": ">=", "value": 0.8, "unit": "mm"}, "rationale": "2 perimeters",
    }]
    g = format_dfam_guidance(rules)
    assert "dfam.fdm.wall_thickness" in g   # rule id, не наизуст
    assert "0.8mm" in g and ">=" in g


def test_format_dfam_guidance_empty_defers_to_gate():
    g = format_dfam_guidance([])
    assert "dfam_gate" in g or "недостъпен" in g


def test_build_messages_injects_dfam_from_rules():
    rules = [{
        "id": "dfam.fdm.overhang_angle", "parameter": "overhang_angle",
        "constraint": {"op": "<=", "value": 45, "unit": "deg"}, "rationale": "45 от вертикалата",
    }]
    msgs = build_cad_messages("държач за телефон", rules=rules)
    assert msgs[0]["role"] == "system"
    assert "dfam.fdm.overhang_angle" in msgs[0]["content"]  # праговете влизат в системата
    assert "държач за телефон" in msgs[1]["content"]


def test_loads_real_rules_core():
    # Реалният rules/dfam/fdm.json е до repo-то → трябва да зареди правила с constraint value.
    rules = load_dfam_rules()
    assert isinstance(rules, list)
    if rules:  # ако пътят е намерен (в HUB layout-а)
        assert any(r.get("constraint", {}).get("value") is not None for r in rules)
