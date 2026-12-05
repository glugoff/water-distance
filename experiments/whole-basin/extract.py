"""Extract OSM waterways, water polygons and obstacles into an inspectable SQLite snapshot."""
import argparse,array,json,sqlite3,struct,time
from collections import Counter
from pathlib import Path
import osmium
from shapely import from_wkb,make_valid,prepare
from shapely.geometry import Point,box,shape
TAGS={'river','stream','canal'}
BARRIERS={'dam','weir','waterfall','lock_gate'}
OPEN={'river','canal','reservoir','lake','pond','oxbow','lagoon','basin','lock'}
def quality(p):
 return p['waterway'] in BARRIERS or p['barrier'] in BARRIERS
def get(o,k):
 return o.tags.get(k,'')
def select_area(o):
 typ=get(o,'water')
 return typ in OPEN or get(o,'waterway')=='riverbank' or get(o,'landuse')=='reservoir' or (get(o,'natural')=='water' and typ not in {'wastewater','fishpond'})
def norm(o):
 return {k:v for k,v in o.tags if k in {'name','name:ru','waterway','water','natural','landuse','intermittent','ford','lock','boat','tunnel','covered','layer','barrier','height','source','operator','wikidata'}}
def dump(o):return json.dumps(norm(o),ensure_ascii=False,separators=(',',':'))
def hexbin(x):return bytes.fromhex(x) if isinstance(x,str) else bytes(x)
def prepared(g):
 prepare(g);return g
def main(a):
 scope=prepared(shape(json.loads(a.scope.read_bytes())['geometry']).buffer(.018))
 limits=scope.bounds
 # Avoid allocating giant object arrays for the full extract. Only the
 # compiled OSM location cache and filtered SQLite batches stay resident.
 tmp=Path(str(a.out)+'.building')
 if a.out.exists():raise SystemExit(f'refusing to overwrite {a.out}')
 if tmp.exists():raise SystemExit(f'incomplete database exists: {tmp}; use a new output path or inspect it')
 db=sqlite3.connect(tmp)
 db.executescript('''
 PRAGMA journal_mode=DELETE;
 PRAGMA synchronous=NORMAL;
 CREATE TABLE meta(k TEXT PRIMARY KEY,v TEXT NOT NULL);
 CREATE TABLE ways(id INTEGER PRIMARY KEY,kind TEXT,name TEXT,tags TEXT,geom BLOB,nodes BLOB);
 CREATE TABLE water(id INTEGER NOT NULL,kind TEXT,name TEXT,tags TEXT,geom BLOB,PRIMARY KEY(id,kind));
 CREATE TABLE barriers(id INTEGER NOT NULL,kind TEXT,tags TEXT,geom BLOB,PRIMARY KEY(id,kind));
 ''')
 counts=Counter()
 w= osmiun_factory()
 mark=time.monotonic()
 batch={tbl:[] for tbl in ('ways','water','barriers')}
 SQL={'ways':'INSERT OR REPLACE INTO ways VALUES(?,?,?,?,?,?)',
      'water':'INSERT OR REPLACE INTO water VALUES(?,?,?,?,?)',
      'barriers':'INSERT OR REPLACE INTO barriers VALUES(?,?,?,?)'}
 def add(tbl,row):
  batch[tbl].append(row);counts[tbl]+=1
  if len(batch[tbl])>=2500:
   db.executemany(SQL[tbl],batch[tbl]);batch[tbl].clear()
   if sum(counts.values())%2500<3:
    db.commit();print('extract',dict(counts),'seconds',round(time.monotonic()-mark),flush=True)
 def scoped(g):
  x,y,X,Y=g.bounds
  a,b,A,B=limits
  return not(x>A or X<a or y>B or Y<b) and scope.intersects(g)
 area_tags=osmium.filter.TagFilter(('natural','water'),('landuse','reservoir'),('waterway','riverbank'),('water','reservoir'),('water','river'),('water','lock'))
 keys=osmium.filter.KeyFilter('waterway','water','natural','barrier','landuse')
 fp=osmium.FileProcessor(str(a.pbf)).with_locations(a.index).with_areas(area_tags).with_filter(keys)
 for o in fp:
  k=o.type_str()
  wtype=get(o,'waterway'); btype=get(o,'barrier'); wname=get(o,'name:ru') or get(o,'name')
  q=wtype if wtype in BARRIERS else btype if btype in BARRIERS else ''
  if k=='n' and q:
   x,y=o.location.lon,o.location.lat
   if limits[0]<=x<=limits[2] and limits[1]<=y<=limits[3] and scope.covers(Point(x,y)):
    add('barriers',(o.id*2+1,q,dump(o),hexbin(w.create_point(o))))
  elif k=='w' and (wtype in TAGS or q):
   try: geo=hexbin(w.create_linestring(o, osmium.geom.use_nodes.ALL)); g=from_wkb(geo)
   except (RuntimeError,ValueError):
    counts['missing_way_nodes']+=1;continue
   if not g.is_empty and scoped(g):
    if q:add('barriers',(o.id*2,q,dump(o),geo))
    else:
     ids=array.array('q',(n.ref for n in o.nodes))
     add('ways',(o.id,wtype,wname,dump(o),geo,ids.tobytes()))
  elif k=='a' and select_area(o):
   try:geo=hexbin(w.create_multipolygon(o));g=from_wkb(geo)
   except (RuntimeError,ValueError):
    counts['invalid_areas']+=1;continue
   if not g.is_empty and scoped(g):
    if not g.is_valid:g=make_valid(g);geo=g.wkb
    add('water',(o.id,get(o,'water') or 'water',wname,dump(o),geo))
 for t in batch:
  if batch[t]:db.executemany(SQL[t],batch[t])
 db.executemany('INSERT INTO meta VALUES (?,?)',[('source',str(a.pbf)),('scope',str(a.scope)),
              ('counts',json.dumps(counts)),('encoding','way node ids little-endian signed 64-bit, geometry WKB lon/lat')])
 db.commit();db.close()
 tmp.replace(a.out)
 print('DONE',dict(counts),'seconds',round(time.monotonic()-mark),flush=True)
def osmiun_factory():return osmium.geom.WKBFactory()
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('pbf',type=Path);p.add_argument('scope',type=Path);p.add_argument('out',type=Path)
 p.add_argument('--index',default='sparse_mem_array')
 main(p.parse_args())