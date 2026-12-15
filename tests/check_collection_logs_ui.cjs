const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(__dirname+'/../service_ui.js','utf8');
const context=vm.createContext({Intl,Date,collectionSources:[{id:'AG0_PRICE',name:'白银期货日线'}],
    fmt:(value,digits)=>value.toFixed(digits),
    escapeHtml:value=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]))});
vm.runInContext(source.slice(source.indexOf('function collectionLogRows('),source.indexOf('function openCollectionLogs(')),context);
const row={started_at:'2026-12-15T06:00:00+00:00',source:'AG0_PRICE',trigger:'manual',status:'success',
    duration_seconds:1.23,fetched:735,matched:735,added:1,updated:17,conflicts:0,source_latest:'2026-12-14',error:''};
let html=context.collectionLogRows([row]).join('');
assert.match(html,/14:00:00/);
assert.match(html,/手动采集/);
assert.match(html,/白银期货日线/);
assert.match(html,/735 \/ 735/);
assert.match(html,/1 \/ 17/);
assert.match(html,/1\.2 秒/);
html=context.collectionLogRows([{...row,status:'failed',trigger:'scheduled',source:'',error:'失败 <script>alert(1)</script>'}]).join('');
assert.match(html,/定时采集/);
assert.match(html,/全部已配置来源/);
assert.match(html,/&lt;script&gt;/);
assert(!html.includes('<script>'));
html=context.collectionLogRows([{...row,status:'warning',conflicts:3}]).join('');
assert.match(html,/完成（有差异）/);
assert.match(html,/保留库内值/);
console.log('PASS: Beijing times, run labels, counts, duration, failed and warning states, escaped errors');
