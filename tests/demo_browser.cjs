// Native Chromium UI acceptance; real test servers, real HTTP, no mocked endpoints.
const {spawn}=require('node:child_process'),fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const root=path.resolve(__dirname,'..'), py=process.env.TD_PYTHON|| (fs.existsSync(path.join(root,'portable','python313','python.exe'))?path.join(root,'portable','python313','python.exe'):path.join(root,'.venv','Scripts','python.exe'));
const chrome=process.env.TD_CHROME||'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'td-demo-browser-'));
const children=[]; let ws;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function start(exe,args){let p=spawn(exe,args,{cwd:root,windowsHide:true,stdio:['ignore','pipe','pipe']});children.push(p);p.stderr.on('data',d=>{if(/ERROR|Traceback|Error|Permission/.test(d.toString()))console.error(d.toString())});p.on('exit',c=>{if(c && c!==null)console.log('Child exited',exe,c)});return p}
async function retry(fn,timeout=20000){let end=Date.now()+timeout,error;while(Date.now()<end){try{let v=await fn();if(v)return v}catch(e){error=e}await sleep(300)}throw Error('Timed out: '+(error||fn.toString().slice(0,200)))}
const http=require('node:http');
async function localGet(port,p){return await new Promise((resolve,reject)=>{const req=http.get({host:'127.0.0.1',port,path:p,localAddress:'127.0.0.1',localPort:33000+Math.floor(Math.random()*15000),agent:false,timeout:4000},res=>{let data='';res.setEncoding('utf8');res.on('data',x=>data+=x);res.on('end',()=>resolve({ok:res.statusCode===200,data}))});req.on('error',reject);req.on('timeout',()=>req.destroy(Error('timeout')))})}

const port=18969,dp=18970;
(async()=>{
 const code="import sys;sys.path[:0]=['portable/vendor-windows-x64','engine'];import uvicorn;from tracedelta.api import make_app;uvicorn.run(make_app('bin/fixture.exe',sys.argv[1]),host='127.0.0.1',port=18969,log_level='warning',timeout_keep_alive=120)";
 start(py,['-B','-c',code,tmp]);
 await retry(async()=>{const r=await localGet(port,'/');return r.ok});

 start(chrome,['--headless=new','--disable-gpu','--window-size=1280,900','--no-first-run','--no-default-browser-check','--remote-debugging-port='+dp,'--user-data-dir='+path.join(tmp,'chrome'),'http://127.0.0.1:'+port+'/demo']);
 const tab=await retry(async()=>{const l=await JSON.parse((await localGet(dp,'/json/list')).data);return l.find(x=>x.type==='page'&&x.url.includes(String(port)))});
 ws=new WebSocket(tab.webSocketDebuggerUrl);await retry(()=>ws.readyState===1);
 let seq=0,waiting=new Map(),errors=[];
 ws.addEventListener('message',ev=>{const m=JSON.parse(ev.data);if(m.id&&waiting.has(m.id)){const [res,rej]=waiting.get(m.id);waiting.delete(m.id);m.error?rej(Error(JSON.stringify(m.error))):res(m.result)}if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails.text);if(m.method==='Network.loadingFailed')console.log('Browser network failure:',m.params.errorText)});
 function cdp(method,params={}){return new Promise((res,rej)=>{let id=++seq;waiting.set(id,[res,rej]);ws.send(JSON.stringify({id,method,params}));setTimeout(()=>{if(waiting.has(id)){waiting.delete(id);rej(Error('CDP timeout '+method))}},15000)})}
 async function js(expression){const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value}
 await cdp('Runtime.enable');await cdp('Network.enable');await cdp('Page.enable');await cdp('DOM.enable');
 await retry(()=>js("document.readyState==='complete' && document.querySelector('#demoStatus')?.textContent==='Ready to measure'"));
 await js("document.querySelector('#requests').value='4';document.querySelector('#warmup').value='1';document.querySelector('#authorize').checked=true;document.querySelector('#config').requestSubmit()");
 await retry(async()=>await js("document.querySelector('#compare').hidden===false && document.querySelector('#compareResult').hidden===false"),120000);
 let summary=await js("document.querySelector('#headline').innerText");console.log('Browser comparison:',summary.replace(/\n/g,' | '));if(!summary.includes('1 of 2 endpoints regressed'))throw Error('Unexpected comparison '+summary);
 const capture=await cdp('Page.captureScreenshot',{format:'png'});fs.writeFileSync(path.join(root,'evidence','demo-lab-browser.png'),Buffer.from(capture.data,'base64'));
 await js("document.querySelector('button.nav[data-page=diagnose]').click()");
 await retry(()=>js("document.querySelector('#traceResult').textContent.includes('matching traces')"),15000);
 let trace=await js("document.querySelector('#traceResult').innerText");console.log('Measured trace match:',trace.split('\n')[0]);if(trace.startsWith('0 matching'))throw Error('No correlated spans');
 await js("document.querySelector('#diagAuth').checked=true;document.querySelector('#diagform').requestSubmit()");
 await retry(()=>js("document.querySelector('#trialResult').textContent.includes('Shared-block 2×2 interaction test')"),120000);
 console.log('Factorial evidence:',await js("document.querySelector('#trialResult').innerText.split('Shared-block')[1].slice(0,300)"));
 let cap=await cdp('Page.captureScreenshot',{format:'png'});fs.writeFileSync(path.join(root,'evidence','demo-lab-diagnosis.png'),Buffer.from(cap.data,'base64'));
 await js("document.querySelector('button.nav[data-page=verify]').click();document.querySelector('#fixAuth').checked=true;document.querySelector('#fixform').requestSubmit()");
 await retry(()=>js("document.querySelector('#fixResult').textContent.includes('Fix verification results')"),120000);
 const fix=await js("document.querySelector('#fixResult').innerText");console.log('Fix:',fix.slice(0,650).replace(/\n/g,' | '));if(!fix.includes('restored within tolerance'))throw Error('Fix not verified: '+fix);
 await js("document.querySelector('button.nav[data-page=history]').click()");await retry(()=>js("document.querySelector('#historyRows').textContent.includes('Demo: Query + cache interaction')"));await js("document.querySelector('.historyrow').click()");await retry(()=>js("!document.querySelector('#compare').hidden"));
 await cdp('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await js("document.querySelector('button.nav[data-page=connect]').click()");if(!await js("document.documentElement.scrollWidth<=innerWidth"))throw Error('Mobile overflow');
 await cdp('Page.navigate',{url:'http://127.0.0.1:'+port+'/'});await retry(()=>js("document.querySelector('#realMode')?.classList.contains('selected')"));await js("document.querySelector('button.nav[data-page=history]').click()");await retry(()=>js("document.querySelector('#historyRows').textContent.includes('No real-app investigations yet.')"));
 console.log('History isolation, mobile 390px, browser JS errors:',errors.length);if(errors.length)throw Error(errors.join(', '));
 await cdp('Browser.close').catch(()=>{});console.log('PASS: desktop UI, actual API regression, automatic span correlation, factorial, fix, history, mobile.');
})().catch(e=>{console.error(e);process.exitCode=1}).finally(async()=>{if(ws)ws.close();for(const p of children.reverse())if(!p.killed)p.kill();await sleep(500);process.exit(process.exitCode||0)});
