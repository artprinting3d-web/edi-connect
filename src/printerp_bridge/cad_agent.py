"""
Агентски CAD агент (услуга „Дизайн от идея", Фаза 2 — срез 1).

Оркестрира ДОКАЗАНИЯ pipeline от PlanetDrive експеримента + LLM за бриф→OpenSCAD:
    бриф → LLM (по AGENT-CAD-PROTOCOL) → .scad → openscad → STL
         → manifold gate → рендери ≥3 → (одобрение на Краси) → клиент

Честно: LLM→CAD е ненадеждно (Закон 15: self-validation ~64%). Затова НЕ доставяме
директно — gates (manifold + DFAM) + рендери + РЪЧНО одобрение на Краси го хващат.
Този модул е генериращата половина; независимата верификация е отделен pass (Закон 15).

Конфигурация (env):
    EF_CAD_LLM_URL    OpenAI-съвместим base (default OpenRouter)
    EF_CAD_LLM_KEY    API ключ
    EF_CAD_LLM_MODEL  модел (default anthropic/claude-sonnet-5)
    EF_OPENSCAD_BIN   openscad CLI (default 'openscad')

CLI: python -m printerp_bridge.cad_agent "държач за телефон, за кола, гнездо за кабел" --out ./job
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import requests

LLM_URL = os.environ.get("EF_CAD_LLM_URL", "https://openrouter.ai/api/v1").rstrip("/")
LLM_KEY = os.environ.get("EF_CAD_LLM_KEY", "")
LLM_MODEL = os.environ.get("EF_CAD_LLM_MODEL", "anthropic/claude-sonnet-5")
OPENSCAD_BIN = os.environ.get("EF_OPENSCAD_BIN", "openscad")

# Протоколна рамка БЕЗ хардкоднати числа — DFAM праговете идват от rules core
# (Rule 12 / Закон 2: „никакви константи по памет когато rules core има отговора").
SYSTEM_TEMPLATE = """Ти си CAD инженер, който пише OpenSCAD за 3D ПРИНТИРАНЕ (FDM, 0.4mm дюза), support-free.
Спазваш AGENT-CAD-PROTOCOL (15-те закона). Числените DFAM прагове са АВТОРИТЕТНО зададени по-долу
от rules core — ползвай ТЯХ, не измисляй (Закон 2):

{dfam}

Метод (support-free, manifold):
- Хоризонтални отвори над прага → teardrop, не кръг.
- OpenSCAD: epsilon 0.01mm на всяка difference() (без coincident faces → non-manifold). $fn = $preview ? 16 : 64.
- Долни ръбове → chamfer, не fillet (elephant foot). Fillet/chamfer пропорционални на стената.
- Параметризирай ключовите размери горе с коментари („параметричен близнак").
- Реалистични размери по описанието; липсващи → разумни, коментирани допускания.
ВЪРНИ САМО един OpenSCAD код блок (```openscad ... ```), нищо друго."""

DFAM_RULES_PATH = os.environ.get("EF_DFAM_RULES", "")


def _default_dfam_path() -> Path:
    if DFAM_RULES_PATH:
        return Path(DFAM_RULES_PATH)
    guesses = [
        Path(__file__).resolve().parents[3] / "Wiki" / "rules" / "dfam" / "fdm.json",
        Path("Wiki/rules/dfam/fdm.json"),
    ]
    for g in guesses:
        if g.is_file():
            return g
    return guesses[0]


def load_dfam_rules(path: Path | None = None) -> list[dict]:
    """Зарежда FDM DFAM правилата от rules core (rules/dfam/fdm.json)."""
    try:
        return json.loads((path or _default_dfam_path()).read_text(encoding="utf-8"))
    except Exception:
        return []


def format_dfam_guidance(rules: list[dict]) -> str:
    """Чиста функция (тествана): rules core → prompt блок с id + праг (никакви наизуст числа)."""
    if not rules:
        return "(rules core недостъпен — спазвай AGENT-CAD-PROTOCOL; финалната проверка е dfam_gate.)"
    lines = []
    for r in rules:
        c = r.get("constraint") or {}
        if "value" not in c:
            continue
        param = r.get("parameter", r.get("id", "?"))
        lines.append(f"- {param} {c.get('op', '')} {c.get('value')}{c.get('unit', '')} [{r.get('id')}] — {r.get('rationale', '')}")
    return "\n".join(lines) if lines else "(няма числени прагове в rules core)"


def build_system_prompt(rules: list[dict] | None = None) -> str:
    return SYSTEM_TEMPLATE.format(dfam=format_dfam_guidance(rules if rules is not None else load_dfam_rules()))


def build_cad_messages(brief: str, dims: str = "", rules: list[dict] | None = None) -> list[dict]:
    """Чиста функция (тествана): сглобява messages за LLM-а; DFAM праговете от rules core."""
    user = f"Създай параметричен, printer-ready OpenSCAD модел за:\n\n{brief.strip()}"
    if dims.strip():
        user += f"\n\nИзвестни размери/материал: {dims.strip()}"
    return [
        {"role": "system", "content": build_system_prompt(rules)},
        {"role": "user", "content": user},
    ]


def extract_scad(text: str) -> str:
    """Чиста функция (тествана): вади OpenSCAD кода от LLM отговора (```openscad или ```)."""
    m = re.search(r"```(?:openscad|scad)?\s*\n(.*?)```", text, re.DOTALL | re.IGNORECASE)
    code = (m.group(1) if m else text).strip()
    return code


def generate_scad(brief: str, dims: str = "") -> str:
    if not LLM_KEY:
        raise RuntimeError("EF_CAD_LLM_KEY не е зададен")
    r = requests.post(
        f"{LLM_URL}/chat/completions",
        headers={"Authorization": f"Bearer {LLM_KEY}", "Content-Type": "application/json"},
        json={"model": LLM_MODEL, "messages": build_cad_messages(brief, dims), "temperature": 0.2},
        timeout=180,
    )
    r.raise_for_status()
    content = r.json()["choices"][0]["message"]["content"]
    return extract_scad(content)


def build_stl(scad_path: Path, stl_path: Path) -> None:
    subprocess.run([OPENSCAD_BIN, "-o", str(stl_path), str(scad_path)], check=True, timeout=600)


def manifold_ok(stl_path: Path) -> dict:
    """Manifold gate (Закон 13). Ползва trimesh ако е наличен; иначе само размер."""
    try:
        import trimesh  # локална зависимост на CAD машината
        mesh = trimesh.load(str(stl_path), force="mesh")
        return {
            "watertight": bool(mesh.is_watertight),
            "volume": float(mesh.volume) if mesh.is_volume else 0.0,
            "faces": int(len(mesh.faces)),
            "ok": bool(mesh.is_watertight and len(mesh.faces) > 0),
        }
    except ImportError:
        size = stl_path.stat().st_size if stl_path.is_file() else 0
        return {"ok": size > 0, "faces": 0, "volume": 0.0, "note": "trimesh липсва — само размер"}


def render_views(scad_path: Path, out_dir: Path) -> list[Path]:
    """≥3 ракурса (Закон 14) през openscad камерата. iso/top/front."""
    out_dir.mkdir(parents=True, exist_ok=True)
    views = {
        "iso": "--camera=0,0,0,55,0,25,140 --viewall",
        "top": "--camera=0,0,0,90,0,0,140 --viewall",
        "front": "--camera=0,0,0,0,0,0,140 --viewall",
    }
    out: list[Path] = []
    for name, cam in views.items():
        png = out_dir / f"{name}.png"
        cmd = [OPENSCAD_BIN, "-o", str(png), "--imgsize=900,700", *cam.split(), str(scad_path)]
        try:
            subprocess.run(cmd, check=True, timeout=180)
            out.append(png)
        except Exception as e:  # noqa: BLE001
            print(f"[cad] рендер {name} ГРЕШКА: {e}", file=sys.stderr)
    return out


def run_pipeline(brief: str, dims: str, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    scad = out_dir / "model.scad"
    stl = out_dir / "model.stl"

    scad.write_text(generate_scad(brief, dims), encoding="utf-8")
    build_stl(scad, stl)
    gate = manifold_ok(stl)
    renders = render_views(scad, out_dir / "renders")

    result = {
        "brief": brief,
        "scad": str(scad),
        "stl": str(stl),
        "manifold": gate,
        "renders": [str(p) for p in renders],
        # Закон 15: това НЕ е финална проверка — иска независим валидатор + одобрение на Краси.
        "needs_review": True,
    }
    (out_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description="Агентски CAD: бриф → OpenSCAD → STL + рендери (за одобрение)")
    ap.add_argument("brief", help="описание на частта")
    ap.add_argument("--dims", default="", help="известни размери/материал")
    ap.add_argument("--out", default="./cad-out", help="изходна папка")
    args = ap.parse_args()
    res = run_pipeline(args.brief, args.dims, Path(args.out))
    print(json.dumps({"stl": res["stl"], "manifold_ok": res["manifold"].get("ok"), "renders": len(res["renders"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
