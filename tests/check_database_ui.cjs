const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(__dirname+'/../database_ui.js','utf8');
const service=fs.readFileSync(__dirname+'/../service_ui.js','utf8');
const elements=new Map();
function node(selector){
    if(!elements.has(selector))elements.set(selector,{value:'',classList:{add:()=>{}},innerHTML:'',textContent:'',disabled:false,onclick:null,onchange:null,addEventListener:()=>{},setAttribute:()=>{},insertAdjacentHTML:()=>{},click:()=>{}});
    return elements.get(selector);
}
const dialog={querySelector:node,querySelectorAll:()=>[],isConnected:true,addEventListener:()=>{}};
let captured;
const escapeHtml=value=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const context=vm.createContext({escapeHtml,databaseConnections:{DB_test:{name:'业务库',engine:'mysql',host:'db.internal',port:3306,database:'market',username:'reader',hasPassword:true}},databaseEngines:[{id:'mysql',name:'MySQL',port:3306,available:true},{id:'postgresql',name:'PostgreSQL',port:5432,available:true},{id:'sqlserver',name:'SQL Server',port:1433,available:true}],modal:(title,body,onSave,label)=>{captured={title,body,onSave,label};return dialog;},gridTable:(columns,rows)=>`<table>${columns.join('|')}${rows.join('')}</table>`});
vm.runInContext(service.slice(service.indexOf('function customMappingOptions('),service.indexOf('function openCustomInterface(')),context);
vm.runInContext(source,context);
context.openDatabaseConnectionEditor('DB_test');
assert.match(captured.title,/编辑数据库连接/);
for(const name of ['数据库类型','MySQL','PostgreSQL','SQL Server','数据库主机','端口','数据库名','只读账号','留空沿用','测试连接','TLS'])assert(captured.body.includes(name),name);
assert(!captured.body.includes('value="SECRET"'));
context.openDatabaseConnections();
assert.match(captured.title,/数据库连接/);
assert.match(node('[data-db-list]').innerHTML,/业务库/);
const commodity={name:'测试',code:'TEST',unit:'元/吨',factors:[{code:'stock',name:'库存',type:'数值',unit:'吨'}]};
context.openDatabaseTask(commodity);
for(const name of ['数据库连接','读取库表','读取字段','日期列','开始日期','结束日期','商品筛选列','商品筛选值','按更新时间增量读取','更新时间列','增量回查天数','测试并预览','数据库列名'])assert(captured.body.includes(name),name);
assert.equal(captured.label,'保存采集任务');
assert.match(node('[name="connectionId"]').innerHTML,/业务库/);
context.chooseCollectionType(commodity);
assert.match(captured.body,/HTTP 接口/);assert.match(captured.body,/数据库采集/);
console.log('PASS: reusable connection manager, three engines, secret fields, table/column discovery, date and symbol filters, incremental mode and source type choice');
