"""Any-user distribution: radio profiles, config migration, AI tiers, demo safety, docs integrity."""
import re
from pathlib import Path

from dxhq import radio_templates as rt

ROOT = Path(__file__).resolve().parent.parent


def test_templates_are_complete_and_normalized():
    for name in rt.TEMPLATES:
        r = rt.apply_template(name, "Test")
        assert set(r["controls"]) == set(rt.CONTROLS)
        for k, c in r["controls"].items():
            assert not (c["coach"] and not c["has"]), (name, k)
    # partial / unknown input is filled in, and coach can't be on for a control the radio lacks
    r = rt.normalize({"template": "custom", "controls": {"treble": {"has": False, "coach": True}, "bogus": {"has": True}}})
    assert r["controls"]["treble"]["coach"] is False and "bogus" not in r["controls"]


def test_line_out_removes_volume_from_coach():
    r = rt.apply_template("portable_basic")
    assert "volume" in rt.coach_knobs(r)
    r["line_out"] = True
    assert "volume" not in rt.coach_knobs(r) and not rt.can(r, "volume")


def test_describe_uses_operator_setup():
    r = rt.apply_template("communications", "Hypothetical RX-1")
    s = rt.describe(r, {"type": "loop_active", "description": ""})
    assert "Hypothetical RX-1" in s and "SSB" in s and "Active" in s


def test_legacy_config_keeps_its_coach():
    from dxhq.config import _migrate
    old = {"home": {"lat": 1, "lon": 2, "set": True}, "radio": {"model": "Some Radio"}}
    _migrate(old)
    knobs = rt.coach_knobs(rt.normalize(old["radio"]))
    assert set(knobs) == {"rf_gain", "bass", "treble"}
    assert old["setup"]["done"] is True


def test_fresh_config_needs_setup_and_has_generic_radio():
    from dxhq.config import DEFAULTS
    assert DEFAULTS["setup"]["done"] is False
    assert DEFAULTS["radio"]["model"] == ""
    assert DEFAULTS["demo"] is False


def test_ai_tiers():
    from dxhq.ai.setup import pick_tier
    assert pick_tier({"ram_gb": 8}) == "lite"
    assert pick_tier({"ram_gb": 16}) == "standard"
    assert pick_tier({"ram_gb": 16, "cuda_devices": 1, "vram_gb": 8}) == "power"
    assert pick_tier({"ram_gb": 16, "apple_silicon": True}) == "power"
    assert pick_tier({"ram_gb": 8, "apple_silicon": True}) == "lite"


def test_demo_generator_has_no_personal_defaults():
    src = (ROOT / "tools" / "make_demo.py").read_text(encoding="utf-8")
    assert "41.8708" in src and "-87.6505" in src          # UIC, Chicago
    assert "Eton" not in src


def test_docs_links_and_images_exist():
    md = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
    missing = []
    for f in md:
        if not f.exists():
            continue
        for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)|src=\"([^\"]+)\"", f.read_text(encoding="utf-8")):
            t = next(x for x in target if x)
            if t.startswith(("http://", "https://", "mailto:", "../../")):   # ../../releases = GitHub route
                continue
            if not (f.parent / t).resolve().exists():
                missing.append(f"{f.name}: {t}")
    assert not missing, missing


def test_no_source_file_is_git_ignored():
    """A too-broad .gitignore once hid the dxhq/data package from the repo and the release zip."""
    import shutil
    import subprocess
    if not shutil.which("git") or not (ROOT / ".git").exists():
        return
    files = [str(p.relative_to(ROOT)) for d in ("dxhq", "web/js", "web/css", "tools", "tests")
             for p in (ROOT / d).rglob("*") if p.is_file() and p.suffix in (".py", ".js", ".css", ".json", ".html")
             and "__pycache__" not in p.parts]
    r = subprocess.run(["git", "check-ignore", *files], cwd=ROOT, capture_output=True, text=True)
    assert not r.stdout.strip(), f"source files ignored by .gitignore:\n{r.stdout}"


def test_coordinates_round_to_four_decimals():
    """The LOG form's coordinate inputs take 4 decimals; long HFCC/Aoki/EiBi floats used to block saving."""
    from dxhq.api_data import r4
    assert r4(59.750000001) == 59.75 and r4(-151.73333333) == -151.7333 and r4("41.87081234") == 41.8708
    assert r4(None) is None and r4("") is None and r4("x") is None
    js = (ROOT / "web" / "js" / "log.js").read_text(encoding="utf-8")
    assert 'step="0.0001"' not in js and "c4(" in js
