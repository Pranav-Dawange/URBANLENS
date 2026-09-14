import requests
import json

data = requests.get('http://localhost:8000/wards/geojson').json()

print(f"Total features: {len(data.get('features', []))}")

for f in data.get('features', []):
    props = f.get('properties', {})
    name = props.get('name', 'Unknown')
    geom = f.get('geometry', {})
    geom_type = geom.get('type')
    coords = geom.get('coordinates', [])
    
    # print summary of each
    print(f"Ward: {name}, Type: {geom_type}, Coords Length: {len(coords)}")
    
    # Specifically inspect Hinjewadi/Hinjawadi
    if 'hinj' in name.lower():
        print(f"  -> Found Hinjewadi variant: '{name}'")
        print(f"  -> Geometry: {geom_type}")
        if geom_type == 'Polygon' and coords:
            print(f"  -> Polygon rings: {len(coords)}")
            if len(coords) > 0:
                print(f"  -> Points in outer ring: {len(coords[0])}")
        elif geom_type == 'MultiPolygon' and coords:
            print(f"  -> MultiPolygon parts: {len(coords)}")
            if len(coords) > 0 and len(coords[0]) > 0:
                print(f"  -> Points in first part outer ring: {len(coords[0][0])}")
        else:
            print(f"  -> No valid coordinates found!")
