'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const {chromium} = require('playwright');
const root = path.resolve(__dirname, '..');
const folder = path.join(root, 'outputs/self-watch-ui');
(async () => {
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, 'http://localhost');
    const file = url.pathname.startsWith('/static/') ? path.join(root, 'web', url.pathname) : path.join(folder, (url.searchParams.get('role') === 'viewer' ? 'viewer' : 'admin') + '.html');
    if (!fs.existsSync(file)) {res.writeHead(404);res.end();return;}
    res.setHeader('content-type', file.endsWith('.js') ? 'text/javascript' : file.endsWith('.css') ? 'text/css' : 'text/html');
    res.end(fs.readFileSync(file));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const browser = await chromium.launch({headless:true, executablePath:process.env.PLAYWRIGHT_BROWSER_EXE || 'C:/Users/Administrator/AppData/Local/Google/Chrome/Application/chrome.exe'});
  try {
    for (const role of ['admin','viewer']) for (const width of [1440,390]) {
      const page = await browser.newPage({viewport:{width,height:950}});
      const errors = [], mutations = [];
      page.on('pageerror', e => errors.push(e.message));
      await page.route('https://**', route => route.abort());
      const rows = [{code:'600000',name:'<img src=x onerror=alert(1)>',enabled:1,notify:1,assessment:{status:'strong',last_price:10.05,vwap:9.99,breakout_price:10.03,quote_at:'2026-12-01T10:00:00+08:00',reason:'UI fixture: snapshot warning'}}];
      await page.route('**/api/realtime/watchlist**', async route => {
        const req = route.request();
        if (req.url().includes('/name/')) {
          await route.fulfill({json:{ok:true,name:'Resolved stock'}});return;
        }
        if (req.method() !== 'GET') {
          assert.equal(req.headers()['x-requested-with'],'XMLHttpRequest');
          mutations.push({method:req.method(),body:req.postDataJSON()});
          const value = req.postDataJSON();
          if (req.method() === 'PUT') {
            const prior = rows.find(r => r.code === value.code);
            if (prior) Object.assign(prior,value);
            else rows.push({...value,enabled:true,notify:true,assessment:{status:'waiting',reason:'UI fixture'}});
          } else rows.splice(rows.findIndex(r => req.url().endsWith(r.code)),1);
          await route.fulfill({json:{ok:true}});return;
        }
        await route.fulfill({json:{ok:true,rows,limit:20,alerts:[],session:{is_open:true,reason:'UI fixture'}}});
      });
      await page.goto(`http://127.0.0.1:${server.address().port}/realtime/watchlist?role=${role}`);
      await page.waitForFunction(() => document.querySelector('#watch-count').textContent.includes('1 / 20'));
      assert.equal(await page.locator('#watch-rows img').count(),0);
      assert.equal(await page.locator('#watch-add').count(),role === 'admin' ? 1 : 0);
      if (role === 'admin') {
        await page.fill('#watch-code','600001');
        await page.waitForFunction(() => document.querySelector('#watch-name').value === 'Resolved stock');
        await page.fill('#watch-name','UI stock');
        await page.click('#watch-add button');
        await page.waitForFunction(() => document.querySelector('#watch-count').textContent.includes('2 / 20'));
        await page.locator('[data-code="600001"][data-action="toggle"]').click();
        await page.waitForFunction(() => document.querySelector('[data-code="600001"][title="恢复"]'));
        await page.locator('[data-code="600001"][data-action="notify"]').uncheck();
        await page.waitForTimeout(150);
        assert.equal(mutations.at(-1).body.notify,false);
        page.once('dialog', d => d.accept());
        await page.locator('[data-code="600001"][data-action="remove"]').click();
        await page.waitForFunction(() => document.querySelector('#watch-count').textContent.includes('1 / 20'));
      }
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth),false);
      assert.deepEqual(errors,[]);
      await page.evaluate(() => document.querySelectorAll('.watch-scroll').forEach(el => el.scrollLeft = 0));
      await page.screenshot({path:path.join(folder,`${role}-${width}.png`),fullPage:true});
      await page.close();
    }
    console.log('Self-watch desktop/mobile UI passed; fixtures only, no real sends.');
  } finally {await browser.close();server.close();}
})().catch(e => {console.error(e);process.exitCode=1;});
