"""Export the exact existing undirected routing adjacency, without changing weights."""
import argparse
import json
from pathlib import Path
import sqlite3, struct
import numpy as np

def export(atlas,path):
    if path.exists():
        raise FileExistsError(path)
    db=sqlite3.connect(atlas.resolve().as_uri()+"?mode=ro",uri=True)
    ids=np.fromiter((i for i, in db.execute("SELECT id FROM vertices ORDER BY id")),dtype="<i8")
    e=np.fromiter(db.execute("SELECT a,b,id,cost FROM edges"),
                  dtype=[("a","<i8"),("b","<i8"),("id","<i8"),("w","<f8")])
    if len(e) and e["id"].max()>2147483647:
        raise ValueError("edge IDs do not fit native format")
    u,v=(np.searchsorted(ids,e[k]).astype("<u4") for k in ("a","b"))
    src,dst=np.r_[u,v],np.r_[v,u]
    order=np.argsort(src,kind="stable")
    offsets=np.r_[0,np.bincount(src,minlength=len(ids)).cumsum()].astype("<u4")
    tmp=path.with_suffix(".building")
    with tmp.open("xb") as f:
        f.write(struct.pack("<8sII",b"WATERG01",len(ids),len(dst)))
        for a in (ids,offsets,dst[order],np.r_[e["id"],-e["id"]][order].astype("<i4"),np.tile(e["w"],2)[order]):
            a.tofile(f)
    db.close()
    tmp.replace(path)
    stat=atlas.stat()
    path.with_suffix(".json").write_text(json.dumps({"bytes":stat.st_size,"mtime_ns":stat.st_mtime_ns}))
    print("compact native atlas",len(ids),"vertices",len(e),"original edges",path.stat().st_size,"bytes")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("atlas",type=Path);p.add_argument("out",type=Path)
    a=p.parse_args();export(a.atlas,a.out)
