"""Download offline front-end assets (JS libs + Natural Earth map data) if missing.

Everything is stored under web/vendor and web/geo so the app works fully offline afterwards.
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
NE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/"

ASSETS = {
    WEB / "vendor" / "d3.min.js": "https://cdn.jsdelivr.net/npm/d3@7/dist/d3.min.js",
    WEB / "vendor" / "topojson-client.min.js": "https://cdn.jsdelivr.net/npm/topojson-client@3/dist/topojson-client.min.js",
    WEB / "geo" / "countries-50m.json": "https://cdn.jsdelivr.net/npm/world-atlas@2/countries-50m.json",
    WEB / "geo" / "countries-110m.json": "https://cdn.jsdelivr.net/npm/world-atlas@2/countries-110m.json",
    WEB / "geo" / "states-lines.geojson": NE + "ne_50m_admin_1_states_provinces_lines.geojson",
    WEB / "geo" / "places-raw.geojson": NE + "ne_50m_populated_places_simple.geojson",
}


def slim_places(src: Path, dst: Path) -> None:
    """Reduce populated places to name/country/rank/coords to keep the file small."""
    data = json.loads(src.read_text(encoding="utf-8"))
    out = []
    for f in data["features"]:
        p = f["properties"]
        lon, lat = f["geometry"]["coordinates"][:2]
        out.append({
            "n": p.get("name"), "c": p.get("adm0name"), "r": p.get("scalerank", 10),
            "pop": p.get("pop_max", 0), "cap": 1 if p.get("featurecla", "").startswith("Admin-0 capital") else 0,
            "lat": round(lat, 3), "lon": round(lon, 3),
        })
    out.sort(key=lambda x: -x["pop"])
    dst.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")


def main() -> int:
    missing = [p for p in ASSETS if not p.exists()]
    places = WEB / "geo" / "places.json"
    if not missing and places.exists():
        return 0
    for path, url in ASSETS.items():
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        print(f"  fetching {path.name} ...", flush=True)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "DX-HQ/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                path.write_bytes(r.read())
        except Exception as e:  # noqa: BLE001
            print(f"  ! could not download {url}: {e}")
    raw = WEB / "geo" / "places-raw.geojson"
    if raw.exists() and not places.exists():
        slim_places(raw, places)
        raw.unlink()
    return 0


if __name__ == "__main__":
    sys.exit(main())
