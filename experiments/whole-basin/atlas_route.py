"""Search an on-disk basin atlas without loading all OSM data per route."""
import argparse,functools,heapq,json,math,os,sqlite3,subprocess,time
from dataclasses import dataclass
from pathlib import Path
from pyproj import Transformer
from shapely import from_wkb
from shapely.geometry import Point,LineString
from shapely.ops import nearest_points,substring

F=Transformer.from_crs('EPSG:4326','+proj=laea +lat_0=55 +lon_0=48 +datum=WGS84 +units=m +no_defs',always_xy=True)
P=lambda ll:F.transform(ll[1],ll[0])
from pyproj.enums import TransformDirection
def latlon(xy):
 lon,lat=F.transform(xy[0],xy[1],direction=TransformDirection.INVERSE)
 return [lat,lon]
def dist(a,b):return math.dist(a,b)
def coords(g):
 return list(g.coords)

@dataclass
class Anchor:
 id:int
 chain:list
 cost:float
 edge:int=-1
 t:float=0
 tri:int=-1

class Native:
 def __init__(self,atlas,config):
  folder=Path(config)
  graph=folder/'atlas-native.graph'
  stamp=json.loads(graph.with_suffix('.json').read_text(encoding='utf-8'))
  stat=Path(atlas).stat()
  if stamp!={'bytes':stat.st_size,'mtime_ns':stat.st_mtime_ns}:
   raise ValueError('native graph was built for a different atlas')
  exe='fastsearch.exe' if os.name=='nt' else 'fastsearch'
  self.p=subprocess.Popen([str((folder/exe).resolve()),str(graph.resolve())],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
     encoding='utf-8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
  try:
   if json.loads(self.p.stdout.readline())!={'ready':True}:raise RuntimeError('native startup failed')
  except Exception:
   self.close()
   raise
 def close(self):
  self.p.stdin.close()
  try:self.p.wait(2)
  except subprocess.TimeoutExpired:
   self.p.kill();self.p.wait(2)
  self.p.stdout.close()
 def search(self,orig,dest,timeout,bound):
  def box(a):return [dict(ID=v.id,Cost=v.cost) for v in a]
  req=dict(A=box(orig),B=box(dest),Timeout=timeout,Bound=bound if math.isfinite(bound) else None)
  self.p.stdin.write(json.dumps(req)+'\n');self.p.stdin.flush()
  return json.loads(self.p.stdout.readline())

class Atlas:
 def __init__(self,db):
  uri=Path(db).resolve().as_uri()+'?mode=ro'
  self.db=sqlite3.connect(uri,uri=True)
  native=os.environ.get('WATER_ATLAS_NATIVE')
  self.native=Native(db,native) if native else None
  self.visibility=None
  if os.environ.get('WATER_ATLAS_VISIBILITY'):
   from visibility import Visibility
   self.visibility=Visibility(os.environ['WATER_ATLAS_VISIBILITY'])
  self.alt=None
  if os.environ.get('WATER_ATLAS_LANDMARKS'):
   import numpy as np
   root=Path(os.environ['WATER_ATLAS_LANDMARKS'])
   stamp=json.loads((root/'meta.json').read_text(encoding='utf-8'))
   stat=Path(db).stat()
   if stamp!={'bytes':stat.st_size,'mtime_ns':stat.st_mtime_ns}:
    raise ValueError('landmark index is for a different atlas snapshot')
   self.alt=(np,np.load(root/'ids.npy',mmap_mode='r'),np.load(root/'distances.npy',mmap_mode='r'))
  self.has_components=self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='components'").fetchone() is not None
 @functools.lru_cache(maxsize=131072)
 def component(self,id):
  return self.db.execute('SELECT component FROM components WHERE id=?',(id,)).fetchone()[0]
 @functools.lru_cache(maxsize=262144)
 def xy(self,id):
  return self.db.execute('SELECT x,y FROM vertices WHERE id=?',(id,)).fetchone()
 @functools.lru_cache(maxsize=262144)
 def neighbors(self,id):
  return self.db.execute('SELECT id,b,cost,1 FROM edges WHERE a=? UNION ALL SELECT id,a,cost,0 FROM edges WHERE b=?',(id,id)).fetchall()
 @functools.lru_cache(maxsize=32768)
 def geometry(self,i):
  return from_wkb(self.db.execute('SELECT geom FROM edges WHERE id=?',(i,)).fetchone()[0])
 def anchor(self,xy,max_m):
  x,y=xy;p=Point(xy)
  found=[]
  for tid,nid,blob in self.db.execute('''SELECT x.id,x.anchor,x.geom FROM triangle_bounds t
   JOIN triangles x ON t.id=x.id WHERE t.minx<=? AND t.maxx>=? AND t.miny<=? AND t.maxy>=?''',(x,x,y,y)):
   if from_wkb(blob).covers(p):
    v=self.xy(nid)
    found.append(Anchor(nid,[xy,v],dist(xy,v),tri=tid))
  if found:return found,0
  via=None;best=max_m+.001
  for i,a,b,kind,blob in self.db.execute('''SELECT e.id,e.a,e.b,e.kind,e.geom FROM edge_bounds r JOIN edges e ON r.id=e.id
    WHERE r.minx<=? AND r.maxx>=? AND r.miny<=? AND r.maxy>=?''',(x+max_m,x-max_m,y+max_m,y-max_m)):
   g=from_wkb(blob);at=g.project(p);d0=g.distance(p)
   if d0<best:
    best=d0;via=(i,a,b,at,g)
  nearest=None
  for tid,nid,blob in self.db.execute('''SELECT x.id,x.anchor,x.geom FROM triangle_bounds t
   JOIN triangles x ON t.id=x.id WHERE t.minx<=? AND t.maxx>=? AND t.miny<=? AND t.maxy>=?''',
   (x+best,x-best,y+best,y-best)):
   g=from_wkb(blob);gap=g.distance(p)
   if gap<best:
    best=gap;wet=nearest_points(p,g)[1].coords[0];focus=self.xy(nid)
    nearest=Anchor(nid,[wet,focus],dist(wet,focus),tri=tid)
  if best>max_m:return [],-1
  if nearest is not None:return [nearest],best
  if via is None:return [],-1
  i,a,b,at,g=via
  return [Anchor(a,coords(substring(g,at,0)),at,i,at),
          Anchor(b,coords(substring(g,at,g.length)),g.length-at,i,at)],best
 @functools.lru_cache(maxsize=32768)
 def edge_record(self,i):
  a,b,k,g=self.db.execute('SELECT a,b,kind,geom FROM edges WHERE id=?',(i,)).fetchone()
  return a,b,k,from_wkb(g)
 @functools.lru_cache(maxsize=32768)
 def wet_triangle(self,vertex):
  x,y=self.xy(vertex)
  r=self.db.execute("""SELECT t.geom FROM triangle_bounds r JOIN triangles t ON t.id=r.id
    WHERE r.minx<=? AND r.maxx>=? AND r.miny<=? AND r.maxy>=? AND t.anchor=?""",(x,x,y,y,vertex)).fetchone()
  return from_wkb(r[0]) if r else None
 def native_track(self,edges,track):
  # Only straighten inside the exact, already barrier-cut triangles traversed.
  # River meanders, mixed shoreline docks and joins are returned unchanged.
  from shapely import union_all
  run=[]
  def flush():
   if not run:return
   original=[point for u,v,pts in run for point in pts]
   if len(run)<2:track.extend(original);run.clear();return
   cells=[self.wet_triangle(v) for v in [run[0][0]]+[v for u,v,pts in run]]
   if any(t is None for t in cells):track.extend(original);run.clear();return
   mask=union_all(cells)
   points=[original[0]]
   for p in original[1:]:
    if p!=points[-1]:points.append(p)
   i=0
   track.append(points[0])
   while i<len(points)-1:
    j=len(points)-1
    while j>i+1 and not mask.covers(LineString([points[i],points[j]])):j-=1
    track.append(points[j]);i=j
   run.clear()
  for e in edges:
   a,b,kind,g=self.edge_record(abs(e))
   pts=coords(g)
   if e<0:a,b,pts=b,a,pts[::-1]
   if kind=='water_mesh':
    if run and (run[-1][1]!=a or len(run)>=24):flush()
    run.append((a,b,pts))
   else:
    flush();track.extend(pts)
  flush()

 def goal_landmark(self, goals):
  if self.alt is None:return None
  np,ids,d=self.alt
  profiles=[]
  for a in goals:
   row=d[int(ids.searchsorted(a.id))]
   good=np.flatnonzero(np.isfinite(row))
   profiles.append((tuple((int(i),float(row[i])) for i in good),a.cost))
  @functools.lru_cache(maxsize=262144)
  def bound(node):
   row=d[int(ids.searchsorted(node))]
   low=math.inf
   for cols,cost in profiles:
    val=0.
    for j,t in cols:
     s=float(row[j])
     if math.isfinite(s):val=max(val,abs(s-t)-0.00001)
    low=min(low,val+cost)
   return low
  return bound

 def route(self,latlon_a,latlon_b,max_m=300,timeout=12.):
  # Search and shorten in a stable direction, regardless of pin order.
  if self.native and os.getenv('WATER_ATLAS_SMOOTH')=='1' and tuple(latlon_a)>tuple(latlon_b):
   r=self.route(latlon_b,latlon_a,max_m,timeout)
   if 'Route' in r:
    r['Route'].reverse()
    r['SnappedA'],r['SnappedB']=r['SnappedB'],r['SnappedA']
   elif 'snap_a_m' in r:
    r['snap_a_m'],r['snap_b_m']=r['snap_b_m'],r['snap_a_m']
   return r
  start=P(latlon_a);finish=P(latlon_b)
  la,sa=self.anchor(start,max_m);lb,sb=self.anchor(finish,max_m)
  if not la or not lb:return {'error':'point_not_in_water','snap_a_m':sa,'snap_b_m':sb}
  if self.has_components:
   shared={self.component(a.id) for a in la}&{self.component(b.id) for b in lb}
   if not shared:return {'error':'no_connected_path'}
   la=[a for a in la if self.component(a.id) in shared]
   lb=[a for a in lb if self.component(a.id) in shared]
  def result(v):
   clean=[v[0]]
   for p in v[1:]:
    if p!=clean[-1]:clean.append(p)
   if len(clean)==1:clean.append(clean[0])
   return {'Route':[latlon(p) for p in clean],'DistanceM':round(sum(dist(x,y) for x,y in zip(clean,clean[1:]))),
    'SnappedA':round(sa),'SnappedB':round(sb),'GridM':0,'Source':'Водный атлас OSM'}
  candidates=[]
  for a in la:
   for b in lb:
    if a.edge>=0 and a.edge==b.edge:
     candidates.append(coords(substring(self.geometry(a.edge),a.t,b.t)))
    elif a.tri>=0 and a.tri==b.tri:
     candidates.append([a.chain[0],b.chain[0]])
  goal={}
  for a in lb:
   if a.id not in goal or a.cost<goal[a.id].cost:goal[a.id]=a
  alt=self.goal_landmark(goal.values())
  def h(n):
   straight=dist(self.xy(n),finish)-sb
   return max(straight,alt(n)) if alt else straight
  bound=min((sum(dist(a,b) for a,b in zip(k,k[1:])) for k in candidates),default=math.inf)
  if self.native:
   reply=self.native.search(la,lb,timeout,bound)
   error=reply.get('error')
   if error=='no_better_path':
    if candidates:return min(map(result,candidates),key=lambda r:r['DistanceM'])
    return {'error':'no_connected_path'}
   if error:return {'error':error}
   track=list(la[reply['a']].chain)
   edges=reply.get('edges',[])
   if os.getenv('WATER_ATLAS_SMOOTH')=='1':
    self.native_track(edges,track)
   else:
    for e in edges:
     points=coords(self.geometry(abs(e)))
     track.extend(points if e>0 else reversed(points))
   track.extend(reversed(lb[reply['b']].chain))
   if self.visibility is not None:
    track=self.visibility.shorten(track)
   return result(track)
  q=[];best={};parents={};seed={}
  for a in la:
   if a.id not in best or a.cost<best[a.id]:
    best[a.id]=a.cost;seed[a.id]=a
    heapq.heappush(q,(a.cost+h(a.id),a.id))
  end=None; expire=time.monotonic()+timeout
  while q:
   f,n=heapq.heappop(q)
   if f>=bound:break
   if time.monotonic()>expire:return {'error':'query_budget_exceeded'}
   cost=best[n]
   if f>cost+h(n)+1e-7:continue
   if n in goal and cost+goal[n].cost<bound:
    end=n;bound=cost+goal[n].cost
   for k,m,w,orientation in self.neighbors(n):
    v=cost+w
    if v<best.get(m,math.inf):
     best[m]=v;parents[m]=(n,k,orientation)
     heapq.heappush(q,(v+h(m),m))
  if end is not None:
   tail=goal[end];edges=[];x=end
   while x in parents:
    x,e,fwd=parents[x];edges.append((e,fwd))
   track=list(seed[x].chain)
   for e,fwd in reversed(edges):
    points=coords(self.geometry(e))
    track.extend(points if fwd else reversed(points))
   track.extend(reversed(tail.chain))
   if self.visibility is not None:
    track=self.visibility.shorten(track)
   return result(track)
  if candidates:return min(map(result,candidates),key=lambda r:r['DistanceM'])
  return {'error':'no_connected_path'}
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('atlas');p.add_argument('alat',type=float);p.add_argument('alon',type=float);p.add_argument('blat',type=float);p.add_argument('blon',type=float)
 a=p.parse_args()
 print(json.dumps(Atlas(a.atlas).route((a.alat,a.alon),(a.blat,a.blon))))