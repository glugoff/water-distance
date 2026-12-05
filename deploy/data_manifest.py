"""Seal matching atlas files and verify an unpacked copy before enabling it."""
import argparse, hashlib, json, shutil, sqlite3, tarfile
from pathlib import Path

ASSETS = ('atlas.sqlite', 'atlas-native.graph', 'visibility.sqlite')
ID = 'volga-kama-2026-12-04-distance'
SOURCE = 'https://download.geofabrik.de/russia.html'

def digest(path):
    with path.open('rb') as stream:
        h = hashlib.sha256()
        for block in iter(lambda: stream.read(1024*1024), b''):
            h.update(block)
        return h.hexdigest()

def metadata(path):
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True) as db:
        flag = db.execute("select v from meta where k='ignore_obstructions'").fetchone()
        if flag != ('true',):
            raise ValueError('expected the distance atlas, not the old strict atlas')

def pack(work, out):
    measure = work/'measure'
    atlas = measure/'atlas.sqlite'
    stat = atlas.stat()
    stamp = json.loads((measure/'atlas-native.json').read_text(encoding='utf-8'))
    if stamp != {'bytes':stat.st_size,'mtime_ns':stat.st_mtime_ns}:
        raise ValueError('local graph and atlas do not match')
    metadata(atlas)
    paths = (atlas, measure/'atlas-native.graph', work/'visibility.sqlite')
    entries = {p.name:{'bytes':p.stat().st_size,'sha256':digest(p)} for p in paths}
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    manifest = out/'manifest.json'
    manifest.write_text(json.dumps({'id':ID,'format':1,'basin':'volga-kama','mode':'distance',
                                    'source':SOURCE,'files':entries}, indent=2)+'\n', encoding='utf-8')
    bundle = out/(ID+'.tar.gz')
    pending = bundle.with_suffix('.part')
    with tarfile.open(pending,'w:gz',compresslevel=3) as tar:
        for path in (*paths,manifest):
            tar.add(path,arcname=path.name,recursive=False)
    pending.rename(bundle)
    (out/(bundle.name+'.sha256')).write_bytes((digest(bundle)+'  '+bundle.name+'\n').encode('ascii'))
    print(bundle.name,bundle.stat().st_size,flush=True)

def verify(path,engine):
    manifest = json.loads((path/'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('format')!=1 or manifest.get('mode')!='distance' or set(manifest.get('files',{}))!=set(ASSETS):
        raise ValueError('unsupported data manifest')
    for name in ASSETS:
        item=manifest['files'][name];p=path/name
        if p.is_symlink() or not p.is_file() or p.stat().st_size!=item['bytes'] or digest(p)!=item['sha256']:
            raise ValueError('checksum mismatch: '+name)
    atlas=path/'atlas.sqlite'
    metadata(atlas)
    stat = atlas.stat()
    # Cross-filesystem copies need a new timestamp stamp, but only once
    # the SQLite, graph and visibility data have been verified together.
    temp_engine=path/'fastsearch.tmp'
    with engine.open('rb') as src,temp_engine.open('xb') as dst:
        shutil.copyfileobj(src,dst)
    temp_engine.chmod(0o755)
    temp_engine.replace(path/'fastsearch')
    stamp=path/'atlas-native.json'
    tmp=stamp.with_suffix('.tmp')
    with tmp.open('x',encoding='utf-8') as stream:
        json.dump({'bytes':stat.st_size,'mtime_ns':stat.st_mtime_ns},stream)
    tmp.replace(stamp)
    print('verified',manifest['id'],flush=True)

def pack_app(source,out):
    def posix(member):
        if not (member.isfile() or member.isdir()):
            raise ValueError('unexpected member: '+member.name)
        member.uid=0;member.gid=0;member.uname='root';member.gname='root'
        member.mode=0o755 if member.isdir() or member.name.startswith('bin/') else 0o644
        return member
    with tarfile.open(out,'w:gz',compresslevel=3) as tar:
        for path in sorted(source.iterdir()):
            tar.add(path,arcname=path.name,filter=posix)
    out.with_suffix(out.suffix+'.sha256').write_bytes((digest(out)+'  '+out.name+'\n').encode('ascii'))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    sub=p.add_subparsers(dest='action',required=True)
    a=sub.add_parser('pack');a.add_argument('work',type=Path);a.add_argument('out',type=Path)
    a=sub.add_parser('pack-app');a.add_argument('source',type=Path);a.add_argument('out',type=Path)
    a=sub.add_parser('verify');a.add_argument('data',type=Path);a.add_argument('engine',type=Path)
    s=p.parse_args()
    if s.action=='pack':pack(s.work,s.out)
    elif s.action=='pack-app':pack_app(s.source,s.out)
    else:verify(s.data,s.engine)
