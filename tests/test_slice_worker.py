from pathlib import Path

from printerp_bridge.slice_worker import build_slice_cmd


def test_default_cmd_has_settings_filament_and_stl():
    cmd = build_slice_cmd("orca", Path("m.json"), Path("p.json"), Path("f.json"), Path("out"), Path("x.stl"))
    assert cmd[0] == "orca"
    assert "--load-settings" in cmd
    i = cmd.index("--load-settings")
    assert "m.json" in cmd[i + 1] and "p.json" in cmd[i + 1]  # machine;process
    assert "--load-filament" in cmd
    assert "--slice" in cmd
    assert str(Path("x.stl")) in cmd


def test_no_settings_flags_when_profiles_missing():
    cmd = build_slice_cmd("orca", None, None, None, Path("out"), Path("x.stl"))
    assert cmd[0] == "orca"
    assert "--load-settings" not in cmd
    assert "--load-filament" not in cmd
    assert str(Path("x.stl")) in cmd


def test_template_override(monkeypatch):
    monkeypatch.setenv("EF_SLICE_CMD", "{bin} --in {stl} --out {out}")
    cmd = build_slice_cmd("bambu-studio", None, None, None, Path("o"), Path("a.stl"))
    assert cmd[0] == "bambu-studio"
    assert "--in" in cmd and "--out" in cmd
    assert str(Path("a.stl")) in cmd
