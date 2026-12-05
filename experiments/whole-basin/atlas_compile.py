"""Compile a single disk atlas, with raw OSM junctions and wet reservoir portals."""
import argparse,array,json,math,sqlite3,struct,time
from collections import Counter,defaultdict
from pathlib import Path
from contextlib import closing
from shapely import STRtree,from_wkb,union_all
from shapely.geometry import Point,LineString,Polygon
from shapely.ops import substring,transform
from cases import reservoir_records,parts
from audit_offline import PROJ,barrier_shape
from mesh import Reservoir

def pts(g):
 if g.geom_type=='Point':return [g]
 return [Point(p) for l in parts(g,'LineString') for p in (l.coords[0],l.coords[-1])]+list(parts(g,'Point'))
def packgeom(g):
 return g.wkb
def attach_points(mesh,p):
 v=p.coords[0]
 found=mesh.anchors(v)
 return found
def d(a,b):return math.dist(a,b)
def validline(g,a,b):
 return g.covers(LineString([a,b])) if a!=b else True

def compile_components(db):
 """Record exact undirected reachability once, without searching every failed route."""
 node_ids=[r[0] for r in db.execute('SELECT id FROM vertices ORDER BY id')]
 ordinals={node:i for i,node in enumerate(node_ids)}
 parent=array.array('I',range(len(node_ids)))
 size=array.array('I',[1])*len(node_ids)
 def root(i):
  while parent[i]!=i:
   parent[i]=parent[parent[i]];i=parent[i]
  return i
 for a,b in db.execute('SELECT a,b FROM edges'):
  x,y=root(ordinals[a]),root(ordinals[b])
  if x==y:continue
  if size[x]<size[y]:x,y=y,x
  parent[y]=x;size[x]+=size[y]
 db.execute('CREATE TABLE components(id INTEGER PRIMARY KEY, component INTEGER NOT NULL)')
 db.executemany('INSERT INTO components VALUES(?,?)',((n,node_ids[root(i)]) for i,n in enumerate(node_ids)))
 print('connected components',sum(i==p for i,p in enumerate(parent)),'vertices',len(node_ids),flush=True)

class Atlas:
 def __init__(self,out):
  if out.exists():raise FileExistsError(out)
  self.final=out;self.tmp=out.with_suffix('.building.sqlite')
  if self.tmp.exists():raise FileExistsError(self.tmp)
  self.db=sqlite3.connect(self.tmp)
  self.db.executescript('''
   PRAGMA journal_mode=DELETE;
   PRAGMA synchronous=NORMAL;
   CREATE TABLE meta (k TEXT PRIMARY KEY,v TEXT NOT NULL);
   CREATE TABLE vertices(id INTEGER PRIMARY KEY,x REAL NOT NULL,y REAL NOT NULL);
   CREATE TABLE edges(id INTEGER PRIMARY KEY,a INTEGER NOT NULL,b INTEGER NOT NULL,cost REAL NOT NULL,
                      kind TEXT NOT NULL,source TEXT,geom BLOB NOT NULL);
   CREATE VIRTUAL TABLE edge_bounds USING rtree(id,minx,maxx,miny,maxy);
   CREATE TABLE triangles(id INTEGER PRIMARY KEY,anchor INTEGER NOT NULL,geom BLOB NOT NULL);
   CREATE VIRTUAL TABLE triangle_bounds USING rtree(id,minx,maxx,miny,maxy);
   ''')
  self.last=0;self.seq=0
  self.nodes=[];self.list=[];self.bbox=[];self.tris=[];self.tri_bounds=[];self.tri_seq=0
 def synthetic(self,p):
  self.last-=1;self.vertex(self.last,p);return self.last
 def vertex(self,id,p):
  self.nodes.append((id,p[0],p[1]))
  if len(self.nodes)>=24000:self.flush()
 def edge(self,a,b,g,kind,source):
  if a==b or g.is_empty or (g.length<.001 and kind!='water_portal'):return
  self.seq+=1
  self.list.append((self.seq,a,b,g.length,kind,str(source),g.wkb))
  x,y,X,Y=g.bounds
  self.bbox.append((self.seq,x,X,y,Y))
  if len(self.list)>=12000:self.flush()
 def triangle(self,anchor,g):
  self.tri_seq+=1
  self.tris.append((self.tri_seq,anchor,g.wkb))
  x,y,X,Y=g.bounds
  self.tri_bounds.append((self.tri_seq,x,X,y,Y))
  if len(self.tris)>=12000:self.flush()
 def flush(self):
  self.db.executemany('INSERT OR IGNORE INTO vertices VALUES(?,?,?)',self.nodes)
  self.db.executemany('INSERT INTO edges VALUES(?,?,?,?,?,?,?)',self.list)
  self.db.executemany('INSERT INTO edge_bounds VALUES(?,?,?,?,?)',self.bbox)
  self.db.executemany('INSERT INTO triangles VALUES(?,?,?)',self.tris)
  self.db.executemany('INSERT INTO triangle_bounds VALUES(?,?,?,?,?)',self.tri_bounds)
  self.nodes.clear();self.list.clear();self.bbox.clear();self.tris.clear();self.tri_bounds.clear()
  self.db.commit()
 def close(self,metadata):
  self.flush()
  self.db.execute('CREATE INDEX edges_a ON edges(a)')
  self.db.execute('CREATE INDEX edges_b ON edges(b)')
  self.db.execute('CREATE INDEX edges_source ON edges(source,kind)')
  compile_components(self.db)
  self.db.executemany('INSERT INTO meta VALUES(?,?)',metadata.items())
  self.db.commit();self.db.close()
  self.tmp.replace(self.final)

def construct(src,out,ignore_obstructions=False):
 with closing(sqlite3.connect(src)) as db:
  _construct(src,out,db,ignore_obstructions)

def _construct(src,out,db,ignore_obstructions=False):
 atlas=Atlas(out)
 input_water=list(reservoir_records(db))
 raw=[transform(PROJ,g) for _,_,g,_ in input_water]
 cuts=[barrier_shape(transform(PROJ,from_wkb(w))) for w, in db.execute("SELECT geom FROM barriers WHERE kind IN ('dam','weir','waterfall')")]
 cuts=[g.buffer(2) if g.geom_type=='Point' else g for g in cuts if not g.is_empty]
 if ignore_obstructions:cuts=[]
 stop=STRtree(cuts)
 mesh=[];verts=[]
 for i,surface in enumerate(raw):
  r=Reservoir(surface,[cuts[j] for j in stop.query(surface,predicate='intersects')])
  mesh.append(r); ids=[atlas.synthetic(p) for p in r.centers];verts.append(ids)
  for aid,triangle in zip(ids,r.tris):atlas.triangle(aid,triangle)
  for a,es in enumerate(r.adj):
   for b,portal,_ in es:
    if b>a:
     atlas.edge(ids[a],ids[b],LineString([r.centers[a],portal,r.centers[b]]),'water_mesh',input_water[i][0])
 it=STRtree([m.area for m in mesh])
 def dock(id,xy,i):
  any=False
  for t in attach_points(mesh[i],Point(xy)):
   if xy!=mesh[i].centers[t]:
    atlas.edge(id,verts[i][t],LineString([xy,mesh[i].centers[t]]),'water_portal',input_water[i][0])
   else:
    atlas.edge(id,verts[i][t],LineString([xy,xy]),'water_portal',input_water[i][0])
   any=True
  return any
 # Adjacent OSM water outlines share measurable water, not just a point.
 seams=0
 for i,m in enumerate(mesh):
  for j in it.query(m.area,predicate='intersects'):
   j=int(j)
   if j<=i:continue
   cross=m.area.intersection(mesh[j].area)
   if cross.area>1:
    v=cross.representative_point()
   else:
    # An area sliver or collection can have a long perimeter but is
    # not a line seam. Only interpolate an actual shared wet line.
    seam=max(parts(cross,'LineString'),key=lambda g:g.length,default=None)
    if seam is None or seam.length<=3:continue
    v=seam.interpolate(.5,normalized=True)
   if not m.anchors(v.coords[0]) or not mesh[j].anchors(v.coords[0]):continue
   pid=atlas.synthetic(v.coords[0]);dock(pid,v.coords[0],i);dock(pid,v.coords[0],j);seams+=1
 print('reservoir surfaces',len(mesh),'water edges',atlas.seq,'seams',seams,flush=True)
 # Count raw OSM references so one edge may retain its entire meander
 # until the next junction instead of creating a node at each bend.
 degree=Counter()
 for (n,) in db.execute('SELECT nodes FROM ways'):
  ids=array.array('q');ids.frombytes(n)
  degree.update(set(ids))
 processed=0;blocked=0;water_ports=0
 for wid,kind,tags,wkb,nodes in db.execute('SELECT id,kind,tags,geom,nodes FROM ways ORDER BY id'):
  ids=array.array('q');ids.frombytes(nodes)
  line=transform(PROJ,from_wkb(wkb))
  if line.geom_type!='LineString' or len(ids)!=len(line.coords) or line.length<.001:continue
  p=list(line.coords)
  track=[0.]
  for u,v in zip(p,p[1:]):track.append(track[-1]+d(u,v))
  ev={0.:(int(ids[0]),p[0]),track[-1]:(int(ids[-1]),p[-1])}
  for i,n in enumerate(ids[1:-1],1):
   if degree[n]>1:ev[track[i]]=(int(n),p[i])
  # Remove the portions on a dam footprint; cut only the affected way.
  near=stop.query(line.buffer(1.5),predicate='intersects')
  obstacle=union_all([cuts[q].buffer(1.5) for q in near]) if len(near) else None
  if obstacle is not None and not obstacle.is_empty and json.loads(tags).get('lock')!='yes':
   for v in pts(line.intersection(obstacle.boundary)):
    at=line.project(v)
    if 0<at<track[-1] and at not in ev:
     xy=line.interpolate(at).coords[0];ev[at]=(atlas.synthetic(xy),xy)
  for bi in it.query(line,predicate='intersects'):
   bi=int(bi);m=mesh[bi]
   found=[v for v in (Point(p[0]),Point(p[-1])) if m.area.covers(v)]
   # Match the source way to a real part of the water surface. For a
   # boundary crossing take the point one metre inside that same segment.
   for l in parts(line.intersection(m.area),'LineString'):
    if l.length>2:
     found+=[l.interpolate(min(1.0,l.length/4)),l.interpolate(max(l.length-1.0,l.length*3/4))]
   for v in found:
    at=line.project(v);xy=line.interpolate(at).coords[0]
    near_node=next((t for t in (at,0.,track[-1]) if t in ev and abs(t-at)<.002),None)
    if near_node is None:ev[at]=(atlas.synthetic(xy),xy);near_node=at
    node,coord=ev[near_node]
    if dock(node,coord,bi):water_ports+=1
  events=sorted(ev.items())
  for (at,(a,u)),(bt,(b,v)) in zip(events,events[1:]):
   atlas.vertex(a,u);atlas.vertex(b,v)
   if bt-at<.001:continue
   g=substring(line,at,bt)
   if obstacle is not None and not obstacle.is_empty and json.loads(tags).get('lock')!='yes' and obstacle.covers(g.interpolate(.5,normalized=True)):
    blocked+=1;continue
   atlas.edge(a,b,g,kind,wid)
  processed+=1
  if processed%5000==0:print('waterways',processed,'total edges',atlas.seq,flush=True)
 print('Atlas:',processed,'ways;',len(mesh),'open-water meshes;',water_ports,'way/water connections;',blocked,'blocked segments;',atlas.seq,'edges',flush=True)
 atlas.close({'projected':'LAEA WGS84 55N 48E','source':str(src),'measurement_only':'true','ignore_obstructions':str(ignore_obstructions).lower()})
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('source',type=Path);p.add_argument('out',type=Path);p.add_argument('--ignore-obstructions',action='store_true');a=p.parse_args()
 construct(a.source,a.out,a.ignore_obstructions)