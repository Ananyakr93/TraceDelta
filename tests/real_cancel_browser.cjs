// Native Chromium UI acceptance; real test servers, real HTTP, no mocked endpoints.
const {spawn}=require('node:child_process'),fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const root=path.resolve(__dirname,'..'), py=process.env.TD_PYTHON|| (fs.existsSync(path.join(root,'portable','python313','python.exe'))?path.join(root,'portable','python313','python.exe'):path.join(root,'.venv','Scripts','python.exe'));
const chrome=process.env.TD_CHROME||'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'td-real-cancel-'));
const children=[]; let ws;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function start(exe,args){let p=spawn(exe,args,{cwd:root,windowsHide:true,stdio:['ignore','pipe','pipe']});children.push(p);p.stderr.on('data',d=>{if(/ERROR|Traceback|Error|Permission/.test(d.toString()))console.error(d.toString())});p.on('exit',c=>{if(c && c!==null)console.log('Child exited',exe,c)});return p}
async function retry(fn,timeout=20000){let end=Date.now()+timeout,error;while(Date.now()<end){try{let v=await fn();if(v)return v}catch(e){error=e}await sleep(300)}throw Error('Timed out: '+(error||fn.toString().slice(0,200)))}
const http=require('node:http');
async function localGet(port,p){return await new Promise((resolve,reject)=>{const req=http.get({host:'127.0.0.1',port,path:p,localAddress:'127.0.0.1',localPort:33000+Math.floor(Math.random()*15000),agent:false,timeout:4000},res=>{let data='';res.setEncoding('utf8');res.on('data',x=>data+=x);res.on('end',()=>resolve({ok:res.statusCode===200,data}))});req.on('error',reject);req.on('timeout',()=>req.destroy(Error('timeout')))})}

const port=19149,dp=19150;
(async()=>{
 const prior='aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';const dest=path.join(tmp,'workspace',prior);fs.mkdirSync(dest,{recursive:true});fs.copyFileSync(path.join(root,'evidence','stockroom-real-report.json'),path.join(dest,'report.json'));
 const code="import sys;sys.path[:0]=['portable/vendor-windows-x64','engine'];import uvicorn;from tracedelta.api import make_app;uvicorn.run(make_app('bin/fixture.exe',sys.argv[1]),host='127.0.0.1',port=19149,log_level='warning',timeout_keep_alive=120)";
 start(py,['-B','-c',code,tmp]);
 const appRun=path.join(tmp,'stockroom');const target=start(py,['-B','examples/stockroom_api/run_stockroom.py','--run',appRun,'--base-port','19131']);
 await retry(async()=>{const r=await localGet(port,'/');return r.ok});
 await retry(()=>fs.existsSync(path.join(appRun,'connection.json')));const setup=JSON.parse(fs.readFileSync(path.join(appRun,'connection.json')));await retry(async()=>{return (await localGet(19131,'/api/health')).ok&&(await localGet(19136,'/api/health')).ok});
 for(let i=0;i<6;i++){const t=Date.now();let r=await retry(async()=>{const a=await localGet(19131+i,'/api/inventory');return a.ok&&a});console.log('External API',setup.versions[i].name,Date.now()-t+'ms',r.data.length+' bytes');}

 start(chrome,['--headless=new','--disable-gpu','--window-size=1280,900','--no-first-run','--no-default-browser-check','--remote-debugging-port='+dp,'--user-data-dir='+path.join(tmp,'chrome'),'http://127.0.0.1:'+port+'/']);
 const tab=await retry(async()=>{const l=await JSON.parse((await localGet(dp,'/json/list')).data);return l.find(x=>x.type==='page'&&x.url.includes(String(port)))});
 ws=new WebSocket(tab.webSocketDebuggerUrl);await retry(()=>ws.readyState===1);
 let seq=0,waiting=new Map(),errors=[];
 ws.addEventListener('message',ev=>{const m=JSON.parse(ev.data);if(m.id&&waiting.has(m.id)){const [res,rej]=waiting.get(m.id);waiting.delete(m.id);m.error?rej(Error(JSON.stringify(m.error))):res(m.result)}if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails.text);if(m.method==='Network.loadingFailed')console.log('Browser network failure:',m.params.errorText)});
 function cdp(method,params={}){return new Promise((res,rej)=>{let id=++seq;waiting.set(id,[res,rej]);ws.send(JSON.stringify({id,method,params}));setTimeout(()=>{if(waiting.has(id)){waiting.delete(id);rej(Error('CDP timeout '+method))}},15000)})}
 async function js(expression){const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value}
 await cdp('Runtime.enable');await cdp('Network.enable');await cdp('Page.enable');await cdp('DOM.enable');
 await retry(()=>js("document.readyState==='complete' && document.querySelector('#realMode')?.classList.contains('selected')"));
 await js("document.querySelector('button.nav[data-page=history]').click()");await retry(()=>js("document.querySelector('#historyRows').textContent.includes('Stockroom inventory release')"));await js("document.querySelector('.historyrow').click()");await retry(()=>js("reportId===\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\""));
 const cfg={name:'Cancellation test',baseline:setup.versions[0].url,candidate:setup.versions[1].url,routes:[{path:'/api/inventory',expected:200,exact:true}],pairs:12,requests:12,warmup:1,min_ms:45,min_percent:10,timeout:3,seconds:180};
 await js("document.querySelector('button.nav[data-page=connect]').click();fill("+JSON.stringify(cfg)+");document.querySelector('#authorize').checked=true;document.querySelector('#config').requestSubmit()");
 await retry(()=>js("!document.querySelector('#progress').hidden && job!==null"),20000);await js("document.querySelector('#cancel').click()");await retry(()=>js("document.querySelector('#progress').hidden && /cancel/i.test(document.querySelector('#notice').textContent)"),30000);
 if(await js('reportId')!==prior)throw Error('Cancelled comparison replaced previous report identity');
 await js("document.querySelector('button.nav[data-page=compare]').click()");if(!await js("document.querySelector('#headline').textContent.includes('Stockroom inventory release')"))throw Error('Prior comparison contents lost');
 console.log('PASS: real Chrome cancellation preserves the previous completed investigation and its report ID. JS exceptions:',errors.length);if(errors.length)throw Error(errors.join(', '));
 await cdp('Browser.close').catch(()=>{});console.log('PASS: cancellation regression test.');
})().catch(e=>{console.error(e);process.exitCode=1}).finally(async()=>{if(ws)ws.close();try{fs.writeFileSync(path.join(tmp,'stockroom','STOP'),'stop');await sleep(1500)}catch{}for(const p of children.reverse())if(!p.killed)p.kill();await sleep(500);process.exit(process.exitCode||0)});
