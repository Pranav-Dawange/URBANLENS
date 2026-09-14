import requests, time  
t0=time.time()  
r=requests.get('http://localhost:8000/wards/geojson')  
data=r.json()  
print(f'Time: {time.time()-t0:.2f}s, Type: {data.get(\" "type\)}, Features: {len(data.get(\features\,[]))}')  
