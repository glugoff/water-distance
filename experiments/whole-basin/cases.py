"""Build one reproducible feeder-to-feeder case per mapped tributary.
Does not use the routing service to infer which pairs should be connected.
"""
import argparse,json,math,re,sqlite3
from collections import defaultdict,deque
from pathlib import Path
from shapely import STRtree,from_wkb
from shapely.geometry import LineString,Point
from shapely.ops import substring

def parts(g, kind):
 if g.is_empty:return
 if g.geom_type==kind:
  yield g
 elif hasattr(g,'geoms'):
  for h in g.geoms:yield from parts(h,kind)
def length(a,b):
 return math.hypot((a[0]-b[0])*111195*math.cos(math.radians((a[1]+b[1])/2)),(a[1]-b[1])*111195)
def loc(geom):
 return [round(geom.y,7),round(geom.x,7)]
def norm(s):
 return re.sub(r'(^река\s+|\s+река$)','',s.lower().strip().replace('ё','е')) if s else ''
def reservoir_records(db):
 for i,kind,name,blob in db.execute("""SELECT id,kind,name,geom FROM water
    WHERE kind='reservoir' OR json_extract(tags,'$.landuse')='reservoir'
       OR (kind IN ('lake','river','water') AND name<>'')"""):
  for j,p in enumerate(parts(from_wkb(blob),'Polygon')):
   # Minor named ponds can be independent. The source inventory stores
   # them, but don't call a tiny pond a reservoir acceptance case.
   if p.area >= (.00001 if kind=='reservoir' else .00012):
    interior=p.buffer(-.00006)
    if not interior.is_empty:
     yield (f'{i}:{j}',name or f'OSM water {i}',p,interior)
def make_cases(db):
 water=list(reservoir_records(db))
 tree=STRtree([x[2] for x in water])
 incoming=defaultdict(list)
 rivers={}
 mouths=defaultdict(list);uncertain=[]
 for rid,kind,name,blob,nodes in db.execute('SELECT id,kind,name,geom,nodes FROM ways ORDER BY id'):
  l=from_wkb(blob)
  if l.geom_type!='LineString' or len(nodes)<16:continue
  import struct
  first,last=struct.unpack_from('<q',nodes,0)[0],struct.unpack_from('<q',nodes,len(nodes)-8)[0]
  a,b=Point(l.coords[0]),Point(l.coords[-1])
  incoming[last].append(rid)
  rivers[rid]=(name,first,last,a,b,l.length)
  for z in tree.query(l,predicate='intersects'):
   area=water[z]
   # Mapped line must enter the same polygon from outside and continue
   # several metres into it, not only touch a bank or an island point.
   if area[2].covers(a):continue
   if not area[3].intersects(l):
    if area[2].distance(b)<1e-8:
     uncertain.append(dict(waterbody=area[0],name=name,kind=kind,way=rid,
                           point=loc(b),reason='terminates_at_boundary_or_shallow_overlap'))
    continue
   cuts=l.intersection(area[2].boundary)
   crossings=list(parts(cuts,'Point'))
   for seg in parts(cuts,'LineString'):crossings+=list(map(Point,(seg.coords[0],seg.coords[-1])))
   matched=False
   for at in sorted(map(l.project,crossings)):
    if at<.00008 or at+.00012>l.length:continue
    if area[2].covers(l.interpolate(at-.00006)) or not area[2].covers(l.interpolate(at+.00012)):continue
    upstream=l.interpolate(max(0,at-.0012))
    if area[2].covers(upstream):continue
    if length(upstream.coords[0],l.interpolate(at).coords[0])<12:continue
    mouths[int(z)].append((rid,l.interpolate(at),upstream,area[2].covers(b)))
    matched=True
    break
   if not matched and area[2].covers(b):
    uncertain.append(dict(waterbody=area[0],name=name,kind=kind,way=rid,
                          point=loc(b),reason='entry_geometry_not_verified'))
 def feeders(entry):
  rid,mt,probe,ends=entry
  root=rivers[rid]
  # A named feeder is kept even if it is not continued at its head.
  # Split OSM ways with the same name are one logical river.
  byname={}
  walk=[(rid,0,(rid,))]
  visited=set()
  while walk:
   key,depth,chain=walk.pop()
   if key in visited:continue
   visited.add(key)
   name,first,last,a,b,_=rivers[key]
   ready=[x for x in incoming.get(first,[]) if x not in visited]
   ident=norm(name)
   # Unnamed terminal reaches are retained as distinct OSM features.
   if ident or not ready:
    keyname=('named',ident) if ident else ('unnamed',key)
    prev=byname.get(keyname)
    if prev is None or prev[4]<depth:
     byname[keyname]=(key,name or f'OSM way {key}',a if depth else probe,mt,depth,chain)
   for x in ready:walk.append((x,depth+1,(x,)+chain))
  return byname
 pairs={};rejected=[]
 for zi,entries in mouths.items():
  body,label,poly,interior=water[zi]
  groups={}
  for row in entries:
   for k,v in feeders(row).items():
    if k not in groups or groups[k][4]<v[4]:groups[k]=v
  gs=list(groups.values())
  if len(gs)<2:
   rejected.extend({'waterbody':body,'name':v[1],'source_way':v[0],'reason':'no_second_mapped_feeder'} for v in gs)
   continue
  for i,a in enumerate(gs):
   candidate=sorted((j for j in range(len(gs)) if i!=j),key=lambda j:length(a[3].coords[0],gs[j][3].coords[0]))
   b=next((gs[j] for j in candidate if length(a[3].coords[0],gs[j][3].coords[0])>50),None)
   if b is None:
    rejected.append({'waterbody':body,'name':a[1],'source_way':a[0],'reason':'no_distinct_mouth'})
    continue
   key=(body,a[0])
   direct=poly.covers(LineString([a[3],b[3]]))
   pairs[key]={'id':f'{body}/{a[0]}', 'waterbody':body,'name':label,
    'first':str(a[1]),'second':str(b[1]),'way_a':a[0],'way_b':b[0],
    'a':loc(a[2]),'b':loc(b[2]),'mouth_a':loc(a[3]),'mouth_b':loc(b[3]),'chain_a':a[5],'chain_b':b[5],
    'water_witness':'direct_chord' if direct else 'connected_polygon'}
 return {'schema':1,'waterbodies_scanned':len(water),'bodies_with_mouths':len(mouths),
         'cases':list(pairs.values()),'unpaired':rejected,'uncertain_mouths':uncertain}
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('sqlite');p.add_argument('out',type=Path);a=p.parse_args()
 db=sqlite3.connect(a.sqlite)
 out=make_cases(db)
 a.out.write_text(json.dumps(out,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
 print({k:len(v) if isinstance(v,list) else v for k,v in out.items()})