declare const L: any;
type P={lat:number,lng:number};
type Result={Route:[number,number][],DistanceM:number,Locks?:string[]};
const byId=(name:string)=>document.getElementById(name)!;
const statusEl=byId('status'), notice=byId('notice'), result=byId('result');
const A=byId('pick-a'), B=byId('pick-b'), clearButton=byId('clear');
const map=L.map('map',{zoomControl:false,worldCopyJump:true,fadeAnimation:false,minZoom:2}).setView([55.81,49.02],10);
function mapButton(id:string){
 const button=byId(id);
 const control=L.control({position:'topright'});
 control.onAdd=()=>{
  const container=L.DomUtil.create('div','map-control-holder');
  container.append(button);
  button.hidden=false;
  L.DomEvent.disableClickPropagation(container);
  L.DomEvent.disableScrollPropagation(container);
  return container;
 };
 control.addTo(map);
}
const aboutDialog=byId('about-dialog') as HTMLDialogElement;
const aboutButton=byId('about');
aboutButton.onclick=()=>aboutDialog.showModal();
aboutDialog.addEventListener('close',()=>aboutButton.focus({preventScroll:true}));
mapButton('about');
mapButton('trip-settings');
L.control.zoom({position:'topright',zoomInTitle:'Приблизить',zoomOutTitle:'Отдалить'}).addTo(map);
mapButton('locate');
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,maxNativeZoom:18,keepBuffer:4,updateWhenIdle:true,updateWhenZooming:false,className:'route-basemap',attribution:'© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'}).addTo(map);
type Key='a'|'b';
let points:Record<Key,P|null>={a:null,b:null};
let pins:Partial<Record<Key,any>>={};let dragState:Partial<Record<Key,'ready'|'dry'|'checking'>>={};let active:Key='a';
let line:any;let pending:AbortController|null=null;
function pick(k:Key){active=k;A.setAttribute('aria-pressed',String(k==='a'));B.setAttribute('aria-pressed',String(k==='b'))}
function warn(s:string){notice.hidden=!s;notice.textContent=s}
function showBusy(){statusEl.textContent='Расчёт занят. Повторяю автоматически…'}
function removeLine(){if(line){map.removeLayer(line);line=null}}
function point(k:Key,p:P){
 if(pins[k])map.removeLayer(pins[k]);
 points[k]=p;delete dragState[k];
 const name=k==='a'?'А':'Б';
 pins[k]=L.marker([p.lat,p.lng],{title:'Перетащи точку '+name,alt:'Точка '+name,draggable:true,autoPan:true,icon:L.divIcon({className:'div-point',html:'<span class="map-point '+k+'">'+name+'</span>',iconSize:[32,32],iconAnchor:[16,16]})}).addTo(map)
 pins[k].on('dragstart',()=>{
  dragState[k]='checking';
  pending?.abort();pending=null;resetSnapshot();removeLine();result.hidden=true;warn('');
  statusEl.textContent='Перетащи точку '+name;
 });
 pins[k].on('dragend',(event:any)=>void finishDrag(k,event.target));
}
async function finishDrag(k:Key,marker:any){
 const p=map.wrapLatLng(marker.getLatLng());
 points[k]=p;
 pending?.abort();const current=new AbortController();pending=current;
 statusEl.textContent='Проверяю воду рядом с точкой…';
 try{
  const query=new URLSearchParams({lat:String(p.lat),lon:String(p.lng)});
  const res=await fetchWhenReady('/api/snap?'+query,current.signal,showBusy);
  const v=await res.json() as {Lat:number,Lon:number,Found:boolean,LimitM:number,error?:string};
  if(pending!==current||pins[k]!==marker)return;
  if(!res.ok)throw new Error(v.error||'Не удалось проверить ближайшую воду.');
  if(!v.Found){
   dragState[k]='dry';
   statusEl.textContent='В пределах '+v.LimitM+' м воды не найдено. Подвинь точку ближе.';
   return;
  }
  dragState[k]='ready';
  const target={lat:v.Lat,lng:v.Lon};points[k]=target;marker.setLatLng(target);
  if(points.a&&points.b){
   pending=null;
   await route(false,true);
  }else{
   statusEl.textContent='Выбери вторую точку на воде';
  }
 }catch(e){if(pending===current&&!current.signal.aborted){dragState[k]='ready';statusEl.textContent=e instanceof Error?e.message:'Не удалось проверить ближайшую воду.'}}
 finally{if(pending===current)pending=null}

}
function clear(){
 pending?.abort();pending=null;resetSnapshot();removeLine();result.hidden=true;warn('');
 for(const k of ['a','b'] as const){if(pins[k])map.removeLayer(pins[k]);points[k]=null;delete pins[k]}
 dragState={};pick('a');statusEl.textContent=''
}
async function route(fit=true,keepPins=false){
 const {a,b}=points;if(!a||!b)return;
 if(Object.values(dragState).some(v=>v!=='ready')){resetSnapshot();removeLine();result.hidden=true;warn('');statusEl.textContent='Подвинь метку ближе к воде.';return}
 pending?.abort();const current=new AbortController();pending=current;
 resetSnapshot();removeLine();result.hidden=true;warn('');statusEl.textContent='Считаю маршрут по воде…';
 const args=new URLSearchParams({alat:a.lat.toFixed(6),alon:map.wrapLatLng(a).lng.toFixed(6),blat:b.lat.toFixed(6),blon:map.wrapLatLng(b).lng.toFixed(6)});
 try{
  const res=await fetchWhenReady('/api/route?'+args,current.signal,showBusy);const v=await res.json() as Result&{error?:string};
  if(!res.ok)throw new Error(v.error||'Не удалось рассчитать маршрут.');
  if(pending!==current)return;
  const p=v.Route;
  if(!keepPins&&dragState.a!=='ready')point('a',{lat:p[0][0],lng:p[0][1]});
  if(!keepPins&&dragState.b!=='ready')point('b',{lat:p[p.length-1][0],lng:p[p.length-1][1]});
  drawSnapshot({route:p,a:[points.a!.lat,points.a!.lng],b:[points.b!.lat,points.b!.lng],distanceM:v.DistanceM,locks:v.Locks||[]});
  warn(v.Locks?.length?'Через шлюз: '+v.Locks.join(', ')+'. Доступность не проверяется.':'');
  if(fit)fitRoute();
 }catch(e){if(current.signal.aborted||pending!==current)return;statusEl.textContent=e instanceof Error?e.message:'Не удалось рассчитать маршрут.'}
 finally{if(pending===current)pending=null}
}
A.onclick=()=>{pick('a');statusEl.textContent='Укажи точку А на карте'};
B.onclick=()=>{pick('b');statusEl.textContent='Укажи точку Б на карте'};
clearButton.onclick=()=>{clear();A.focus({preventScroll:true})};
map.on('click',(e:any)=>{
 pending?.abort();pending=null;
 const p=map.wrapLatLng(e.latlng);point(active,p);
 if(!points.a){pick('a');statusEl.textContent='Выбери точку А на воде';return}
 if(!points.b){pick('b');statusEl.textContent='Выбери точку Б на воде';return}
 void route();
});
byId('locate').onclick=()=>{
 if(!navigator.geolocation){warn('Геолокация недоступна. Можно двигать карту вручную.');return}
 warn('');navigator.geolocation.getCurrentPosition(p=>{map.setView([p.coords.latitude,p.coords.longitude],10,{animate:false})},
 ()=>warn('Местоположение не определилось. Можно двигать карту вручную.'),{enableHighAccuracy:false,timeout:6500,maximumAge:120000});
};


type Snapshot={route:[number,number][],a:[number,number],b:[number,number],distanceM:number,locks:string[]};
const idPattern=/^[A-Za-z0-9_-]{16}$/;
let snapshot:Snapshot|null=null, savedLink:string|null=null, sending=false;
let toastTimer:number|undefined;

const tripButton=byId('trip-settings'), tripDialog=byId('trip-dialog') as HTMLDialogElement;
const fuelOn=byId('trip-fuel-on') as HTMLInputElement, timeOn=byId('trip-time-on') as HTMLInputElement;
const fuelRate=byId('trip-fuel-rate') as HTMLInputElement, speed=byId('trip-speed') as HTMLInputElement;
const tripDouble=byId('trip-double') as HTMLInputElement;
let appliedDouble=false;
const tripKeys=['fuel','speed'] as const;
const tripFields={fuel:{toggle:fuelOn,input:fuelRate},speed:{toggle:timeOn,input:speed}};
type TripPreferences=Record<typeof tripKeys[number],{enabled:boolean,value:string}>;
let appliedTrip:TripPreferences={fuel:{enabled:false,value:''},speed:{enabled:false,value:''}};
const tripNumber=new Intl.NumberFormat('ru',{maximumFractionDigits:2});
function positiveDecimal(raw:string){
 const value=raw.trim().replace(',','.');
 if(value.length>12||!/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(value))return null;
 const n=Number(value);
 return n>0&&Number.isFinite(n)?n:null;
}
function reviewTripDraft(submitting=false){
 let invalid:HTMLInputElement|undefined;
 for(const key of tripKeys){
  const {toggle,input}=tripFields[key];
  input.disabled=!toggle.checked;
  const bad=toggle.checked&&positiveDecimal(input.value)===null;
  if(bad&&(submitting||input.value.trim()))input.setAttribute('aria-invalid','true');
  else input.removeAttribute('aria-invalid');
  if(bad&&!invalid)invalid=input;
 }
 const hint=byId('trip-hint');
 hint.hidden=!invalid;
 hint.textContent=invalid?'Введи число больше нуля.':'';
 return invalid;
}
function resetTripDraft(){
 tripDouble.checked=appliedDouble;
 for(const key of tripKeys){
  const {toggle,input}=tripFields[key];
  toggle.checked=appliedTrip[key].enabled;
  input.value=appliedTrip[key].value;
 }
 reviewTripDraft();
}
function tripDistance(meters:number){
 return meters>=1000?tripNumber.format(meters/1000)+' км':meters+' м';
}
function tripLiters(liters:number){
 return liters>0&&liters<0.01?'< 0,01 л':tripNumber.format(liters)+' л';
}
function tripDuration(minutes:number){
 const total=Math.round(minutes), hours=Math.floor(total/60), rest=total%60;
 return minutes>0&&minutes<1?'< 1 мин':hours?tripNumber.format(hours)+' ч'+(rest?' '+rest+' мин':''):total+' мин';
}
function showTripDouble(id:string,value:string|null){
 const el=byId(id);
 el.hidden=value===null;
 el.textContent=value===null?'':'×2 = '+value;
}
function updateTrip(){
 const fuel=appliedTrip.fuel.enabled?positiveDecimal(appliedTrip.fuel.value):null;
 const velocity=appliedTrip.speed.enabled?positiveDecimal(appliedTrip.speed.value):null;
 tripButton.dataset.active=String(appliedDouble||appliedTrip.fuel.enabled||appliedTrip.speed.enabled);
 showTripDouble('distance-double',appliedDouble&&snapshot?tripDistance(snapshot.distanceM*2):null);
 const km=snapshot?snapshot.distanceM/1000:null;
 const liters=km!==null&&fuel!==null?km*fuel/100:null;
 const minutes=km!==null&&velocity!==null?km/velocity*60:null;
 const fuelRow=byId('trip-fuel-row'), timeRow=byId('trip-time-row');
 fuelRow.hidden=liters===null||!Number.isFinite(liters);
 timeRow.hidden=minutes===null||!Number.isFinite(minutes)||minutes>Number.MAX_SAFE_INTEGER;
 if(liters!==null&&!fuelRow.hidden)byId('trip-fuel-value').textContent=tripLiters(liters);
 if(minutes!==null&&!timeRow.hidden)byId('trip-time-value').textContent=tripDuration(minutes);
 showTripDouble('trip-fuel-double',appliedDouble&&liters!==null&&Number.isFinite(liters*2)?tripLiters(liters*2):null);
 showTripDouble('trip-time-double',appliedDouble&&minutes!==null&&minutes*2<=Number.MAX_SAFE_INTEGER?tripDuration(minutes*2):null);
 byId('trip-summary').hidden=fuelRow.hidden&&timeRow.hidden;
}
tripButton.onclick=()=>{resetTripDraft();tripDialog.showModal();tripButton.setAttribute('aria-expanded','true')};
tripDialog.addEventListener('close',()=>{if(tripDialog.open)return;resetTripDraft();tripButton.setAttribute('aria-expanded','false');tripButton.focus({preventScroll:true})});
for(const {toggle,input} of Object.values(tripFields)){
 toggle.addEventListener('change',()=>reviewTripDraft());
 input.addEventListener('input',()=>reviewTripDraft());
 input.closest('label')!.addEventListener('click',event=>{
  if(toggle.checked)return;
  // While disabled, the input passes taps through to its label.
  event.preventDefault();
  toggle.checked=true;
  reviewTripDraft();
  input.focus();
 });
}
byId('trip-apply').addEventListener('submit',event=>{
 const invalid=reviewTripDraft(true);
 if(invalid){event.preventDefault();invalid.focus();return}
 for(const key of tripKeys){
  const {toggle,input}=tripFields[key];
  appliedTrip[key]={enabled:toggle.checked,value:input.value.trim()};
 }
 appliedDouble=tripDouble.checked;
 updateTrip();
});
byId('trip-reset').onclick=()=>{
 appliedDouble=false;
 for(const key of tripKeys)appliedTrip[key].enabled=false;
 resetTripDraft();updateTrip();tripButton.focus({preventScroll:true});
};
updateTrip();

function shareToast(message=''){
 window.clearTimeout(toastTimer);
 const el=byId('share-toast');
 el.textContent=message;
 if(message)toastTimer=window.setTimeout(()=>{el.textContent=''},4500);
}
function resetSnapshot(){
 snapshot=null;savedLink=null;byId('share').hidden=true;clearButton.hidden=true;shareToast();updateTrip();
 if(location.hash.startsWith('#r='))history.replaceState(null,'',location.pathname+location.search);
}
function drawSnapshot(s:Snapshot){
 const outline=L.polyline(s.route,{color:'#fff',opacity:.93,weight:9,interactive:false,smoothFactor:0,lineJoin:'round',lineCap:'round'});
 const stroke=L.polyline(s.route,{color:'#007d88',opacity:1,weight:5,interactive:false,smoothFactor:0,lineJoin:'round',lineCap:'round'});
 line=L.featureGroup([outline,stroke]).addTo(map);
 byId('distance').textContent=tripDistance(s.distanceM);
 snapshot=s;updateTrip();
 byId('share').hidden=false;clearButton.hidden=false;
 statusEl.textContent='';result.hidden=false;
}
function fitRoute(){
 map.fitBounds(line.getBounds(),{paddingTopLeft:[24,35],paddingBottomRight:[62,document.querySelector('.panel')!.clientHeight+60],maxZoom:16,animate:false});
}
async function saveLink(s:Snapshot){
 if(savedLink&&snapshot===s)return savedLink;
 const res=await fetch('/api/shared',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(s)});
 const payload=await res.json() as {id?:string,code?:string};
 if(!res.ok||!payload.id||!idPattern.test(payload.id)){
  const messages:Record<string,string>={too_large:'Этот маршрут слишком длинный для ссылки.',store_full:'Хранилище ссылок заполнено.',save_busy:'Слишком много сохранений. Попробуй чуть позже.'};
  throw new Error(messages[payload.code||'']||'Не удалось сохранить ссылку. Попробуй ещё раз.');
 }
 const url=new URL('/',location.origin);url.hash='r='+payload.id;
 if(snapshot===s)savedLink=url.href;
 return url.href;
}
const linkDialog=byId('link-dialog') as HTMLDialogElement;
const linkField=byId('share-link') as HTMLInputElement;
linkField.onclick=()=>linkField.select();
linkDialog.addEventListener('close',()=>byId('share').focus({preventScroll:true}));
function tripLinkParams(){
 const params=new URLSearchParams();
 for(const key of tripKeys){
  const {enabled,value}=appliedTrip[key];
  if(enabled&&positiveDecimal(value)!==null)params.set(key,value.replace(',','.'));
 }
 if(appliedDouble)params.set('double','1');
 return params;
}
function restoreTripParams(params:URLSearchParams){
 appliedDouble=params.get('double')==='1';
 for(const key of tripKeys){
  const value=params.get(key)??'';
  const enabled=positiveDecimal(value)!==null;
  appliedTrip[key]={enabled,value:enabled?value.trim().replace('.',','):''};
 }
 if(!tripDialog.open)resetTripDraft();
}
async function copyShare(){
 const s=snapshot;if(!s||sending)return;
 sending=true;byId('share').setAttribute('aria-busy','true');
 // Capture these settings at the click; the server only stores the route.
 const trip=tripLinkParams();
 const link=saveLink(s).then(base=>{
  const url=new URL(base);
  const params=new URLSearchParams(url.hash.slice(1));
  trip.forEach((value,key)=>params.set(key,value));
  url.hash=params.toString();
  return url.href;
 });
 // Start the clipboard operation in the click handler for browsers that
 // require user activation even while the network response is pending.
 let copied:Promise<boolean>;
 if(navigator.clipboard?.write&&typeof ClipboardItem!=='undefined'){
  try{
   const data=link.then(url=>{
    if(snapshot!==s)throw new Error('Route changed');
    return new Blob([url],{type:'text/plain'});
   });
   data.catch(()=>{}); // A permission denial can occur before data is consumed.
   copied=navigator.clipboard.write([new ClipboardItem({'text/plain':data})]).then(()=>true,()=>false);
  }catch{copied=Promise.resolve(false)}
 }else{
  copied=link.then(async url=>{
   if(snapshot!==s||!navigator.clipboard?.writeText)return false;
   await navigator.clipboard.writeText(url);return true;
  }).catch(()=>false);
 }
 try{
  const url=await link;
  const didCopy=await copied;
  if(snapshot!==s)return;
  if(didCopy){shareToast('Ссылка скопирована');return}
  linkField.value=url;
  linkDialog.showModal();linkField.focus();linkField.select();
 }catch(e){if(snapshot===s)shareToast(e instanceof Error?e.message:'Не удалось сохранить ссылку.')}
 finally{sending=false;byId('share').removeAttribute('aria-busy')}
}
byId('share').onclick=()=>void copyShare();

async function openShared(){
 if(!location.hash.startsWith('#r='))return;
 const params=new URLSearchParams(location.hash.slice(1));
 const id=params.get('r');
 if(!id||!idPattern.test(id)){statusEl.textContent='Некорректная ссылка на маршрут.';return}
 const current=new AbortController();pending=current;statusEl.textContent='Открываю сохранённый маршрут…';
 try{
  const res=await fetch('/api/shared/'+id,{signal:current.signal});
  if(!res.ok)throw new Error(res.status===404?'Сохранённый маршрут не найден.':'Не удалось открыть маршрут. Попробуй ещё раз.');
  const s=await res.json() as Snapshot;
  if(pending!==current)return;
  point('a',{lat:s.a[0],lng:s.a[1]});point('b',{lat:s.b[0],lng:s.b[1]});pick('b');
  restoreTripParams(params);
  drawSnapshot(s);savedLink=new URL('/#r='+id,location.origin).href;
  if(s.locks.length)warn('Через шлюз: '+s.locks.join(', ')+'. Доступность не проверяется.');
  fitRoute();
 }catch(e){if(pending===current&&!current.signal.aborted)statusEl.textContent=e instanceof Error?e.message:'Не удалось открыть маршрут.'}
 finally{if(pending===current)pending=null}
}
void openShared();
