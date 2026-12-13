// Сравнение двух каталогов, собранных из ОДНОЙ тестовой очереди. Никаких запросов к API/внешней сети.
// node tests/queue_bench.cjs путь-к-базовой-сборке путь-к-экспериментальной-сборке [путь-к-Chromium]
const fs = require('node:fs/promises');
const http = require('node:http');
const path = require('node:path');
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

async function measure(browser, dir) {
  const served = [];
  const mime = { '.js':'text/javascript', '.css':'text/css', '.html':'text/html', '.json':'application/json', '.svg':'image/svg+xml' };
  const server = http.createServer(async (req,res)=>{
    const name=new URL(req.url,'http://127.0.0.1').pathname.slice(1);
    if (!/^(?:queue\.html|queue\.(js|css)|favicon\.svg|audio-player\.(js|css)|report-helper\.js|site-data\/[0-9a-f]{20}\.json)$/.test(name)) {
      res.writeHead(404); res.end(); return;
    }
    try {
      const file = await fs.readFile(path.join(dir,name));
      served.push({name,bytes:file.length});
      res.writeHead(200,{'Content-Type':mime[path.extname(name)]+'; charset=utf-8','Content-Length':file.length}); res.end(file);
    } catch { res.writeHead(404); res.end(); }
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const origin='http://127.0.0.1:'+server.address().port;
  const results=[];
  try {
    for(let i=0;i<3;i++) {
      const context=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:'block'});
      try {
        await context.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
        const page=await context.newPage(); const errors=[];
        page.on('pageerror',e=>errors.push(String(e)));
        served.length=0; await page.goto(origin+'/queue.html',{waitUntil:'networkidle'});
        const metrics=await page.evaluate(()=>({
          tasks:window.__INITIAL_QUEUE__.length, cards:document.querySelectorAll('#queueList > article').length,
          forms:document.querySelectorAll('#queueList form').length, elements:document.querySelectorAll('*').length,
          queueElements:document.querySelectorAll('#queueList *').length,
          domContentLoadedMs:Math.round(performance.getEntriesByType('navigation')[0].domContentLoadedEventEnd),
          overflowPx:document.documentElement.scrollWidth-innerWidth,
        }));
        assert.deepEqual(errors,[]);
        metrics.htmlBytes=served.find(i=>i.name==='queue.html').bytes;
        metrics.startupBytes=served.reduce((v,i)=>v+i.bytes,0);
        metrics.startupDetailRequests=served.filter(i=>i.name.startsWith('site-data/')).length;
        metrics.startupRequests=served.map(i=>i.name).sort();
        results.push(metrics);
      } finally { await context.close(); }
    }
  } finally { await new Promise(resolve=>server.close(resolve)); }
  return {...results[0],domContentLoadedMs:results.map(r=>r.domContentLoadedMs).sort((a,b)=>a-b)[1]};
}

(async()=>{
  const [before,after,executablePath]=process.argv.slice(2);
  if (!before || !after) throw Error('Укажите оба каталога тестовой сборки');
  const browser=await chromium.launch({executablePath,headless:true,args:['--disable-dev-shm-usage','--disable-gpu']});
  try {
    const report={before:await measure(browser,path.resolve(before)),after:await measure(browser,path.resolve(after))};
    assert.equal(report.before.tasks,report.after.tasks); assert(report.before.tasks>25);
    assert.equal(report.after.cards,25); assert.equal(report.after.forms,0); assert.equal(report.after.startupDetailRequests,0);
    console.log(JSON.stringify(report,null,2));
  } finally { await browser.close(); }
})().catch(err=>{console.error(err); process.exitCode=1;});
