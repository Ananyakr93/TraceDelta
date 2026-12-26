// Native Chromium UI acceptance; real test servers, real HTTP, no mocked endpoints.
const {spawn}=require('node:child_process'),fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const root=path.resolve(__dirname,'..'), py=process.env.TD_PYTHON|| (fs.existsSync(path.join(root,'portable','python313','python.exe'))?path.join(root,'portable','python313','python.exe'):path.join(root,'.venv','Scripts','python.exe'));
const chrome=process.env.TD_CHROME||'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'td-real-stockroom-'));
const children=[]; let ws;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function start(exe,args){let p=spawn(exe,args,{cwd:root,windowsHide:true,stdio:['ignore','pipe','pipe']});children.push(p);p.stderr.on('data',d=>{if(/ERROR|Traceback|Error|Permission/.test(d.toString()))console.error(d.toString())});p.on('exit',c=>{if(c && c!==null)console.log('Child exited',exe,c)});return p}
async function retry(fn,timeout=20000){let end=Date.now()+timeout,error;while(Date.now()<end){try{let v=await fn();if(v)return v}catch(e){error=e}await sleep(300)}throw Error('Timed out: '+(error||fn.toString().slice(0,200)))}
const http=require('node:http');
async function localGet(port,p){return await new Promise((resolve,reject)=>{const req=http.get({host:'127.0.0.1',port,path:p,localAddress:'127.0.0.1',localPort:33000+Math.floor(Math.random()*15000),agent:false,timeout:4000},res=>{let data='';res.setEncoding('utf8');res.on('data',x=>data+=x);res.on('end',()=>resolve({ok:res.statusCode===200,data}))});req.on('error',reject);req.on('timeout',()=>req.destroy(Error('timeout')))})}

const port=19139,dp=19140;
(async()=>{
 const code="import sys;sys.path[:0]=['portable/vendor-windows-x64','engine'];import uvicorn;from tracedelta.api import make_app;uvicorn.run(make_app('bin/fixture.exe',sys.argv[1]),host='127.0.0.1',port=19139,log_level='warning',timeout_keep_alive=120)";
 start(py,['-B','-c',code,tmp]);
 const appRun=path.join(tmp,'stockroom');const target=start(py,['-B','examples/stockroom_api/run_stockroom.py','--run',appRun,'--base-port','19121']);
 await retry(async()=>{const r=await localGet(port,'/');return r.ok});
 await retry(()=>fs.existsSync(path.join(appRun,'connection.json')));const setup=JSON.parse(fs.readFileSync(path.join(appRun,'connection.json')));await retry(async()=>{return (await localGet(19121,'/api/health')).ok&&(await localGet(19126,'/api/health')).ok});
 for(let i=0;i<6;i++){const t=Date.now();let r=await retry(async()=>{const a=await localGet(19121+i,'/api/inventory');return a.ok&&a});console.log('External API',setup.versions[i].name,Date.now()-t+'ms',r.data.length+' bytes');}

 start(chrome,['--headless=new','--disable-gpu','--window-size=1280,900','--no-first-run','--no-default-browser-check','--remote-debugging-port='+dp,'--user-data-dir='+path.join(tmp,'chrome'),'http://127.0.0.1:'+port+'/']);
 const tab=await retry(async()=>{const l=await JSON.parse((await localGet(dp,'/json/list')).data);return l.find(x=>x.type==='page'&&x.url.includes(String(port)))});
 ws=new WebSocket(tab.webSocketDebuggerUrl);await retry(()=>ws.readyState===1);
 let seq=0,waiting=new Map(),errors=[];
 ws.addEventListener('message',ev=>{const m=JSON.parse(ev.data);if(m.id&&waiting.has(m.id)){const [res,rej]=waiting.get(m.id);waiting.delete(m.id);m.error?rej(Error(JSON.stringify(m.error))):res(m.result)}if(m.method==='Runtime.exceptionThrown')errors.push(m.params.exceptionDetails.text);if(m.method==='Network.loadingFailed')console.log('Browser network failure:',m.params.errorText)});
 function cdp(method,params={}){return new Promise((res,rej)=>{let id=++seq;waiting.set(id,[res,rej]);ws.send(JSON.stringify({id,method,params}));setTimeout(()=>{if(waiting.has(id)){waiting.delete(id);rej(Error('CDP timeout '+method))}},15000)})}
 async function js(expression){const r=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value}
 await cdp('Runtime.enable');await cdp('Network.enable');await cdp('Page.enable');await cdp('DOM.enable');
 await retry(()=>js("document.readyState==='complete' && document.querySelector('#realMode')?.classList.contains('selected')"));
 const dl=path.join(tmp,'downloads');fs.mkdirSync(dl);await cdp('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:dl,eventsEnabled:true});
 const cfg={name:setup.name,baseline:setup.versions[0].url,candidate:setup.versions[1].url,routes:[{path:'/api/inventory',exact:true,expected:200},{path:'/api/health',exact:true,expected:200}],pairs:6,requests:4,warmup:1,min_ms:45,min_percent:10,timeout:3,seconds:180};
 await js("fill("+JSON.stringify(cfg)+");document.querySelector('#saveConfig').click();document.querySelector('#projectName').value='changed';document.querySelector('#loadConfig').click()");
 if(!await js("document.querySelector('#projectName').value==="+JSON.stringify(setup.name)+"&&!document.querySelector('#authorize').checked"))throw Error('Save / load authorization reset failed');
 await js("document.querySelector('#addRoute').click();document.querySelector('#routes .row:last-child .remove').click();document.querySelector('#authorize').checked=true;document.querySelector('#config').requestSubmit()");
 await retry(()=>js("!document.querySelector('#compare').hidden && !document.querySelector('#compareResult').hidden"),120000);
 const summary=await js("document.querySelector('#headline').innerText");console.log('Real API comparison:',summary.replace(/\n/g,' | '));if(!summary.includes('1 of 2 endpoints regressed'))throw Error('Unexpected comparison '+summary);
 const screenshot=await cdp('Page.captureScreenshot',{format:'png'});fs.writeFileSync(path.join(root,'evidence','stockroom-real-compare.png'),Buffer.from(screenshot.data,'base64'));
 await js("document.querySelector('#repro').click()");const replay=path.join(dl,'tracedelta-reproduction.json');await retry(()=>fs.existsSync(replay));
 const reproducer=JSON.parse(fs.readFileSync(replay));if(reproducer.routes.length!==1||reproducer.routes[0].path!='/api/inventory'||reproducer.authorized!==false)throw Error('Reproduction export mismatch');
 await js("document.querySelector('button.nav[data-page=connect]').click()");
 let doc=await cdp('DOM.getDocument');let inp=await cdp('DOM.querySelector',{nodeId:doc.root.nodeId,selector:'#config input[type=file]'});
 await cdp('DOM.setFileInputFiles',{nodeId:inp.nodeId,files:[replay]});
 await retry(()=>js("document.querySelector('#routes').children.length===1 && !document.querySelector('#authorize').checked"));
 console.log('PASS configuration save/load, endpoint add/remove, reproduction export/import, authorization reset');
 await js("document.querySelector('button.nav[data-page=diagnose]').click();document.querySelector('#gitFolder').value="+JSON.stringify(setup.repo)+";document.querySelector('#gitBase').value='baseline';document.querySelector('#gitCand').value='candidate';document.querySelector('#gitform').requestSubmit()");
 await retry(()=>js("document.querySelector('#gitResult').textContent.includes('query.py') && document.querySelector('#gitResult').textContent.includes('service.py')"));
 console.log('Git diff:',await js("document.querySelector('#gitResult').innerText"));
 await sleep(1000);doc=await cdp('DOM.getDocument');inp=await cdp('DOM.querySelector',{nodeId:doc.root.nodeId,selector:'#traceFile'});
 await cdp('DOM.setFileInputFiles',{nodeId:inp.nodeId,files:[setup.trace_file]});await js("document.querySelector('#traceImport').click()");
 await retry(()=>js("document.querySelector('#traceResult').textContent.includes('matching traces')"),30000);
 const trace=await js("document.querySelector('#traceResult').innerText");console.log('External trace match:',trace.slice(0,650));if(trace.startsWith('0 matching'))throw Error('No matched trace IDs');
 const variants=[{label:'Restore indexed lookup',url:setup.versions[2].url,restores:['query.py'],cost:1},{label:'Restore batching',url:setup.versions[3].url,restores:['service.py'],cost:1},{label:'Restore both',url:setup.versions[4].url,restores:['query.py','service.py'],cost:1}];
 await js("document.querySelector('#variants').replaceChildren();variantCount=0;"+variants.map(v=>'vrow('+JSON.stringify(v)+');').join('')+"document.querySelector('#budget').value='3';document.querySelector('#diagAuth').checked=true;document.querySelector('#diagform').requestSubmit()");
 await retry(()=>js("document.querySelector('#trialResult').textContent.includes('Shared-block 2')"),180000);
 console.log('Factorial:',await js("document.querySelector('#trialResult').innerText.split('Shared-block')[1].slice(0,300)"));
 const cap=await cdp('Page.captureScreenshot',{format:'png'});fs.writeFileSync(path.join(root,'evidence','stockroom-real-diagnose.png'),Buffer.from(cap.data,'base64'));
 await js("document.querySelector('button.nav[data-page=verify]').click();document.querySelector('#fixUrl').value="+JSON.stringify(setup.versions[5].url)+";document.querySelector('#fixAuth').checked=true;document.querySelector('#fixform').requestSubmit()");
 await retry(()=>js("document.querySelector('#fixResult').textContent.includes('Fix verification results')"),180000);
 const fix=await js("document.querySelector('#fixResult').innerText");console.log('Fix:',fix.slice(0,800).replace(/\n/g,' | '));if(!fix.includes('restored within tolerance'))throw Error('Fix not verified: '+fix);
 const cap2=await cdp('Page.captureScreenshot',{format:'png'});fs.writeFileSync(path.join(root,'evidence','stockroom-real-fix.png'),Buffer.from(cap2.data,'base64'));
 await js("document.querySelector('button.nav[data-page=compare]').click();document.querySelector('#export').click();document.querySelector('#exportMd').click()");
 const jsonPath=path.join(dl,'tracedelta-evidence.json'),mdPath=path.join(dl,'tracedelta-summary.md');await retry(()=>fs.existsSync(jsonPath)&&fs.existsSync(mdPath),30000);
 const report=JSON.parse(fs.readFileSync(jsonPath)),md=fs.readFileSync(mdPath,'utf8');if(report.source!=='local application'||!report.git||!report.trace_analysis||!report.diagnosis?.factorial||!report.fix||!md.includes('Fix verification'))throw Error('Export incomplete');
 const evidence=JSON.parse(JSON.stringify(report));evidence.git.note+=' The checkout was an isolated generated fixture.';fs.writeFileSync(path.join(root,'evidence','stockroom-real-report.json'),JSON.stringify(evidence,null,2));fs.copyFileSync(mdPath,path.join(root,'evidence','stockroom-real-summary.md'));
 await js("document.querySelector('button.nav[data-page=history]').click()");await retry(()=>js("document.querySelector('#historyRows').textContent.includes('Stockroom inventory release')"));await js("document.querySelector('.historyrow').click()");await retry(()=>js("!document.querySelector('#compare').hidden"));
 await cdp('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await js("document.querySelector('button.nav[data-page=connect]').click()");if(!await js("document.documentElement.scrollWidth<=innerWidth"))throw Error('Mobile overflow');
 // Cancellation: run a new, longer comparison, cancel after its job is assigned.
 const priorReportId=await js('reportId');
 await js("fill("+JSON.stringify({...cfg,pairs:12,requests:12})+");document.querySelector('#authorize').checked=true;document.querySelector('#config').requestSubmit()");
 await retry(()=>js("!document.querySelector('#progress').hidden && job!==null"),15000);await js("document.querySelector('#cancel').click()");await retry(()=>js("document.querySelector('#progress').hidden && /cancel/i.test(document.querySelector('#notice').textContent)"),30000);
 if(await js('reportId')!==priorReportId)throw Error('Cancelled comparison replaced the completed report ID');
 console.log('PASS JSON/Markdown exports, stored history reopen, mobile layout, cancellation; JS exceptions:',errors.length);if(errors.length)throw Error(errors.join(', '));
 console.log('REPORT',JSON.stringify({comparison:report.routes.map(x=>({path:x.path,status:x.comparison.status,baseline:x.comparison.baseline,candidate:x.comparison.candidate,ci:x.comparison.ci})),trace:report.trace_analysis.matched_traces,spans:report.trace_analysis.matched_spans,files:report.git.files,trials:report.diagnosis.trials.map(x=>({label:x.label,support:x.support,delta:x.comparison.delta,residual:x.residual.status})),factorial:report.diagnosis.factorial,fix:report.fix.routes.map(x=>({path:x.path,status:x.status,base:x.residual.baseline,regressed:x.original.candidate,fixed:x.residual.candidate}))}));
 await cdp('Browser.close').catch(()=>{});console.log('PASS: independent Stockroom real API end-to-end workflow.');
})().catch(e=>{console.error(e);process.exitCode=1}).finally(async()=>{if(ws)ws.close();try{fs.writeFileSync(path.join(tmp,'stockroom','STOP'),'stop');await sleep(1500)}catch{}for(const p of children.reverse())if(!p.killed)p.kill();await sleep(500);process.exit(process.exitCode||0)});
