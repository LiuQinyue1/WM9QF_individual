/* Invoked by verify_browser.py. Only the disposable local site receives credentials. */
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const cfg = JSON.parse(fs.readFileSync(0, 'utf8'));
const obs = {};
const errors = [];
const mark = (name, details) => {
  obs[name] = details;
  console.log('PASS', name);
};

async function run() {
  const edge = await chromium.connectOverCDP(cfg.browser,{timeout:15000});
  try {
    const ctx = await edge.newContext({
      viewport:{width:1440,height:1024},locale:'en-GB',reducedMotion:'reduce',
      baseURL:cfg.base,acceptDownloads:true
    });
    ctx.setDefaultTimeout(15000);
    await ctx.route('**/*', route =>
      new URL(route.request().url()).origin === cfg.base ? route.continue() : route.abort());
    ctx.on('page',p => p.on('pageerror', e => errors.push(e.name)));
    ctx.on('response',r => {
      const address = new URL(r.url());
      if (r.status() >= 400 && !(address.pathname === '/records/' && r.status() === 400)) {
        errors.push('HTTP '+r.status());
      }
    });
    const p = await ctx.newPage();
    const elem = selector => p.locator(selector).first();
    const field = name => elem('#filters [name='+name+']');
    const button = name => p.getByRole('button',{name,exact:true});
    const download = async (name, target) => {
      const [file] = await Promise.all([
        p.waitForEvent('download'),p.getByRole('link',{name,exact:true}).click()
      ]);
      await file.saveAs(path.join(cfg.work,target+'.csv'));
    };
    const totals = async () => {
      await elem('.metrics .metric strong').waitFor();
      const raw = await p.locator('.metrics .metric strong').allTextContents();
      const [records,baskets,members,items] = raw.map(x=>Number(x.replaceAll(',','')));
      return {records,baskets,members,items};
    };
    const submit = async name => {
      const [r] = await Promise.all([
        p.waitForEvent('response',{predicate:r=>r.request().isNavigationRequest()}),
        button(name).click()
      ]);
      await p.waitForLoadState('load');
      return r.status();
    };
    const filter = async (term,exact) => {
      if (!await elem('#filters').isVisible()) await elem('.filter-toggle').click();
      await field('item_description').fill(term);
      await field('item_exact').setChecked(exact);
      assert.equal(await submit('Apply filters'),200);
    };
    await p.goto('/accounts/login/');
    await elem('[name=username]').fill('demo');
    await elem('[name=password]').fill(cfg.password);
    await button('Sign in').click();
    await p.waitForURL('**/analytics/');
    const before = await totals();
    assert.deepEqual(before,{records:38765,baskets:14963,members:3898,items:167});
    assert.equal(await p.locator('img.chart-image').evaluateAll(all=>
      all.filter(x=>x.complete && x.naturalWidth>0).length),4);
    mark('U1',before);

    const selections = {};
    for (const [kind,term,exact] of [['partial','milk',false],['exact','whole milk',true]]) {
      await p.goto('/analytics/');
      await filter(term,exact);
      selections[kind] = await totals();
      assert.equal(selections[kind].baskets,exact?2363:2958);
      if (!exact) assert.equal(selections[kind].records,8827);
      await p.goto('/records/');
      await filter(term,exact);
      await download('Raw CSV for re-import',kind);
    }
    mark('U2',selections);

    await p.goto('/analytics/');
    const picker = elem('.association-form input[name=item]');
    await picker.focus();
    await p.keyboard.type('milk');
    const options = p.locator('#recommendation-options [role=option]');
    assert.equal(await options.count(),4);
    await p.keyboard.press('ArrowDown');
    await p.keyboard.press('Enter');
    assert.equal(await picker.inputValue(),'whole milk');
    assert.equal(await elem('[name=min_shared_baskets]').inputValue(),'20');
    const ranked = {};
    for (const name of ['count','lift']) {
      await elem('select[name=rank_by]').selectOption(name);
      assert.equal(await submit('Find related items'),200);
      const first = elem('#relationships > .table-wrap tbody tr');
      const row = (await first.innerText()).replace(/\s+/g,' ');
      if (name==='count') {
        assert.match(row,/other vegetables .*222/);
        ranked.count = {item:'other vegetables',shared:222};
      } else {
        assert.match(row,/semi-finished bread .*25 .*1\.115/);
        ranked.lift = {item:'semi-finished bread',shared:25,lift:1.115};
      }
    }
    mark('U3',{choice:'whole milk',options:4,keys:['ArrowDown','Enter'],minimum:20,...ranked});

    await p.goto('/records/');
    await elem('.filter-toggle').click();
    await field('member_number').fill('1808');
    await field('start_date').fill('2015-12-01');
    await field('end_date').fill('2015-01-01');
    const invalid = await submit('Apply filters');
    assert.equal(invalid,400);
    assert.equal(await p.locator('#records-title, a[href^="/exports/"]').count(),0);
    await field('start_date').fill('');
    await field('end_date').fill('');
    assert.equal(await submit('Apply filters'),200);
    const records = await p.locator('table tbody tr').allTextContents();
    assert.ok(records.length===10 && records.every(r=>r.includes('1808')));
    mark('U4',{reversed_date_http:invalid,invalid_export_links:0,after_correction:records.length});

    const sizes = [];
    for (const [width,height] of [[640,400],[320,568]]) {
      await p.setViewportSize({width,height});
      await p.goto('/analytics/');
      const checkpoints = [];
      const tabTo = async (target,label) => {
        for (let n=0;n<110;n++) {
          await p.keyboard.press('Tab');
          const focused = await p.evaluate(selector=>{
            const el=document.activeElement;
            if(!el || !el.matches(selector)) return null;
            const style=window.getComputedStyle(el);
            const rect=el.getBoundingClientRect();
            return {
              focus:el.matches(':focus-visible'),
              outline:style.outlineStyle!=='none' && parseFloat(style.outlineWidth)>0,
              inViewport:rect.top<innerHeight && rect.bottom>0 && rect.left<innerWidth && rect.right>0
            };
          },target);
          if (focused) {
            assert.ok(focused.focus && focused.outline && focused.inViewport,
              label+' focus at '+width+'px '+JSON.stringify(focused));
            checkpoints.push(label);
            return;
          }
        }
        throw Error('Tab did not reach '+label+' at '+width+'px');
      };
      await tabTo('.filter-toggle','filter button');
      await p.keyboard.press('Enter');
      assert.equal(await field('member_number').evaluate(el=>el===document.activeElement),true);
      await tabTo('#filters [name=item_description]','item filter');
      await p.keyboard.press('Escape');
      assert.ok(!await elem('#filters').isVisible());
      await tabTo('section[aria-labelledby="items-title"] summary','item frequencies');
      await p.keyboard.press('Enter');
      const first=elem('[aria-label="Most frequent items by basket appearances"] tbody tr');
      assert.ok(await first.isVisible());
      assert.match((await first.innerText()).replace(/\s+/g,' '),/whole milk .*2363 .*2502/);
      await tabTo('#degree-data summary','network degrees');
      await p.keyboard.press('Enter');
      const nodes = p.locator('#degree-data tbody tr');
      assert.ok(await nodes.first().isVisible());
      assert.equal(await nodes.count(),28);
      await tabTo('[aria-label="Above-baseline product pairs"]','network pairs');
      const links = p.locator('[aria-label="Above-baseline product pairs"] tbody tr');
      assert.equal(await links.count(),20);
      assert.match(await links.first().innerText(),/1\.654/);
      const overflow = await p.evaluate(()=>
        document.documentElement.scrollWidth-document.documentElement.clientWidth);
      assert.equal(overflow,0);
      sizes.push({viewport_css_px:[width,height],tab_targets_with_outline:checkpoints,
                  visible_nodes_table_rows:28,pair_table_rows:20,document_overflow_px:overflow});
    }
    mark('U5',{checks:sizes,scope:'CSS viewports only. Native 200% zoom and perceived readability require a human reviewer.'});
    await p.setViewportSize({width:1440,height:1024});

    await p.goto('/imports/');
    await elem('input[type=file]').setInputFiles(cfg.fixture);
    await elem('select[name=date_format]').selectOption('%d-%m-%Y');
    await elem('select[name=duplicate_policy]').selectOption('preserve');
    await elem('select[name=mode]').selectOption('append');
    await button('Preview cleaning').click();
    await elem('#preview-title').waitFor();
    const summary=await elem('#preview dl').evaluate(dl=>Object.fromEntries(
      Array.from(dl.querySelectorAll('dt'),dt=>[dt.textContent,dt.nextElementSibling.textContent])));
    const accepted = Object.entries(summary).find(([k])=>/accepted/i.test(k));
    const rejected = Object.entries(summary).find(([k])=>/rejected/i.test(k));
    assert.equal(Number(accepted?.[1]),2);
    assert.equal(Number(rejected?.[1]),1);
    await download('Download rejected rows and reasons','rejected');
    await p.goto('/analytics/');
    assert.deepEqual(await totals(),before);
    mark('U6',{accepted:2,rejected:1,confirmed:false,records_after_preview:before.records});

    await p.goto('/records/');
    const del=elem('a[aria-label^="Delete record "]');
    const edit=elem('a[aria-label^="Edit record "]');
    const id=(await del.getAttribute('aria-label')).split(' ').at(-1);
    assert.equal(await edit.getAttribute('aria-label'),'Edit record '+id);
    const stale = await ctx.newPage();
    const confirmation = await del.getAttribute('href');
    await stale.goto(confirmation);
    const original = Number(await stale.locator('input[name=version]').inputValue());
    // Inactive tabs may conceal the workspace until the session is rechecked.
    await p.bringToFront();
    await edit.click();
    assert.equal(Number(await elem('input[name=version]').inputValue()),original);
    const changed='browser preflight item';
    await elem('input[name=item_description]').fill(changed);
    await button('Save record').click();
    await p.getByText('Record updated.',{exact:true}).waitFor();
    await stale.bringToFront();
    await stale.getByRole('button',{name:'Delete record',exact:true}).click();
    await stale.getByText(/This record changed. Refresh it before deleting/).waitFor();
    await stale.goto(confirmation);
    assert.equal(await stale.locator('.detail-list dd').last().innerText(),changed);
    const fresh = Number(await stale.locator('input[name=version]').inputValue());
    assert.equal(fresh,original+1);
    mark('U7',{tabs:2,stale_delete_refused:true,retained_new_value:true,version_delta:fresh-original});
    assert.deepEqual(errors,[]);
    const data = {
      kind:'Automated developer checks, independent user acceptance outstanding',
      browser:'Microsoft Edge '+edge.version(), playwright:require('playwright/package.json').version,
      unanticipated_http_or_script_errors:errors.length, observations:obs
    };
    fs.writeFileSync(path.join(cfg.work,'evidence.json'),JSON.stringify(data));
    await ctx.close();
  } finally {
    await edge.close();
  }
}
run().catch(e => {
  console.error(e.stack.replaceAll(cfg.password,'[redacted]'));
  process.exitCode=1;
});
