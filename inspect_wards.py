import json
from shapely.geometry import shape, Point

with open('data/pune-admin-wards.geojson', encoding='utf-8') as f:
    gj = json.load(f)

feats = gj.get('features', [])
print(f'Total features: {len(feats)}')
print()

wards = []
for feat in feats:
    props = feat.get('properties', {})
    name = props.get('name', '')
    geom = shape(feat['geometry'])
    b = geom.bounds  # (minlon, minlat, maxlon, maxlat)
    wards.append({'name': name, 'props': props, 'geom': geom})
    print(f'  Ward: {name!r:45s}  lon=[{b[0]:.4f},{b[2]:.4f}]  lat=[{b[1]:.4f},{b[3]:.4f}]')

# Test rank-1 hotspot coordinate
print()
test_pts = [
    (73.9058, 18.4136, "Rank-1"),
    (73.8567, 18.5204, "Pune center"),
    (73.85,   18.52,   "Generic Pune"),
]
for lon, lat, label in test_pts:
    pt = Point(lon, lat)
    found = False
    for w in wards:
        if w['geom'].contains(pt) or pt.within(w['geom']):
            print(f'{label} ({lon},{lat}) -> INSIDE: {w["name"]}')
            found = True
            break
    if not found:
        nearest = min(wards, key=lambda w: w['geom'].distance(pt))
        d = nearest['geom'].distance(pt)
        print(f'{label} ({lon},{lat}) -> OUTSIDE all wards. Nearest: {nearest["name"]} (dist={d:.5f} deg)')
