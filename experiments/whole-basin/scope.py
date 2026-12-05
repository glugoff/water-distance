"""Select HydroBASINS subbasins upstream of the mapped Volga/Kama trunks."""
import argparse,io,json,zipfile
from collections import defaultdict
from pathlib import Path

import shapefile
from shapely import STRtree,from_geojson,make_valid,union_all
from shapely.geometry import LineString,Point,mapping,shape

ROOT=Path(__file__).resolve().parent
def readbasins(filename):
 with zipfile.ZipFile(filename) as z:
  names={Path(p).suffix.lower():p for p in z.namelist()}
  r=shapefile.Reader(**{ext[1:]:io.BytesIO(z.read(names[ext])) for ext in ('.shp','.shx','.dbf')})
  records=[]
  for s in r.iterShapeRecords():
   v=s.record.as_dict()
   g=shape(s.shape.__geo_interface__)
   if not g.is_valid:g=make_valid(g)
   records.append((int(v['HYBAS_ID']),int(v['NEXT_DOWN']),g))
 return records
def build(filename):
 basins=readbasins(filename)
 idx=STRtree([x[2] for x in basins])
 upstream=defaultdict(set)
 for i,(_,down,_) in enumerate(basins):upstream[down].add(i)
 seeds={}
 for name in ('volga','kama'):
  record=json.loads((ROOT/'data'/f'{name}.waterway.json').read_bytes())
  tracks=[LineString([(lon,lat) for lat,lon in w['points']]) for w in record['ways']]
  hits=defaultdict(float)
  for line in tracks:
   for i in idx.query(line,predicate='intersects'):
    hits[int(i)]+=basins[i][2].intersection(line).length
  qualified={i for i,d in hits.items() if d>=.006}
  # Include endpoint basins if the input line starts/ends in a very short piece.
  for extreme in (min,max):
   for axis in (0,1):
    points=[Point(p) for l in tracks for p in (l.coords[0],l.coords[-1])]
    p=extreme(points,key=lambda c:c.coords[0][axis])
    qualified.update(int(i) for i in idx.query(p,predicate='intersects'))
  if len(qualified)<5:raise ValueError(f'not enough HydroBASINS hits for {name}')
  seeds[name]=qualified
 todo=list(set.union(*seeds.values()))
 selected=set(todo)
 while todo:
  i=todo.pop();id=basins[i][0]
  for parent in upstream[id]:
   if parent not in selected:selected.add(parent);todo.append(parent)
 merged=make_valid(union_all([basins[i][2] for i in selected]))
 if merged.is_empty:raise ValueError('empty scope')
 props={'source':'HydroBASINS Europe level 6 v1c, HydroSHEDS',
        'seed_counts':{k:len(v) for k,v in seeds.items()},
        'subbasins':len(selected),'bounds':merged.bounds}
 return {'type':'Feature','properties':props,'geometry':mapping(merged)}
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('basins');p.add_argument('out',type=Path);a=p.parse_args()
 r=build(a.basins);a.out.write_text(json.dumps(r,separators=(',',':')),encoding='utf-8')
 print(json.dumps(r['properties'],ensure_ascii=False))