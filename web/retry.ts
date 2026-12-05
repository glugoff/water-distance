// Only retry the gateway's explicit busy response; real route errors are final.
async function fetchWhenReady(url:string, signal:AbortSignal, onWait:()=>void):Promise<Response>{
 const maxRetries=3;
 for(let attempt=0;;attempt++){
  signal.throwIfAborted();
  const response=await fetch(url,{signal});
  const header=response.headers.get('Retry-After');
  if(response.status!==503||header===null||!/^\d+$/.test(header)||attempt===maxRetries)return response;
  const retrySeconds=Number(header);
  if(!Number.isSafeInteger(retrySeconds)||retrySeconds>2)return response;
  const info=await response.clone().json().catch(()=>null);
  if(info?.code!=='busy')return response;
  signal.throwIfAborted();
  await response.body?.cancel().catch(()=>{});
  signal.throwIfAborted();
  onWait();
  await new Promise<void>((resolve,reject)=>{
   const onAbort=()=>{clearTimeout(timer);reject(signal.reason)};
   const timer=setTimeout(()=>{
    signal.removeEventListener('abort',onAbort);resolve();
   },Math.max(1000,retrySeconds*1000)+Math.floor(Math.random()*250));
   signal.addEventListener('abort',onAbort,{once:true});
   if(signal.aborted){signal.removeEventListener('abort',onAbort);onAbort()}
  });
 }
}
