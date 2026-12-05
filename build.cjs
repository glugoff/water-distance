const fs=require('node:fs');
const cp=require('node:child_process');
fs.mkdirSync('web/dist/leaflet',{recursive:true});
for(const x of ['index.html','style.css']) fs.copyFileSync('web/'+x,'web/dist/'+x);
for(const x of ['leaflet.css','leaflet.js','leaflet.js.map','images']) fs.cpSync('node_modules/leaflet/dist/'+x,'web/dist/leaflet/'+x,{recursive:true});
fs.copyFileSync('node_modules/leaflet/LICENSE','web/dist/leaflet/LICENSE');
cp.execFileSync(process.execPath,['node_modules/typescript/bin/tsc','--strict','--target','ES2020','--outFile','web/dist/app.js','web/retry.ts','web/app.ts'],{stdio:'inherit'});
