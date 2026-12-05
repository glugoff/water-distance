declare const L: any;
type P={lat:number,lng:number};
type Result={Route:[number,number][],DistanceM:number,GridM:number,SnappedA:number,SnappedB:number,Source?:string,Locks?:string[]};
const byId=(name:string)=>document.getElementById(name)!;
const statusEl=byId('status'), notice=byId('notice'), result=byId('result');
const A=byId('pick-a'), B=byId('pick-b');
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
  pending?.abort();pending=null;removeLine();result.hidden=true;warn('');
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
  const v=await res.json() as {Lat:number,Lon:number,DistanceM:number,Found:boolean,LimitM:number,error?:string};
  if(pending!==current||pins[k]!==marker)return;
  if(!res.ok)throw new Error(v.error||'Не удалось проверить ближайшую воду.');
  if(!v.Found){
   dragState[k]='dry';
   statusEl.textContent='В пределах '+v.LimitM+' м воды не найдено. Подвинь точку ближе.';
   return;
  }
  dragState[k]='ready';
  const target={lat:v.Lat,lng:v.Lon};points[k]=target;marker.setLatLng(target);
  const note=v.DistanceM>=1?'Точка перемещена к воде на '+Math.round(v.DistanceM)+' м.':'';
  if(points.a&&points.b){
   pending=null;
   await route(false,true,note);
  }else{
   statusEl.textContent='Выбери вторую точку на воде';warn(note);
  }
 }catch(e){if(pending===current&&!current.signal.aborted){dragState[k]='ready';statusEl.textContent=e instanceof Error?e.message:'Не удалось проверить ближайшую воду.'}}
 finally{if(pending===current)pending=null}

}
function clear(){
 pending?.abort();pending=null;removeLine();result.hidden=true;warn('');
 for(const k of ['a','b'] as const){if(pins[k])map.removeLayer(pins[k]);points[k]=null;delete pins[k]}
 dragState={};pick('a');statusEl.textContent=''
}
async function route(fit=true,keepPins=false,snapNote=''){
 const {a,b}=points;if(!a||!b)return;
 if(Object.values(dragState).some(v=>v!=='ready')){removeLine();result.hidden=true;statusEl.textContent='Подвинь метку ближе к воде.';return}
 pending?.abort();const current=new AbortController();pending=current;
 removeLine();result.hidden=true;warn('');statusEl.textContent='Считаю маршрут по воде…';
 const args=new URLSearchParams({alat:a.lat.toFixed(6),alon:map.wrapLatLng(a).lng.toFixed(6),blat:b.lat.toFixed(6),blon:map.wrapLatLng(b).lng.toFixed(6)});
 try{
  const res=await fetchWhenReady('/api/route?'+args,current.signal,showBusy);const v=await res.json() as Result&{error?:string};
  if(!res.ok)throw new Error(v.error||'Не удалось рассчитать маршрут.');
  if(pending!==current)return;
  const p=v.Route;
  if(!keepPins&&dragState.a!=='ready')point('a',{lat:p[0][0],lng:p[0][1]});
  if(!keepPins&&dragState.b!=='ready')point('b',{lat:p[p.length-1][0],lng:p[p.length-1][1]});
  const outline=L.polyline(p,{color:'#fff',opacity:.93,weight:9,interactive:false,smoothFactor:0,lineJoin:'round',lineCap:'round'});
  const stroke=L.polyline(p,{color:'#007d88',opacity:1,weight:5,interactive:false,smoothFactor:0,lineJoin:'round',lineCap:'round'});
  line=L.featureGroup([outline,stroke]).addTo(map);
  byId('distance').textContent=v.DistanceM>=1000?new Intl.NumberFormat('ru',{maximumFractionDigits:2}).format(v.DistanceM/1000)+' км':v.DistanceM+' м';
  statusEl.textContent='';result.hidden=false;
  const moved:string[]=[];if(v.SnappedA>Math.max(12,v.GridM))moved.push('А: '+v.SnappedA+' м');if(v.SnappedB>Math.max(12,v.GridM))moved.push('Б: '+v.SnappedB+' м');const notes:string[]=[];if(snapNote)notes.push(snapNote);if(!keepPins&&moved.length)notes.push('Привязка к ближайшей воде: '+moved.join(', ')+'.');if(v.Locks?.length)notes.push('Через шлюз: '+v.Locks.join(', ')+'. Доступность не проверяется.');warn(notes.join(' '));
  if(fit) map.fitBounds(line.getBounds(),{paddingTopLeft:[24,35],paddingBottomRight:[62,document.querySelector('.panel')!.clientHeight+60],maxZoom:16,animate:false});
 }catch(e){if(current.signal.aborted||pending!==current)return;statusEl.textContent=e instanceof Error?e.message:'Не удалось рассчитать маршрут.'}
 finally{if(pending===current)pending=null}
}
A.onclick=()=>{pick('a');statusEl.textContent='Укажи точку А на карте'};
B.onclick=()=>{pick('b');statusEl.textContent='Укажи точку Б на карте'};
byId('clear').onclick=clear;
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
