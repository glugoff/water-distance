
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createServer} from 'node:http';
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import {join,extname} from 'node:path';
import {tmpdir} from 'node:os';

const chrome=process.env.CHROME || (process.platform==='win32'?'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe':'chromium');
const version=JSON.parse(await readFile(new URL('../package.json',import.meta.url),'utf8')).version;
const wait=ms=>new Promise(r=>setTimeout(r,ms));
let pageURL=process.env.UI_URL;
const types={'.html':'text/html; charset=utf-8','.js':'application/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png'};
let testSnapshot;
const testShareID='SharedTestRoute1';
const testServer=createServer(async(req,res)=>{
 const pathname=new URL(req.url,'http://localhost').pathname;
 if(pathname==='/api/snap'){
  res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({Lat:55.779,Lon:49.103,DistanceM:453,Found:true,LimitM:500}));return;
 }
 if(pathname==='/api/route'){
  res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({
   Route:[[55.7865763,48.9850545],[55.7865178,49.0273284]],DistanceM:2640,Source:'Водный атлас OSM',GridM:0,SnappedA:316,SnappedB:25
  }));return;
 }
 if(pathname==='/api/shared'&&req.method==='POST'){
  let body='';for await(const chunk of req)body+=chunk;
  testSnapshot=JSON.parse(body);
  res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({id:testShareID}));return;
 }
 if(pathname==='/api/shared/'+testShareID&&testSnapshot){
  res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify(testSnapshot));return;
 }
 const staticPath=pathname==='/'?'index.html':pathname.slice(1);
 if(!/^[a-zA-Z0-9./-]+$/.test(staticPath)||staticPath.split('/').includes('..')){res.writeHead(400).end();return}
 try{
  const b=await readFile(new URL('./dist/'+staticPath,import.meta.url));
  res.writeHead(200,{'Content-Type':types[extname(staticPath)]||'application/octet-stream'}).end(b);
 }catch{res.writeHead(404).end()}
});
if(!pageURL){
 await new Promise(r=>testServer.listen(0,'127.0.0.1',r));
 pageURL='http://127.0.0.1:'+testServer.address().port+'/';
}
const profile=await mkdtemp(join(tmpdir(),'povode-ui-'));
const browser=spawn(chrome,['--headless=new',...(process.platform==='linux'?['--no-sandbox']:[]),'--disable-gpu','--disable-background-networking','--disable-extensions','--no-first-run','--remote-debugging-port=0','--host-resolver-rules=MAP tile.openstreetmap.org ~NOTFOUND','--user-data-dir='+profile,'about:blank'],{windowsHide:true,stdio:'ignore'});
try{
 let port;
 for(let i=0;!port&&i<100;i++){try{port=(await readFile(join(profile,'DevToolsActivePort'),'utf8')).split(/\r?\n/)[0]}catch{await wait(80)}}
 assert.ok(port,'Chromium started');
 const tabs=await fetch('http://127.0.0.1:'+port+'/json/list').then(r=>r.json());
 const sock=new WebSocket(tabs.find(t=>t.type==='page').webSocketDebuggerUrl);
 await new Promise((ok,no)=>{sock.addEventListener('open',ok,{once:true});sock.addEventListener('error',no,{once:true})});
 try{
  let seq=0;
  let sharedGets=0, routeGets=0;
  const calls=new Map();
  sock.onmessage=e=>{const o=JSON.parse(e.data);calls.get(o.id)?.(o);if(o.method==="Network.requestWillBeSent"){const p=new URL(o.params.request.url).pathname;if(p.startsWith("/api/shared/"))sharedGets++;if(p==="/api/route")routeGets++}};
  const rpc=(method,params={})=>new Promise((ok,no)=>{
   const id=++seq;const t=setTimeout(()=>{calls.delete(id);no(Error('Timed out: '+method))},10000);
   calls.set(id,o=>{clearTimeout(t);calls.delete(id);o.error?no(Error(o.error.message)):ok(o.result)});
   sock.send(JSON.stringify({id,method,params}));
  });
  const run=async expression=>{
   const o=await rpc('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
   if(o.exceptionDetails)throw Error(o.exceptionDetails.exception?.description||o.exceptionDetails.text);
   return o.result.value;
  };
  const tap=async(sel,mobile)=>{
   const [x,y]=await run("(()=>{const r=document.querySelector("+JSON.stringify(sel)+").getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()");
   if(mobile){
    await rpc('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y}]});
    await rpc('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
   }else{
    for(const type of ['mousePressed','mouseReleased'])await rpc('Input.dispatchMouseEvent',{type,x,y,button:'left',clickCount:1});
   }
  };
  const until=async expression=>{
   for(let i=0;i<75;i++){if(await run(expression))return;await wait(100)}
   assert.fail('Condition not reached: '+expression);
  };
  await rpc('Network.enable');
  for(const [width,height,mobile] of [[1280,780,false],[390,844,true],[320,568,true]]){
   await rpc('Page.navigate',{url:'about:blank'});
   await rpc('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:mobile?2:1,mobile});
   await rpc('Emulation.setTouchEmulationEnabled',{enabled:mobile});
   await rpc('Page.navigate',{url:pageURL});
   await until('typeof map !== "undefined" && !!document.querySelector(".leaflet-control-zoom-in")');
   assert.equal(await run("document.querySelector('.brand,.fine')===null"),true);
   assert.equal(await run("document.querySelector('#status').textContent"),'');
   assert.equal(await run("document.querySelector('#share').hidden"),true);
   assert.equal(await run("getComputedStyle(document.querySelector('#clear')).display"),'none');
   const panelWidth=()=>run("document.querySelector('.panel').getBoundingClientRect().width");
   const idleWidth=await panelWidth();
   assert.ok(idleWidth<=235,'idle panel tightly fits visible buttons: '+idleWidth);
   assert.ok(await run("document.querySelector('.panel').getBoundingClientRect().right-document.querySelector('#pick-b').getBoundingClientRect().right<=16"),'no surplus to the right of the buttons');
   assert.equal(await run("document.querySelector('#locate').getBoundingClientRect().width===document.querySelector('#locate').getBoundingClientRect().height"),true);
   assert.equal(await run("document.body.scrollWidth <= innerWidth"),true);
   const rightControls=await run(`['#about','#trip-settings','.leaflet-control-zoom-in','.leaflet-control-zoom-out','#locate'].map(sel=>{
    const button=document.querySelector(sel), r=button.getBoundingClientRect(), face=getComputedStyle(button,'::before');
    const hits=document.elementFromPoint(r.left+1,r.top+1)?.closest(sel)===button &&
     document.elementFromPoint(r.right-1,r.bottom-1)?.closest(sel)===button;
    return {sel,width:r.width,height:r.height,faceWidth:face.width,faceHeight:face.height,top:r.top,bottom:r.bottom,right:r.right,hits};
   })`);
   if(mobile){
    for(const c of rightControls){
     assert.deepEqual([c.width,c.height,c.faceWidth,c.faceHeight,c.hits],[44,44,'36px','36px',true],'small visible face; whole button is tappable: '+c.sel);
     assert.equal(c.right,rightControls[0].right,'right controls line up');
    }
    for(let i=1;i<rightControls.length;i++){
     const gap=rightControls[i].top-rightControls[i-1].bottom;
     assert.ok(gap>=0&&gap<=3,'touch targets do not overlap and have minimal gaps');
    }
   }else{
    assert.deepEqual(rightControls.map(c=>[c.width,c.height]),[[44,44],[44,44],[40,39],[40,39],[44,44]],'desktop control sizes stay the same');
    assert.ok(rightControls.every(c=>c.faceWidth==='auto'),'mobile coating is not used on desktop');
   }
   assert.equal(await run("document.querySelector('#about').getBoundingClientRect().bottom <= document.querySelector('.leaflet-control-zoom-in').getBoundingClientRect().top"),true);
   assert.equal(await run("document.querySelector('.leaflet-control-attribution a[href*=openstreetmap]')!==null"),true);
   assert.equal(await run("(async()=>{const r=await fetch(document.querySelector('link[rel=icon]').href);return r.ok&&r.headers.get('content-type').includes('image/svg+xml')})()"),true);
   await tap('#about',mobile);
   assert.equal(await run("document.querySelector('#about-dialog').open && !points.a && !points.b"),true);
   const help=await run("document.querySelector('#about-dialog').innerText");
   const tripHelp=await run("Array.from(aboutDialog.querySelectorAll('h2')).find(h=>h.textContent==='Топливо и время в пути').nextElementSibling.innerText");
   assert.ok(tripHelp.length<180&&!tripHelp.includes('«ОК»')&&!tripHelp.includes('Крестик'),'help only explains trip calculations');
   assert.equal(await run("(()=>{const b=aboutDialog.querySelector('.about-close').getBoundingClientRect(),s=aboutDialog.querySelector('.about-close svg').getBoundingClientRect();return Math.abs(b.x+b.width/2-s.x-s.width/2)<.5&&Math.abs(b.y+b.height/2-s.y-s.height/2)<.5})()"),true,'info close icon is centered');
   for(const term of ['Как пользоваться','Волги и Камы','500 м','Топливо и время в пути','не лоция',version,'Что изменилось'])assert.ok(help.includes(term),term);
   assert.equal(await run("(()=>{const r=document.querySelector('dialog').getBoundingClientRect();return r.x>=0&&r.y>=0&&r.right<=innerWidth&&r.bottom<=innerHeight})()"),true);
   if(mobile) await tap('.about-close',mobile);
   else for(const type of ['keyDown','keyUp'])await rpc('Input.dispatchKeyEvent',{type,key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
   await until("!document.querySelector('#about-dialog').open && document.activeElement.id==='about'");
   assert.equal(await run("byId('about').getBoundingClientRect().bottom<=tripButton.getBoundingClientRect().top && tripButton.getBoundingClientRect().bottom<=document.querySelector('.leaflet-control-zoom-in').getBoundingClientRect().top"),true);

   const zoom=await run('map.getZoom()');await tap('.leaflet-control-zoom-in',mobile);await until('map.getZoom()==='+String(zoom+1));
   await tap('#trip-settings',mobile);
   await until("tripDialog.open && tripButton.getAttribute('aria-expanded')==='true'");
   assert.equal(await run("(()=>{const r=tripDialog.getBoundingClientRect();return r.x>=0&&r.y>=0&&r.right<=innerWidth&&r.bottom<=innerHeight})()"),true);
   assert.equal(await run("fuelRate.disabled && fuelRate.placeholder==='Например, 30' && fuelRate.value==='' && speed.disabled && byId('trip-summary').hidden"),true);
   assert.equal(await run("(()=>{const b=tripDialog.querySelector('.about-close').getBoundingClientRect();const s=tripDialog.querySelector('.about-close svg').getBoundingClientRect();return Math.abs(b.x+b.width/2-s.x-s.width/2)<.5&&Math.abs(b.y+b.height/2-s.y-s.height/2)<.5})()"),true,'close icon is centered');
   for(const [id,toggle] of [['#trip-fuel-rate','#trip-fuel-on'],['#trip-speed','#trip-time-on']]){
    assert.equal(await run("(()=>{const f=document.querySelector("+JSON.stringify(id)+");const r=f.getBoundingClientRect();const style=getComputedStyle(f);return style.pointerEvents==='none'&&style.caretColor==='rgba(0, 0, 0, 0)'&&document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)!==f})()"),true,'disabled input has no visible caret or hit target');
    await tap(id,mobile);
    await until("document.activeElement===document.querySelector("+JSON.stringify(id)+") && document.querySelector("+JSON.stringify(toggle)+").checked");
    assert.equal(await run("tripButton.dataset.active==='false' && tripLinkParams().toString()===''"),true,'tap only enables the draft');
    await tap(toggle,mobile);
    assert.equal(await run("document.querySelector("+JSON.stringify(id)+").disabled && !document.querySelector("+JSON.stringify(toggle)+").checked"),true,'checkbox can turn off the setting again');
   }
   await tap('#trip-dialog .about-close',mobile);
   await until("!tripDialog.open && tripButton.getAttribute('aria-expanded')==='false' && document.activeElement===tripButton");
   await tap('#trip-settings',mobile);
   await tap('#trip-fuel-on',mobile);
   assert.equal(await run("tripButton.dataset.active==='false' && !fuelRate.disabled && byId('trip-summary').hidden"),true);
   await tap('#trip-fuel-rate',mobile);
   await until('document.activeElement===fuelRate');
   assert.notEqual(await run("getComputedStyle(fuelRate).caretColor"),'rgba(0, 0, 0, 0)','enabled input accepts focus and shows its caret');
   await tap('#trip-time-on',mobile);
   const input=(id,value)=>run("(()=>{const el=byId("+JSON.stringify(id)+");el.value="+JSON.stringify(value)+";el.dispatchEvent(new Event('input'));return true})()");
   await input('trip-fuel-rate','12,5');
   await input('trip-speed','0');
   assert.equal(await run("speed.getAttribute('aria-invalid')==='true' && !byId('trip-hint').hidden"),true);
   await tap('#trip-ok',mobile);
   assert.equal(await run("tripDialog.open && document.activeElement===speed && tripButton.dataset.active==='false'"),true,'invalid draft is not applied');
   await input('trip-speed','12');
   await tap('#trip-ok',mobile);
   await until("!tripDialog.open && tripButton.getAttribute('aria-expanded')==='false' && document.activeElement===tripButton");
   assert.equal(await run("byId('trip-summary').hidden"),true,'nothing to estimate before routing');
   await run("point('a',{lat:55.778,lng:49.103});true");
   assert.equal(await run("getComputedStyle(document.querySelector('#clear')).display"),'none');
   await run("finishDrag('a',pins.a)");
   assert.equal(await run("notice.hidden && notice.textContent==='' && points.a.lat!==55.778"),true,'snap moves A quietly');
   assert.equal(await panelWidth(),idleWidth,'instructions wrap without widening the panel');
   await run("point('a',{lat:55.7865763,lng:48.9850545});point('b',{lat:55.7865178,lng:49.0273284});window.routeDone=route();true");
   await until('!result.hidden && line?.getLayers().length===2');
   assert.equal(await run("document.querySelector('#clear').hidden"),false);
   assert.ok(await panelWidth()>idleWidth+30,'finished panel expands to fit Reset and Share');
   assert.equal(await run("document.querySelector('.panel').getBoundingClientRect().right<=innerWidth && document.querySelector('#share').getBoundingClientRect().right<=document.querySelector('.panel').getBoundingClientRect().right"),true);
   assert.equal(await run("notice.hidden && notice.textContent===''") ,true,'no successful snap notice');
   assert.match(await run("document.querySelector('#distance').textContent"),/(км| м)$/);
   assert.equal(await run("!result.textContent.includes('по воде') && byId('distance-double').hidden"),true);
   assert.equal(await run("document.querySelector('#status').textContent"),'','no source or grid subtitle after successful route');


   const withEstimatesWidth=await panelWidth();
   assert.equal(await run("!byId('trip-summary').hidden && !byId('trip-fuel-row').hidden && !byId('trip-time-row').hidden"),true);
   const meters=await run('snapshot.distanceM');
   const fuel=meters/1000*12.5/100;
   const expectedFuel=fuel>0&&fuel<.01?'< 0,01 л':new Intl.NumberFormat('ru',{maximumFractionDigits:2}).format(fuel)+' л';
   const minutes=meters/1000/12*60;
   const rounded=Math.round(minutes), hours=Math.floor(rounded/60), remainder=rounded%60;
   const expectedTime=minutes>0&&minutes<1?'< 1 мин':hours?new Intl.NumberFormat('ru').format(hours)+' ч'+(remainder?' '+remainder+' мин':''):rounded+' мин';
   assert.equal(await run("byId('trip-fuel-value').textContent"),expectedFuel);
   assert.equal(await run("byId('trip-time-value').textContent"),expectedTime);
   if(!process.env.UI_URL){assert.equal(expectedFuel,'0,33 л');assert.equal(expectedTime,'13 мин')}
   const countBeforeTripSettings=routeGets;
   const baseDistance=await run("byId('distance').textContent");
   const number=new Intl.NumberFormat('ru',{maximumFractionDigits:2});
   const expectedDistance2=meters*2>=1000?number.format(meters*2/1000)+' км':meters*2+' м';
   const expectedFuel2=fuel*2>0&&fuel*2<.01?'< 0,01 л':number.format(fuel*2)+' л';
   const m2=Math.round(minutes*2), h2=Math.floor(m2/60), r2=m2%60;
   const expectedTime2=minutes*2>0&&minutes*2<1?'< 1 мин':h2?number.format(h2)+' ч'+(r2?' '+r2+' мин':''):m2+' мин';
   const doubles=()=>run("['distance-double','trip-fuel-double','trip-time-double'].map(id=>byId(id).hidden?null:byId(id).textContent)");
   const expectedDoubles=[expectedDistance2,expectedFuel2,expectedTime2].map(value=>'×2 = '+value);
   await tap('#trip-settings',mobile);
   await tap('#trip-double',mobile);
   assert.deepEqual(await doubles(),[null,null,null],'doubling is not applied until OK');
   await tap('#trip-dialog .about-close',mobile);
   await until("!tripDialog.open && tripButton.getAttribute('aria-expanded')==='false'");
   assert.equal(await run("!tripDouble.checked"),true,'closing cancels the draft checkbox');
   await tap('#trip-settings',mobile);
   await tap('#trip-double',mobile);
   await tap('#trip-ok',mobile);
   await until("!tripDialog.open && !byId('distance-double').hidden");
   assert.deepEqual(await doubles(),expectedDoubles);
   const typography=await run(`['distance','trip-fuel-value','trip-time-value','distance-double','trip-fuel-double','trip-time-double'].map(id=>{
    const el=byId(id), style=getComputedStyle(el), box=el.getBoundingClientRect();
    return {size:parseFloat(style.fontSize),weight:Number(style.fontWeight),visible:box.width>0&&box.right<=innerWidth};
   })`);
   const usesMouseSizing=await run("matchMedia('(hover:hover) and (pointer:fine)').matches");
   const screenNumberSize=usesMouseSizing?26:Math.max(24,Math.min(width*.066,30));
   assert.ok(typography.every(t=>t.visible&&Math.abs(t.size-screenNumberSize)<.02),'result sizes match, with a smaller desktop size and unchanged mobile sizes');
   assert.ok(typography.every(t=>t.weight===500),'regular and doubled values have the same weight');
   assert.equal(await run("byId('distance').textContent"),baseDistance);
   assert.equal(await run("document.body.scrollWidth <= innerWidth && byId('share').getBoundingClientRect().right<=innerWidth"),true);
   await tap('#trip-settings',mobile);
   await tap('#trip-double',mobile);
   await tap('#trip-ok',mobile);
   await until("!tripDialog.open && byId('distance-double').hidden");
   await tap('#trip-settings',mobile);
   await input('trip-fuel-rate','50');
   await tap('#trip-time-on',mobile);
   assert.equal(await run("tripLinkParams().toString()"),'fuel=12.5&speed=12','unconfirmed draft is not shared');
   assert.equal(await run("byId('trip-fuel-value').textContent"),expectedFuel,'unconfirmed changes leave the result alone');
   await tap('#trip-dialog .about-close',mobile);
   await until("!tripDialog.open && tripButton.getAttribute('aria-expanded')==='false'");
   assert.equal(await run("fuelOn.checked && timeOn.checked && fuelRate.value==='12,5'"),true,'close discards both values and toggles');
   assert.equal(await run("tripLinkParams().toString()"),'fuel=12.5&speed=12');
   if(!mobile){
    await tap('#trip-settings',false);
    await input('trip-speed','24');
    for(const type of ['keyDown','keyUp'])await rpc('Input.dispatchKeyEvent',{type,key:'Escape',code:'Escape',windowsVirtualKeyCode:27});
    await until("!tripDialog.open && tripButton.getAttribute('aria-expanded')==='false'");
    assert.equal(await run("speed.value"),'12','Escape discards the draft');
   }
   await tap('#trip-settings',mobile);
   await tap('#trip-fuel-on',mobile);
   assert.equal(await run("!byId('trip-fuel-row').hidden"),true,'toggling only edits the draft');
   await tap('#trip-ok',mobile);
   await until("!tripDialog.open && tripButton.getAttribute('aria-expanded')==='false' && byId('trip-fuel-row').hidden && !byId('trip-time-row').hidden");
   await tap('#trip-reset',mobile);
   assert.equal(await run("!fuelOn.checked && !timeOn.checked && byId('trip-summary').hidden && tripButton.dataset.active==='false' && !result.hidden && snapshot!==null"),true);
   assert.equal(await panelWidth(),withEstimatesWidth,'trip estimates do not widen the panel');
   assert.equal(routeGets,countBeforeTripSettings,'editing estimates does not recalculate the route');

   if(process.env.UI_SHARE==='1'){
    const shape=await run("JSON.stringify([snapshot.route,snapshot.a,snapshot.b,snapshot.distanceM])");
    await run("Object.defineProperty(navigator,'clipboard',{configurable:true,value:{write:async items=>{const blob=await items[0].getType('text/plain');window.copiedShare=await blob.text()}}})");
    const copy=async()=>{
     await run("window.copiedShare=''");
     await tap('#share',mobile);
     await until("!!window.copiedShare && !byId('share').hasAttribute('aria-busy')");
     return run("window.copiedShare");
    };
    const legacy=await copy();
    assert.match(legacy,/#r=[A-Za-z0-9_-]{16}$/);
    await tap('#trip-settings',mobile);
    await tap('#trip-fuel-on',mobile);
    await tap('#trip-ok',mobile);
    const fuelOnly=await copy();
    assert.equal(fuelOnly,legacy+'&fuel=12.5');
    await tap('#trip-settings',mobile);
    await tap('#trip-time-on',mobile);
    await tap('#trip-ok',mobile);
    const base=await copy();
    assert.equal(base,legacy+'&fuel=12.5&speed=12');
    await tap('#trip-settings',mobile);
    await tap('#trip-double',mobile);
    await tap('#trip-ok',mobile);
    const shared=await copy();
    assert.equal(shared,base+'&double=1');
    sharedGets=0;routeGets=0;
    // A new navigation with no cookies and a cold JS context must load the same snapshot.
    await rpc('Network.clearBrowserCookies');
    await rpc('Page.navigate',{url:'about:blank'});
    await until("location.href==='about:blank'");
    await rpc('Page.navigate',{url:shared});
    await until('location.hash.startsWith("#r=") && typeof snapshot !== "undefined" && snapshot!==null');
    assert.equal(await run("JSON.stringify([snapshot.route,snapshot.a,snapshot.b,snapshot.distanceM])"),shape);
    assert.equal(sharedGets,1,'route loaded by its published ID');
    assert.equal(routeGets,0,'shared routes must not be recomputed');
    assert.deepEqual(await doubles(),expectedDoubles,'shared link restores ×2 and all values');
    assert.equal(await run("fuelOn.checked && timeOn.checked && fuelRate.value==='12,5' && speed.value==='12' && tripButton.dataset.active==='true'"),true);
    assert.equal(await run("byId('trip-fuel-value').textContent"),expectedFuel);
    assert.equal(await run("byId('trip-time-value').textContent"),expectedTime);
    await run("Object.defineProperty(navigator,'clipboard',{configurable:true,value:{write:()=>Promise.reject(new Error('denied'))}})");
    await tap('#share',mobile);
    await until("document.querySelector('#link-dialog').open");
    assert.equal(await run("document.querySelector('#share-link').value"),shared);
    await tap('#link-dialog button',mobile);
    await until("!document.querySelector('#link-dialog').open");
    await rpc('Page.navigate',{url:'about:blank'});
    await until("location.href==='about:blank'");
    await rpc('Page.navigate',{url:legacy});
    await until('location.hash.startsWith("#r=") && typeof snapshot !== "undefined" && snapshot!==null');
    assert.equal(await run("!fuelOn.checked && !timeOn.checked && byId('trip-summary').hidden"),true,'old links still open without settings');
    await rpc('Page.navigate',{url:'about:blank'});
    await until("location.href==='about:blank'");
    await rpc('Page.navigate',{url:legacy+'&fuel=-1&speed=12&double=1'});
    await until('location.hash.endsWith("&double=1") && typeof snapshot !== "undefined" && snapshot!==null');
    assert.equal(await run("!fuelOn.checked && timeOn.checked && byId('trip-fuel-row').hidden && !byId('trip-time-row').hidden"),true,'invalid settings are ignored independently');
    assert.deepEqual(await doubles(),[expectedDoubles[0],null,expectedDoubles[2]]);
   }
   await tap('#clear',mobile);
   assert.equal(await run("!points.a && !points.b && result.hidden && document.querySelector('#share').hidden && document.querySelector('#clear').hidden && location.hash==='' "),true);
   assert.equal(await panelWidth(),idleWidth,'panel shrinks again after Reset');
   if(!process.env.UI_URL){
    await run("point('a',{lat:0,lng:0});point('b',{lat:0,lng:1});window.nativeFetch=window.fetch;window.fetch=()=>new Promise(resolve=>window.failRoute=()=>resolve(new Response(JSON.stringify({error:'Нет водного пути'}),{status:422})));window.badRoute=route();true");
    assert.equal(await run("getComputedStyle(document.querySelector('#clear')).display"),'none','reset hidden while route is running');
    await run("window.failRoute();window.badRoute");
    assert.equal(await run("getComputedStyle(document.querySelector('#clear')).display"),'none','reset hidden after failed route');
    assert.equal(await run("document.querySelector('#status').textContent"),'Нет водного пути');
    await run("window.fetch=window.nativeFetch;clear();true");
   }
   console.log(width+'x'+height+': info, close/focus, zoom, favicon, route, trip estimates and reset OK');
  }
 }finally{sock.close()}
}finally{
 browser.kill();
 testServer.close();
 await wait(450);
 await rm(profile,{recursive:true,force:true,maxRetries:4,retryDelay:150}).catch(()=>{});
}
