"""Run independently reconstructed end-to-end reservoir cases on the offline geometry engine."""
import argparse,collections,functools,json,math,sqlite3,struct,time
from pathlib import Path
from pyproj import Transformer
from shapely import STRtree,from_wkb
from shapely.geometry import Point,LineString,Polygon
from shapely.ops import nearest_points,substring,transform
from mesh import Reservoir
from cases import reservoir_records
PROJ=Transformer.from_crs('EPSG:4326','+proj=laea +lat_0=55 +lon_0=48 +datum=WGS84 +units=m +no_defs',always_xy=True).transform
def pxy(ll):
 return Point(*PROJ(ll[1],ll[0]))
def barrier_shape(g):
 if g.geom_type=='LineString' and g.is_ring:
  return Polygon(g)
 return g
def stop(m):raise RuntimeError(m)
class Audit:
 def __init__(self,db):
  self.db=db
  # Gates are observations, not proof of an impassable barrier: the
  # mapped lock channel is a normal waterway. Physical dams are cuts.
  rows=db.execute("SELECT geom FROM barriers WHERE kind IN ('dam','waterfall','weir')")
  self.cuts=[barrier_shape(transform(PROJ,from_wkb(x[0]))) for x in rows]
  self.cuts=[x for x in self.cuts if not x.is_empty]
  self.index=STRtree(self.cuts)
  self.water={rid:g for rid,_,g,_ in reservoir_records(db)}
 @functools.lru_cache(maxsize=65536)
 def way(self,idx):
  r=self.db.execute('SELECT geom,nodes,tags FROM ways WHERE id=?',(idx,)).fetchone()
  if r is None:stop('missing_osm_way')
  blob,nodes,tags=r
  return transform(PROJ,from_wkb(blob)),tuple(struct.unpack('<'+'q'*(len(nodes)//8),nodes)),json.loads(tags)
 @functools.lru_cache(maxsize=6)
 def body(self,key):
  g=transform(PROJ,self.water[key])
  near=self.index.query(g,predicate='intersects')
  cuts=[self.cuts[i] for i in near]
  # Point barriers need a geographic footprint before subtracting.
  cuts=[p.buffer(2) if p.geom_type=='Point' else p for p in cuts]
  return Reservoir(g,cuts)
 def feeder(self,chain,start,mouth):
  data=[self.way(int(x)) for x in chain]
  total=0
  s,t=pxy(start),pxy(mouth)
  if s.distance(data[0][0])>2 or t.distance(data[-1][0])>2:stop('anchor_not_on_raw_way')
  for i,(line,nodes,tags) in enumerate(data):
   if i and data[i-1][1][-1]!=nodes[0]:stop('missing_shared_osm_node')
   at=line.project(s) if i==0 else 0.
   end=line.project(t) if i==len(data)-1 else line.length
   if at>end+.2:stop('ambiguous_flow_direction')
   l=substring(line,at,max(at,end))
   near=self.index.query(l.buffer(1),predicate='intersects')
   if tags.get('lock')!='yes' and len(near):
    stop('mapped_barrier_on_feeder')
   total+=l.length
  return total
 def case(self,c):
  a=self.feeder(c['chain_a'],c['a'],c['mouth_a'])
  b=self.feeder(c['chain_b'],c['b'],c['mouth_b'])
  g=self.body(c['waterbody'])
  q,r=pxy(c['mouth_a']),pxy(c['mouth_b'])
  def attach(p):
   if g.anchors(p.coords[0]):return p.coords[0]
   if g.area.is_empty or p.distance(g.area)>2:stop('mouth_removed_by_barrier_or_geometry_gap')
   new=nearest_points(g.area,p)[0]
   return new.coords[0]
  result=g.route(attach(q),attach(r))
  if result is None:stop('no_connected_water_area')
  return {'distance_m':round(a+result.distance+b),'feeder_a_m':round(a),'feeder_b_m':round(b),'reservoir_m':round(result.distance)}
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('sqlite');p.add_argument('fixtures',type=Path);p.add_argument('out',type=Path)
 a=p.parse_args();fx=json.loads(a.fixtures.read_bytes())
 audit=Audit(sqlite3.connect(a.sqlite))
 stats=collections.Counter();first=time.monotonic()
 with a.out.open('w',encoding='utf8') as out:
  for i,c in enumerate(fx['cases'],1):
   row={k:c[k] for k in ('id','waterbody','name','first','second','a','b')}
   try:row.update(audit.case(c));row['status']='pass'
   except (RuntimeError,KeyError,ValueError) as e:row['status']=str(e)[:200]
   stats[row['status']]+=1
   print(json.dumps(row,ensure_ascii=False,separators=(',',':')),file=out)
   if i%200==0:
    out.flush();print(i,dict(stats),'elapsed seconds',round(time.monotonic()-first),flush=True)
 stats['unpaired_in_source']=len(fx['unpaired'])
 print('Offline QA:',dict(stats),flush=True)