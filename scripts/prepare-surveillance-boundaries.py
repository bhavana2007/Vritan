"""Join bundled geoBoundaries features to the surveillance geography registry.

Pass the pinned simplified ADM3 GeoJSON listed in frontend/public/geo/ATTRIBUTION.md.
State membership for legacy ADM2 is inferred from spatial overlap of sampled vertices.
ADM3 publication is limited to the reviewed subset of registry labels.
"""
import ast
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
GEO = ROOT / "frontend/public/geo"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def rings(feature):
    geometry = feature["geometry"]
    return [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]


def inside(point, ring):
    x, y = point
    odd = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
        if (y1 > y) != (y2 > y) and x < x1 + (x2 - x1) * (y - y1) / (y2 - y1):
            odd = not odd
    return odd


def index(features):
    result = []
    for feature in features:
        for polygon in rings(feature):
            outer = polygon[0]
            x, y = zip(*outer)
            result.append((min(x), min(y), max(x), max(y), polygon, feature["properties"]))
    return result


def at(point, indexed):
    x, y = point
    for west, south, east, north, polygon, props in indexed:
        if west <= x <= east and south <= y <= north and inside(point, polygon[0]):
            if not any(inside(point, hole) for hole in polygon[1:]):
                return props
    return {}


STATE_NAMES = {
    "Jammu & Kashmir": "Jammu and Kashmir",
    "Andaman & Nicobar": "Andaman and Nicobar Islands",
}
DISTRICT_NAMES = {"Hydrabad": "Hyderabad", "Bangalore Urban": "Bengaluru Urban"}

# Boundary IDs for the pinned 2018 release. Registry entries that use a ward,
# a later district boundary or a different name need an explicit reviewed match.
MANDAL_IDS = {
    "LGD-TG-HYD-SHK": "7132399B35739795373627",
    "LGD-TG-HYD-KHR": "7132399B24778766266324",
    "LGD-TG-HYD-CHM": "7132399B75153067671646",
    "LGD-TG-RR-RJN": "7132399B38566547239410",
    "LGD-AP-WGD-BHV": "7132399B21557004811993",
    "LGD-AP-WGD-NRS": "7132399B39762864846948",
    "LGD-AP-KRS-GNV": "7132399B97988252690735",
    "LGD-AP-GNT-EST": "7132399B45592742785102",
    "LGD-AP-VSP-URB": "7132399B47187735246857",
    "LGD-AP-TPT-URB": "7132399B44709069500079",
    "LGD-KA-BLR-EST": "7132399B39790157158810",
}


def main(source):
    states = read(GEO / "india-adm1.geojson")
    for feature in states["features"]:
        props = feature["properties"]
        props["state"] = STATE_NAMES.get(props["shapeName"], props["shapeName"])
    write(GEO / "india-adm1.geojson", states)

    districts = read(GEO / "india-adm2.geojson")
    state_index = index(states["features"])
    for feature in districts["features"]:
        props = feature["properties"]
        polygon = max(rings(feature), key=lambda item: len(item[0]))[0]
        votes = Counter(at(tuple(point), state_index).get("state") for point in polygon[::max(1, len(polygon) // 50)])
        votes.pop(None, None)
        props["state"] = votes.most_common(1)[0][0] if votes else None
        props["district"] = DISTRICT_NAMES.get(props["shapeName"], props["shapeName"])
    write(GEO / "india-adm2.geojson", districts)

    registry_source = ast.parse((ROOT / "backend/services/geo_registry.py").read_text(encoding="utf-8"))
    registry = next(ast.literal_eval(node.value) for node in registry_source.body
                    if isinstance(node, ast.Assign) and any(getattr(target, "id", None) == "DEFAULT_GEO_CATALOG"
                                                            for target in node.targets))
    reviewed = {MANDAL_IDS[row["lgd_code"]]: row for row in registry if row["lgd_code"] in MANDAL_IDS}
    features = []
    for feature in read(source)["features"]:
        props = feature["properties"]
        row = reviewed.get(props["shapeID"])
        if row:
            feature["properties"] = {key: row[key] for key in ("state", "district", "mandal", "lgd_code")}
            feature["properties"].update(shapeID=props["shapeID"], shapeName=props["shapeName"])
            features.append(feature)
    if len(features) != len(reviewed):
        raise ValueError("The source is missing a reviewed subdistrict ID")
    write(GEO / "india-adm3.geojson", {"type": "FeatureCollection", "features": features})
    print(f"{len(states['features'])} states, {len(districts['features'])} districts, {len(features)} reviewed subdistricts")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
