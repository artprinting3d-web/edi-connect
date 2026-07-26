"""
Авто-слайс worker (Фаза 1.5) — маха ръчния слайс на всяка поръчка.

Работи на машината на Краси (където е инсталиран OrcaSlicer/Bambu Studio, до bridge-а).
Цикъл:
  1. GET  /printerp/slice/jobs         → Pending jobs с клиентски STL
  2. GET  /printerp/slice/stl/{job_id} → сваля STL
  3. Orca CLI слайс (профил по материал/качество, patch на infill)
  4. POST /printerp/slice/done/{job_id}→ качва .gcode.3mf → job Sliced
После scheduler-ът диспечва към принтер както обикновено. Нула ръчно.

Конфигурация (env):
  EF_BACKEND_URL   базов URL (напр. https://edufacturing.com)
  EF_SLICE_TOKEN   bearer token (= WP option ef_slice_worker_token)
  EF_SLICER_BIN    път до orca-slicer/bambu-studio CLI
  EF_PROFILE_DIR   папка с профили: machine/*.json, process/*.json, filament/*.json
  EF_MACHINE       машинен профил (default 'p1p')
  EF_SLICE_CMD     (по избор) команден темплейт с {bin}{machine}{process}{filament}{out}{stl}
  EF_POLL_SEC      интервал (default 30)

Пуска се: python -m printerp_bridge.slice_worker
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

BACKEND = os.environ.get("EF_BACKEND_URL", "https://edufacturing.com").rstrip("/")
TOKEN = os.environ.get("EF_SLICE_TOKEN", "")
SLICER_BIN = os.environ.get("EF_SLICER_BIN", "orca-slicer")
PROFILE_DIR = Path(os.environ.get("EF_PROFILE_DIR", "./profiles"))
MACHINE = os.environ.get("EF_MACHINE", "p1p")
POLL_SEC = int(os.environ.get("EF_POLL_SEC", "30"))
NS = "/wp-json/edufacturing/v1"

# Материал/качество → файлове на профили (в PROFILE_DIR). Липсващ → fallback.
QUALITY_ALIAS = {"draft": "draft", "standard": "standard", "fine": "fine"}


def _headers() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"}


def fetch_jobs() -> list[dict]:
    r = requests.get(f"{BACKEND}{NS}/printerp/slice/jobs", headers=_headers(), timeout=30)
    r.raise_for_status()
    return r.json().get("jobs", [])


def download_stl(job_id: int, dest: Path) -> None:
    r = requests.get(f"{BACKEND}{NS}/printerp/slice/stl/{job_id}", headers=_headers(), timeout=120)
    r.raise_for_status()
    dest.write_bytes(r.content)


def upload_gcode(job_id: int, gcode: Path) -> dict:
    with gcode.open("rb") as fh:
        r = requests.post(
            f"{BACKEND}{NS}/printerp/slice/done/{job_id}",
            headers=_headers(),
            files={"gcode": (gcode.name, fh, "application/octet-stream")},
            timeout=120,
        )
    r.raise_for_status()
    return r.json()


def _profile(kind: str, name: str) -> Path | None:
    p = PROFILE_DIR / kind / f"{name}.json"
    return p if p.is_file() else None


def _patched_process(quality: str, infill_pct: int, tmp: Path) -> Path | None:
    """Взима process профила по качество и пач-ва infill-а от поръчката."""
    src = _profile("process", QUALITY_ALIAS.get(quality, "standard"))
    if not src:
        return None
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
    except Exception:
        return src  # ако не е JSON — ползвай както е
    data["sparse_infill_density"] = f"{max(0, min(100, int(infill_pct)))}%"
    out = tmp / "process.json"
    out.write_text(json.dumps(data), encoding="utf-8")
    return out


def build_slice_cmd(bin_: str, machine: Path | None, process: Path | None,
                    filament: Path | None, out_dir: Path, stl: Path) -> list[str]:
    """Чиста функция (тествана): сглобява Orca CLI командата. Темплейт override през EF_SLICE_CMD."""
    tmpl = os.environ.get("EF_SLICE_CMD", "")
    if tmpl:
        cmd = tmpl.format(bin=bin_, machine=machine or "", process=process or "",
                          filament=filament or "", out=out_dir, stl=stl)
        return shlex.split(cmd)
    settings = ";".join(str(p) for p in (machine, process) if p)
    cmd = [bin_]
    if settings:
        cmd += ["--load-settings", settings]
    if filament:
        cmd += ["--load-filament", str(filament)]
    cmd += ["--slice", "0", "--outputdir", str(out_dir), str(stl)]
    return cmd


def slice_job(job: dict, work: Path) -> Path:
    """Слайсва един job → връща пътя до .gcode.3mf (или .gcode). Хвърля при провал."""
    job_id = int(job["job_id"])
    stl = work / f"job-{job_id}.stl"
    download_stl(job_id, stl)

    machine = _profile("machine", MACHINE)
    filament = _profile("filament", str(job.get("material", "pla")))
    process = _patched_process(str(job.get("quality", "standard")), int(job.get("infill_pct", 15)), work)

    out_dir = work / "out"
    out_dir.mkdir(exist_ok=True)
    cmd = build_slice_cmd(SLICER_BIN, machine, process, filament, out_dir, stl)
    print(f"[slice] job {job_id}: {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, check=True, timeout=600)

    produced = sorted(list(out_dir.glob("*.gcode.3mf")) + list(out_dir.glob("*.gcode")) + list(out_dir.glob("*.3mf")))
    if not produced:
        raise RuntimeError(f"Orca не произведе gcode за job {job_id}")
    return produced[0]


def run_once() -> int:
    jobs = fetch_jobs()
    done = 0
    for job in jobs:
        jid = int(job["job_id"])
        try:
            with tempfile.TemporaryDirectory(prefix=f"efslice-{jid}-") as td:
                gcode = slice_job(job, Path(td))
                res = upload_gcode(jid, gcode)
                print(f"[slice] job {jid} → {res.get('status', '?')}", flush=True)
                done += 1
        except Exception as e:  # noqa: BLE001 — един провал не спира останалите
            print(f"[slice] job {jid} ГРЕШКА: {e}", file=sys.stderr, flush=True)
    return done


def main() -> None:
    if not TOKEN:
        print("EF_SLICE_TOKEN не е зададен — спирам.", file=sys.stderr)
        sys.exit(2)
    print(f"[slice] worker старт · backend={BACKEND} · slicer={SLICER_BIN} · poll={POLL_SEC}s", flush=True)
    while True:
        try:
            run_once()
        except Exception as e:  # noqa: BLE001
            print(f"[slice] цикъл ГРЕШКА: {e}", file=sys.stderr, flush=True)
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
