"""Regression tests for the propagation-model audit fixes (2026-12)."""
from datetime import datetime, timedelta, timezone

from dxhq.prop.model import fof2_model, iono_correction, noise_dbw, predict, ssn_from_sfi
from dxhq.prop.space import xray_class

H = (41.87, -87.65)   # UIC, Chicago (the demo station)
NIGHT = datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)
NOON = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)


def test_season_is_smooth_across_month_boundaries():
    a = fof2_model(*H, datetime(2027, 2, 28, 18, tzinfo=timezone.utc), 150)
    b = fof2_model(*H, datetime(2027, 3, 1, 18, tzinfo=timezone.utc), 150)
    assert abs(a - b) / a < 0.02


def test_summer_noon_f2_lower_than_winter():
    w = fof2_model(*H, datetime(2026, 12, 21, 18, tzinfo=timezone.utc), 150)
    s = fof2_model(*H, datetime(2026, 6, 21, 18, tzinfo=timezone.utc), 150)
    assert s < w


def test_night_muf_realistic_and_no_fudge_factor():
    p = predict(23.0, -82.5, *H, 6180, NIGHT, 103, 1.3, None)
    assert 7.5 < p["muf_mhz"] < 9.8          # measured-M based estimate tonight: 8-9.5 MHz
    assert p["mode"] == "skywave" and p["score"] > 50


def test_daytime_absorption_one_hop_reasonable_and_capped():
    p = predict(23.0, -82.5, *H, 6180, NOON, 103, 1.3, None)
    assert 15 < p["absorption_db"] < 35       # VOACAP-typical 20-30 dB for 1 hop at 6 MHz by day
    mw = predict(36.0, -98.0, *H, 1000, NOON, 103, 1.3, None)
    assert mw["absorption_db"] <= 60


def test_above_muf_loss_is_continuous():
    # sweep frequency through the MUF: score must decrease without jumps bigger than a few points per 1%
    prev = None
    for k in range(80, 140, 1):
        f = 8650 * k / 100
        s = predict(23.0, -82.5, *H, f, NIGHT, 103, 1.3, None)["score"]
        if prev is not None:
            assert prev - s < 12
        prev = s


def test_kp_penalty_ignores_equatorward_paths():
    quiet = predict(23.0, -82.5, *H, 6180, NIGHT, 103, 1, None)
    storm = predict(23.0, -82.5, *H, 6180, NIGHT, 103, 6, None)
    north = predict(64.0, -150.0, *H, 6180, NIGHT, 103, 6, None)     # Alaska path crosses the auroral zone
    assert quiet["kp_loss"] == 0
    assert storm["kp_loss"] < north["kp_loss"] / 2                   # was 14 dB on this southward path before the fix


def test_ssn_conversion_and_residential_noise():
    assert 49 < ssn_from_sfi(103) < 53
    assert abs((noise_dbw(6.18) + 204 - 37) - (72.5 - 27.7 * 0.791)) < 0.2


def test_ionosonde_correction_is_local_and_ages_out():
    st = {"code": "X", "lat": 42.6, "lon": -71.5, "fof2": 5.0, "hmf2": 300, "time": NIGHT.isoformat()}
    near = iono_correction(42.0, -72.0, NIGHT, [st], 103)
    far = iono_correction(10.0, 20.0, NIGHT, [st], 103)
    old = iono_correction(42.0, -72.0, NIGHT + timedelta(hours=4), [st], 103)
    assert near and near["value"] > 1.2 and near["w"] > 0.5
    assert far is None and old is None


def test_prediction_is_deterministic_and_reproducible():
    a = predict(23.0, -82.5, *H, 6180, NIGHT, 103, 1.3, None)
    b = predict(23.0, -82.5, *H, 6180, NIGHT, 103, 1.3, None)
    assert a == b and a["inputs"]["model"] and a["inputs"]["sfi"] == 103


def test_xray_class_rounding():
    assert xray_class(9.996e-6) == "M1.0"
    assert xray_class(3.54e-7) == "B3.5"
