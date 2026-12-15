let revision;
let collectionSources=[];
let databaseConnections={};
let databaseEngines=[];
const collectionSelection={};
let commodityRowLimit = 10;
let commodityPageNumber = 1;
let commodityView='list';
let commoditySearch='';
let commodityStatus='all';

function commodityDateLabel(commodity) {
    return commodity.factors.some(f=>f.code==='period_start') ? '统计期截止日' : '日期';
}

function commodityPriceLabel(commodity) {
    return commodity.factors.some(f=>f.code==='period_start') ? '旬度监测价' : '收盘价';
}

function commodityPageCount(commodity) {
    return Math.max(1, Math.ceil(commodity.rows.length / commodityRowLimit));
}

function commodityCell(value,unit,type='数值'){
    if(value==null||value==='')return '—';
    if(type!=='数值'||(typeof value!=='number'&&typeof value!=='string'))return escapeHtml(value);
    if(typeof value==='string'&&!value.trim())return '—';
    const numeric=Number(value);
    if(!Number.isFinite(numeric))return escapeHtml(value);
    const digits=['手','张'].includes(unit)&&Number.isInteger(numeric)?0
        :unit==='小数比例'?6
        :['人民币/美元','雷亚尔/美元'].includes(unit)?4
        :2;
    const rounded=numeric.toFixed(digits);
    return Number(rounded)===0?(0).toFixed(digits):rounded;
}

function commodityPageRows(commodity) {
    commodityPageNumber = Math.min(commodityPageNumber, commodityPageCount(commodity));
    const end = commodity.rows.length - (commodityPageNumber - 1) * commodityRowLimit;
    return commodity.rows.slice(Math.max(0, end - commodityRowLimit), end).reverse();
}

function commodityPager(commodity) {
    const pages = commodityPageCount(commodity);
    return `<div class="commodity-pager" aria-label="商品数据分页">
      <button class="btn" data-page-step="-1" ${commodityPageNumber===1?'disabled':''}>上一页</button>
      <span role="status" tabindex="-1" id="commodity-page-status">第 ${commodityPageNumber} / ${pages} 页</span>
      <button class="btn" data-page-step="1" ${commodityPageNumber===pages?'disabled':''}>下一页</button>
    </div>`;
}
async function api(path, body) {
    const response = await fetch('/api/'+path,body ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : {});
    const result = await response.json();
    if (!response.ok) throw Object.assign(new Error(result.error || '请求失败'), {status:response.status});
    return result;
}

function sync(result) {
    const selected=commodities[commodityIndex]?.code;
    revision = result.version;
    commodities = result.commodities;
    registry = result.models;
    collectionSources = result.collectionSources || [];
    databaseConnections=result.databaseConnections||{};
    databaseEngines=result.databaseEngines||[];
    const selectedIndex=commodities.findIndex(commodity=>commodity.code===selected);
    commodityIndex=selectedIndex>=0?selectedIndex:Math.max(0,Math.min(commodityIndex,commodities.length-1));
    updateInference();
}

async function save(action,item={},code=commodities[commodityIndex]?.code) {
    try {
        const result = await api('actions',{action,item,code,version:revision});
        sync(result);
        return result;
    } catch(error) {
        if(error.status===409) sync(await api('state'));
        throw error;
    }
}

const collectionFrequencies={
    daily:'每天', weekdays:'周一至周五', interval:'自定义间隔'
};
const collectionUnits={
    minutes:{label:'分钟',size:1},
    hours:{label:'小时',size:60},
    days:{label:'天',size:1440}
};
const legacyInterval=frequency=>/^(\d+)(m|h)$/.exec(frequency||'');

function collectionScheduleLabel(schedule){
    const legacy=legacyInterval(schedule.frequency);
    if(legacy)return `每隔 ${legacy[1]} ${legacy[2]==='h'?'小时':'分钟'}`;
    if(schedule.frequency==='interval'){
        const unit=collectionUnits[schedule.intervalUnit];
        return `每隔 ${schedule.intervalValue} ${unit?.label||''} · 起算 ${schedule.at}`;
    }
    return `${collectionFrequencies[schedule.frequency]||schedule.frequency} ${schedule.at}`;
}

function scheduleRows(schedule){
    const formatTime=value=>escapeHtml(value.slice(0,16).replace('T',' '))+'（北京时间）';
    const result=schedule?.lastResult;
    const status=schedule?.enabled?escapeHtml(collectionScheduleLabel(schedule)):'未启用';
    return `<dt>定时采集</dt><dd>${status}</dd>
      ${schedule?.enabled&&schedule.nextRun?`<dt>下次运行</dt><dd>${formatTime(schedule.nextRun)}</dd>`:''}
      ${schedule?.lastRun?`<dt>上次定时</dt><dd>${formatTime(schedule.lastRun)}</dd>`:''}
      ${result?`<dt>执行结果</dt><dd>${result.error?'失败 · '+escapeHtml(result.error):`新增 ${result.added} 条，补齐 ${result.updated} 个字段，保留 ${result.conflicts} 处差异的原值`}</dd>`:''}`;
}

function showCollectionDifferences(results,sources,commodityCode){
    const total=results.reduce((count,result)=>count+result.conflicts,0);
    const details=results.flatMap(result=>(result.conflictDetails||[]).map(detail=>({
        ...detail, source:sources.find(item=>item.id===result.source)
    }))).slice(0,30);
    const canAdopt=detail=>commodityCode==='AG0'&&detail.source?.id==='AG0_FRED';
    const selectable=details.some(canAdopt);
    const columns=['样本日期','来源','字段','库内值','接口返回值'];
    if(selectable)columns.unshift('采纳');
    const table=gridTable(columns,details.map((detail,index)=>
        `<tr>${selectable?`<td>${canAdopt(detail)?`<input type="checkbox" name="adopt" value="${index}" aria-label="采纳 ${escapeHtml(detail.date)} ${escapeHtml(detail.source.fields[detail.field]||detail.field)} 的接口值">`:'—'}</td>`:''}
          <td>${escapeHtml(detail.date)}</td><td>${escapeHtml(detail.source?.name||'—')}</td>
          <td>${escapeHtml(detail.source?.fields[detail.field]||detail.field)}</td>
          <td>${escapeHtml(detail.stored)}</td><td>${escapeHtml(detail.received)}</td></tr>`
    ));
    const note=details.length
        ? (details.length<total?`共 ${total} 处，显示其中 ${details.length} 处。`:'')
        : '这次旧记录只有差异总数。再次采集即可生成逐字段明细。';
    const body=`<p class="modal-tip">${selectable?'勾选要采纳的接口值，其余差异保留库内值。采纳汇率或实际利率等指标时，会同步更新对应的观测变化。':'接口返回值与库内已有值不同。采集已保留库内原值。'}${note}</p>
        ${details.length?table:''}${selectable?'<p class="modal-tip collection-resolution-error" role="alert" hidden></p>':''}`;
    const mask=modal('采集差异明细',body,selectable?async(form)=>{
        if(submit.disabled)return false;
        const choices=form.getAll('adopt').map(index=>{
            const {date,field,stored,received}=details[Number(index)];
            return {date,field,stored,received};
        });
        const errorText=mask.querySelector('[role="alert"]');
        busy=true;
        refreshSubmit();
        errorText.hidden=true;
        try{
            const {collectionResult:{adopted,linked}}=await save('resolve_fred_differences',{choices},commodityCode);
            toast(`已采纳 ${adopted} 处差异${linked?`，同步更新 ${linked} 个观测变化值`:''}`);
        }catch(error){
            errorText.textContent=error.message;
            errorText.hidden=false;
            return false;
        }finally{
            busy=false;
            refreshSubmit();
        }
    }:null,'采纳选中值');
    if(!selectable)return;
    mask.querySelector('.modal-box').classList.add('collection-resolution');
    mask.querySelector('.modal-foot [data-close]').textContent='保留原值';
    const submit=mask.querySelector('[type="submit"]');
    const checkboxes=[...mask.querySelectorAll('[name="adopt"]')];
    let busy=false;
    const refreshSubmit=()=>{
        submit.disabled=busy||!checkboxes.some(box=>box.checked);
        submit.textContent=busy?'正在确认…':'采纳选中值';
    };
    mask.addEventListener('change',refreshSubmit);
    refreshSubmit();
}

async function collectConfiguredSources(commodity,sources){
    const active=sources.filter(source=>commodity.collections?.some(task=>task.source===source.id));
    const totals={added:0,updated:0,conflicts:0};
    const results=[];
    const problems=[];
    for(const source of active){
        try{
            const reply=await save('collect',{source:source.id},commodity.code);
            for(const key of Object.keys(totals))totals[key]+=reply.collectionResult[key];
            results.push({...reply.collectionResult,source:source.id});
        }catch(error){
            problems.push(`${source.name}：${error.message}`);
        }
    }
    if(managementPage==='commodities'&&commodityTab==='collection'&&commodities[commodityIndex]?.code===commodity.code)
        commodityPage();
    if(problems.length){
        modal('采集未全部完成',`<p class="modal-tip">已新增 ${totals.added} 条、补齐 ${totals.updated} 个字段。</p>
            <ul>${problems.map(line=>`<li>${escapeHtml(line)}</li>`).join('')}</ul>`);
        return;
    }
    toast(`采集完成：新增 ${totals.added} 条，补齐 ${totals.updated} 个字段${totals.conflicts?`，保留 ${totals.conflicts} 处差异的原值`:''}`);
    if(totals.conflicts)showCollectionDifferences(results,sources,commodity.code);
}

function configureSchedule(commodity, interfaceId){
    const schedule=commodity.collectionSchedules?.[interfaceId];
    const legacy=legacyInterval(schedule?.frequency);
    const frequency=legacy?'interval':schedule?.frequency||'daily';
    const intervalValue=legacy?.[1]||schedule?.intervalValue||1;
    const intervalUnit=legacy?(legacy[2]==='h'?'hours':'minutes'):schedule?.intervalUnit||'hours';
    const dialog=modal('定时采集',`
      <label class="collection-schedule-toggle"><input name="enabled" type="checkbox" ${schedule?.enabled?'checked':''}> 启用定时采集</label>
      <div class="field"><label for="schedule-frequency">采集频率</label>
        <select id="schedule-frequency" name="frequency">
          ${Object.entries(collectionFrequencies).map(([value,label])=>
              `<option value="${value}" ${value===frequency?'selected':''}>${label}</option>`).join('')}
        </select>
      </div>
      <div class="collection-interval-fields" id="schedule-interval-fields">
        <div class="field"><label for="schedule-interval-value">每隔</label>
          <input id="schedule-interval-value" name="intervalValue" type="number" min="1" step="1" required value="${escapeHtml(intervalValue)}">
        </div>
        <div class="field"><label for="schedule-interval-unit">时间单位</label>
          <select id="schedule-interval-unit" name="intervalUnit">
            ${Object.entries(collectionUnits).map(([value,unit])=>
                `<option value="${value}" ${value===intervalUnit?'selected':''}>${unit.label}</option>`).join('')}
          </select>
        </div>
      </div>
      <div class="field"><label id="schedule-time-label" for="schedule-time">采集时间（北京时间）</label>
        <input id="schedule-time" name="at" type="time" required value="${escapeHtml(legacy?'00:00':schedule?.at||'18:30')}">
      </div>
      <p class="modal-tip" id="schedule-interval-note">起算时间决定采集间隔从何时开始。日线接口仍按日提供数据。</p>
      <p class="modal-tip">本地服务运行期间会自动采集，关闭网页后仍可执行。</p>
      <p class="collection-test-result" role="status"></p>`,async (form,mask)=>{
        const submit=mask.querySelector('[type="submit"]');
        if(submit.disabled)return false;
        submit.disabled=true;
        try{
            const config={
                interface:interfaceId,enabled:form.has('enabled'),frequency:form.get('frequency'),at:form.get('at')
            };
            if(config.frequency==='interval'){
                config.intervalValue=Number(form.get('intervalValue'));
                config.intervalUnit=form.get('intervalUnit');
            }
            await save('collection_schedule',config,commodity.code);
            toast('定时采集配置已保存');
        }catch(error){
            mask.querySelector('[role="status"]').textContent=error.message;
            submit.disabled=false;
            return false;
        }
    },'保存配置');
    const frequencyInput=dialog.querySelector('#schedule-frequency');
    const intervalFields=dialog.querySelector('#schedule-interval-fields');
    const valueInput=dialog.querySelector('#schedule-interval-value');
    const unitInput=dialog.querySelector('#schedule-interval-unit');
    function updateScheduleFields(){
        const custom=frequencyInput.value==='interval';
        intervalFields.hidden=!custom;
        valueInput.disabled=!custom;
        unitInput.disabled=!custom;
        valueInput.max=30*1440/collectionUnits[unitInput.value].size;
        dialog.querySelector('#schedule-time-label').textContent=custom?'起算时间（北京时间）':'采集时间（北京时间）';
        dialog.querySelector('#schedule-interval-note').hidden=!custom;
    }
    frequencyInput.addEventListener('change',updateScheduleFields);
    unitInput.addEventListener('change',updateScheduleFields);
    updateScheduleFields();
    dialog.querySelector('[name="enabled"]').focus();
}

setInterval(async ()=>{
    const panel=management.querySelector('#collection-schedule-status');
    if(managementPage!=='commodities'||commodityTab!=='collection'||!panel)return;
    const commodity=commodities[commodityIndex];
    const interfaceId=collectionSelection[commodity.code];
    try{
        const schedules=await api('collection-schedules');
        if(!panel.isConnected||commodities[commodityIndex]!==commodity)return;
        commodity.collectionSchedules=schedules[commodity.code]||{};
        panel.innerHTML=scheduleRows(commodity.collectionSchedules[interfaceId]);
    }catch{
        // Keep the latest displayed status while the local service is unavailable.
    }
},15000);

const originalCommodityPage=commodityPage;
function commodityListRows(){
    const query=commoditySearch.trim().toLocaleLowerCase();
    const items=commodities.filter(commodity=>(!query||`${commodity.name} ${commodity.code}`.toLocaleLowerCase().includes(query))
        &&(commodityStatus==='all'||(commodity.enabled!==false)===(commodityStatus==='enabled')));
    return items.map(commodity=>{
        const linked=registry.filter(model=>model.commodityCode===commodity.code);
        const latest=commodity.rows.reduce((day,row)=>row.date>day?row.date:day,'');
        const enabled=commodity.enabled!==false;
        const attributes=`data-commodity-code="${escapeHtml(commodity.code)}"`;
        const cannotDelete=commodity.rows.length>0||linked.length>0;
        return `<tr><td><strong>${escapeHtml(commodity.name)}</strong><small class="commodity-code">${escapeHtml(commodity.code)}</small></td>
            <td>${escapeHtml(commodity.unit||'—')}</td><td>${commodity.rows.length}</td><td>${latest||'暂无行情'}</td>
            <td>${linked.length}</td><td><span class="commodity-state ${enabled?'enabled':'disabled'}">${enabled?'已启用':'已停用'}</span></td>
            <td><div class="actions commodity-row-actions">${action('管理数据','commodity-data',attributes)}${action('编辑','commodity-edit',attributes)}
            ${action(enabled?'停用':'启用','commodity-toggle',attributes)}${action('删除','commodity-delete',`${attributes} ${cannotDelete?'disabled title="已有行情或模型，请使用停用"':''}`)}</div></td></tr>`;
    }).join('');
}
function commodityListPage(){
    const enabled=commodities.filter(commodity=>commodity.enabled!==false).length;
    management.innerHTML=`<div class="heading"><div><h1>大宗商品管理</h1><p class="subtitle">维护商品信息，管理行情、影响因子和数据采集。</p></div>
        <button class="btn primary" data-manage="commodity">新增商品</button></div>
        <div class="commodity-summary"><span>全部商品 <strong>${commodities.length}</strong></span><span>已启用 <strong>${enabled}</strong></span><span>已停用 <strong>${commodities.length-enabled}</strong></span></div>
        <section class="card commodity-list-card"><div class="manage-toolbar"><h2>商品列表</h2><div class="actions commodity-filters">
        <input id="commodity-search" type="search" placeholder="搜索商品名称或代码" aria-label="搜索商品名称或代码" value="${escapeHtml(commoditySearch)}">
        <select id="commodity-status" aria-label="商品状态">${[['all','全部状态'],['enabled','已启用'],['disabled','已停用']].map(([value,label])=>`<option value="${value}" ${commodityStatus===value?'selected':''}>${label}</option>`).join('')}</select></div></div>
        ${gridTable(['商品名称 / 代码','价格单位','数据条数','最新行情日期','关联模型','状态','操作'],[commodityListRows()].filter(Boolean))}</section>`;
}
commodityPage=function(){
    if(commodityView==='list'||!commodities.length){commodityListPage();return;}
    originalCommodityPage();
    management.querySelector('.heading')?.insertAdjacentHTML('beforeend','<button class="btn" data-manage="commodity-list">返回商品列表</button>');
    if(commodityTab!=='collection')return;
    const commodity=commodities[commodityIndex];
    if(!commodity)return;
    const sources=collectionSources.filter(source=>source.code===commodity.code);
    const section=management.querySelector('section.card');
    const tabs=section.querySelector('.manage-tabs')?.outerHTML||'';
    const picker=`<div class="manage-toolbar"><select id="commodity-picker" aria-label="选择管理商品">${commodities.map((item,index)=>`<option value="${index}" ${index===commodityIndex?'selected':''}>${escapeHtml(commodityDisplayName(item))} · ${escapeHtml(item.code)}</option>`).join('')}</select><div class="actions"><button type="button" class="btn" data-source-action="database-connections">数据库连接</button><button type="button" class="btn primary" data-source-action="custom-new">新增采集接口</button></div></div>`;
    if(!sources.length){section.innerHTML=picker+tabs+'<div class="empty">暂无采集接口，点击“新增采集接口”配置接口地址和字段映射。</div>';return;}
    const interfaces=[...new Map(sources.map(item=>[item.interface||item.id,{id:item.interface||item.id,name:item.interfaceName||item.name,url:item.interfaceUrl||item.url}])).values()];
    const selectedInterface=interfaces.find(item=>item.id===collectionSelection[commodity.code])||interfaces[0];
    collectionSelection[commodity.code]=selectedInterface.id;
    const members=sources.filter(item=>(item.interface||item.id)===selectedInterface.id);
    const tasks=(commodity.collections||[]).filter(task=>members.some(member=>member.id===task.source));
    const lastRuns=tasks.map(task=>task.lastRun).filter(Boolean).sort();
    const lastDifferences=tasks.reduce((sum,task)=>sum+(task.lastResult?.conflicts||0),0);

    section.innerHTML=picker+tabs+`<div class="collection-config"><div class="field"><label for="collection-source">采集接口</label><select id="collection-source">${interfaces.map(item=>`<option value="${escapeHtml(item.id)}" ${item.id===selectedInterface.id?'selected':''}>${escapeHtml(item.name)}</option>`).join('')}</select></div><div class="collection-selected"><div class="collection-source-head"><div><h3>${escapeHtml(selectedInterface.name)}</h3></div><span class="collection-state">${tasks.length?'已配置':'待配置'}</span></div><dl><dt>采集字段</dt><dd>已选 ${tasks.reduce((n,task)=>n+task.fields.length,0)} / ${members.reduce((n,item)=>n+Object.keys(item.fields).length,0)} 个</dd></dl><div class="collection-actions"><button class="btn primary" data-source-action="save-config" data-interface="${selectedInterface.id}">配置字段</button><button class="btn" data-source-action="test" data-interface="${selectedInterface.id}">测试接口</button><button class="btn" data-source-action="collect" data-interface="${selectedInterface.id}" ${tasks.length?'':'disabled'}>立即采集</button><button class="btn" data-source-action="schedule" data-interface="${selectedInterface.id}">定时采集</button></div><dl><dt>上次运行</dt><dd>${lastRuns.length?escapeHtml(lastRuns.at(-1).slice(0,16).replace('T',' '))+' UTC':'尚未运行'} ${lastDifferences?`<button type="button" class="btn collection-difference-button" data-source-action="differences" data-interface="${escapeHtml(selectedInterface.id)}">查看 ${lastDifferences} 处差异</button>`:''}</dd></dl><dl id="collection-schedule-status">${scheduleRows(commodity.collectionSchedules?.[selectedInterface.id])}</dl></div></div>`;
    section.querySelector('.collection-actions').insertAdjacentHTML('beforeend',`<button type="button" class="btn" data-source-action="logs" data-interface="${selectedInterface.id}">采集日志</button>`);
    const custom=members.find(source=>source.custom);
    if(custom){
        section.querySelector('.collection-source-head h3').insertAdjacentHTML('beforeend',' <span class="tag">自定义</span>');
        section.querySelector('.collection-actions').insertAdjacentHTML('beforeend',`<button type="button" class="btn" data-source-action="custom-edit" data-interface="${selectedInterface.id}">编辑接口</button><button type="button" class="btn" data-source-action="custom-delete" data-interface="${selectedInterface.id}">删除接口</button>`);
        const sourceType=custom.config.kind==='database'?`数据库 · ${databaseConnections[custom.config.connectionId]?.name||'连接不存在'} · ${custom.config.table}`:custom.config.method;
        section.querySelector('.collection-selected').insertAdjacentHTML('beforeend',`<p class="custom-interface-summary">${escapeHtml(sourceType)} · ${escapeHtml(custom.config.primary?'行情采集':'因子补齐')} · 日期格式 ${escapeHtml(custom.config.dateFormat)} · 当日数据 ${escapeHtml(custom.config.availableAfter)} 后入库</p>`);
    }
};

function customMappingOptions(commodity,selected='close'){
    return [{code:'close',name:'收盘价',unit:commodity.unit,type:'数值'},...commodity.factors].map(field=>`<option value="${escapeHtml(field.code)}" ${field.code===selected?'selected':''}>${escapeHtml(field.name)} · ${escapeHtml(field.code)}${field.unit?' · '+escapeHtml(field.unit):''} (${escapeHtml(field.type)})</option>`).join('');
}

function customMappingRow(commodity,target='close',rule={}){
    return `<tr><td><select data-map-target aria-label="商品目标字段">${customMappingOptions(commodity,target)}</select></td>
        <td><input data-map-path aria-label="来源字段路径" placeholder="例如 quote.close" value="${escapeHtml(rule.path||'')}"></td>
        <td><input type="number" step="any" data-map-scale aria-label="数值倍率" value="${escapeHtml(rule.scale??1)}"></td>
        <td><input type="number" step="any" data-map-offset aria-label="数值偏移" value="${escapeHtml(rule.offset??0)}"></td>
        <td><button type="button" class="btn" data-map-remove>移除</button></td></tr>`;
}

function openCustomInterface(commodity,source=null){
    const config=source?.config||{name:'',url:'',method:'GET',dataPath:'',datePath:'date',dateFormat:'iso',primary:true,availableAfter:'18:00',mapping:{close:{path:'close',scale:1,offset:0}}};
    const entry=(label,name,value,placeholder='')=>`<div class="field"><label for="custom-${name}">${label}</label><input id="custom-${name}" name="${name}" value="${escapeHtml(value)}" placeholder="${escapeHtml(placeholder)}" required></div>`;
    const body=`<div class="custom-interface-grid">${entry('接口名称','name',config.name,'例如 白银行情 API')}${entry('接口地址','url',config.url,'https://api.example.com/prices?symbol=AG0')}
        <div class="field"><label for="custom-method">请求方式</label><select id="custom-method" name="method"><option value="GET" ${config.method==='GET'?'selected':''}>GET</option><option value="POST" ${config.method==='POST'?'selected':''}>POST JSON</option></select></div>
        <div class="field"><label for="custom-primary">采集用途</label><select id="custom-primary" name="primary"><option value="true" ${config.primary?'selected':''}>行情采集：可新增日期，必须包含收盘价</option><option value="false" ${config.primary?'':'selected'}>因子补齐：仅补齐已有日期</option></select></div>
        <div class="field"><label for="custom-dataPath">数据列表路径</label><input id="custom-dataPath" name="dataPath" value="${escapeHtml(config.dataPath)}" placeholder="例如 data.items；根节点为数组时留空"></div>
        ${entry('日期字段路径','datePath',config.datePath,'例如 trade_date')}
        <div class="field"><label for="custom-dateFormat">来源日期格式</label><select id="custom-dateFormat" name="dateFormat">${[['iso','YYYY-MM-DD'],['compact','YYYYMMDD'],['slash','YYYY/MM/DD']].map(([value,label])=>`<option value="${value}" ${config.dateFormat===value?'selected':''}>${label}</option>`).join('')}</select></div>
        <div class="field"><label for="custom-availableAfter">当日数据可用时间（北京时间）</label><input id="custom-availableAfter" name="availableAfter" type="time" value="${escapeHtml(config.availableAfter)}" required></div>
        <div class="field"><label for="custom-headers">请求头（JSON，可选）</label><textarea id="custom-headers" name="headers" autocomplete="off" spellcheck="false" placeholder='{"Authorization":"Bearer ..."}'></textarea>
        <small>${config.hasHeaders?'已保存请求头，留空沿用；修改地址或方式后不沿用。':''}</small><label class="custom-clear-secret"><input type="checkbox" name="clearHeaders">清除已保存请求头</label></div>
        <div class="field"><label for="custom-body">POST 请求体（JSON，可选）</label><textarea id="custom-body" name="body" spellcheck="false" placeholder='{"symbol":"AG0"}'></textarea><small>${config.hasBody?'已保存请求体，留空沿用；修改地址或方式后不沿用。':''}</small><label class="custom-clear-secret"><input type="checkbox" name="clearBody">清除已保存请求体</label></div></div>
        <div class="custom-mapping-heading"><h3>字段映射</h3><button type="button" class="btn" data-map-add>添加映射</button></div>
        <p class="modal-tip">先在“影响因子”中定义商品字段，再映射接口字段。来源路径支持 a.b 和 a[0].b。数值入库 = 来源值 × 倍率 + 偏移；请将单位换算为目标字段单位。日期须表示数据可用于该日的日期，不自动推测发布滞后。</p>
        <div class="manage-table custom-mapping-table"><table><thead><tr><th>商品目标字段</th><th>来源字段路径</th><th>倍率</th><th>偏移</th><th>操作</th></tr></thead><tbody>${Object.entries(config.mapping).map(([target,rule])=>customMappingRow(commodity,target,rule)).join('')}</tbody></table></div>
        <p class="modal-tip">首版支持单页 JSON 数组，不自动遍历分页。请在接口参数中限制范围（最多10000条、3MB）。空值不覆盖已有数据；重复日期或类型错误会阻止本次入库。编辑保存后暂停此接口的定时任务，测试后可重新开启。</p>
        <div class="custom-preview-actions"><button type="button" class="btn" data-custom-test>测试并预览</button><span role="status" data-custom-status></span></div>
        <div class="custom-preview" data-custom-preview></div>`;
    const dialog=modal(source?'编辑采集接口':'新增采集接口',body,async(form,mask)=>{
        const submit=mask.querySelector('[type="submit"]');
        if(submit.disabled)return false;
        submit.disabled=true;
        try{
            const draft=readDraft(form);
            await save('custom_interface',{id:source?.id,config:draft},commodity.code);
            const latest=commodities.find(item=>item.code===commodity.code);
            const saved=Object.entries(latest.customInterfaces||{}).find(([,value])=>value.name===draft.name);
            if(saved)collectionSelection[commodity.code]=saved[0];
            toast('采集接口已保存');
        }catch(error){status.textContent=error.message;return false;}
        finally{submit.disabled=false;}
    },'保存接口');
    dialog.querySelector('.modal-box').classList.add('custom-interface-dialog');
    const status=dialog.querySelector('[data-custom-status]');
    const preview=dialog.querySelector('[data-custom-preview]');
    const test=dialog.querySelector('[data-custom-test]');
    function readDraft(form){
        const mapping={};
        for(const row of dialog.querySelectorAll('.custom-mapping-table tbody tr')){
            const target=row.querySelector('[data-map-target]').value;
            if(Object.hasOwn(mapping,target))throw new Error('每个商品字段只能映射一次');
            const scale=row.querySelector('[data-map-scale]').value;
            const offset=row.querySelector('[data-map-offset]').value;
            if(!scale.trim()||!offset.trim())throw new Error('请填写倍率和偏移');
            mapping[target]={path:row.querySelector('[data-map-path]').value.trim(),scale:Number(scale),offset:Number(offset)};
        }
        const parse=(value,label)=>{try{return JSON.parse(value);}catch{throw new Error(label+'必须是有效 JSON');}};
        const method=form.get('method');
        const headersText=form.get('headers').trim();
        const bodyText=form.get('body').trim();
        return {name:form.get('name').trim(),url:form.get('url').trim(),method,
            primary:form.get('primary')==='true',dataPath:form.get('dataPath').trim(),datePath:form.get('datePath').trim(),
            dateFormat:form.get('dateFormat'),availableAfter:form.get('availableAfter'),mapping,
            headers:form.has('clearHeaders')?{}:headersText?parse(headersText,'请求头'):source?null:{},
            body:method==='POST'&&bodyText&&!form.has('clearBody')?parse(bodyText,'请求体'):null,
            keepBody:method==='POST'&&!bodyText&&!form.has('clearBody')};
    }
    dialog.querySelector('[data-map-add]').onclick=()=>{
        const selected=new Set([...dialog.querySelectorAll('[data-map-target]')].map(input=>input.value));
        const next=['close',...commodity.factors.map(field=>field.code)].find(code=>!selected.has(code));
        if(!next){status.textContent='所有商品字段均已添加';return;}
        dialog.querySelector('.custom-mapping-table tbody').insertAdjacentHTML('beforeend',customMappingRow(commodity,next));
    };
    dialog.addEventListener('click',event=>{if(event.target.closest('[data-map-remove]'))event.target.closest('tr').remove();});
    function updateMethod(){dialog.querySelector('[name="body"]').disabled=dialog.querySelector('[name="method"]').value!=='POST';}
    dialog.querySelector('[name="method"]').onchange=updateMethod;updateMethod();
    test.onclick=async()=>{
        test.disabled=true;status.textContent='正在测试接口并校验字段…';preview.innerHTML='';
        try{
            const draft=readDraft(new FormData(dialog.querySelector('form')));
            const result=await api('custom-collection-test',{code:commodity.code,id:source?.id,config:draft,version:revision});
            if(!dialog.isConnected)return;
            status.textContent=`返回 ${result.count} 条，匹配 ${result.result.matched} 条；预计新增 ${result.result.added} 行、补齐 ${result.result.updated} 字段、差异 ${result.result.conflicts} 处、跳过 ${result.result.skipped||0} 条（仅预览，未入库）。`;
            const keys=Object.keys(draft.mapping);
            preview.innerHTML=gridTable(['日期',...keys.map(escapeHtml)],result.preview.map(row=>`<tr><td>${escapeHtml(row.d)}</td>${keys.map(key=>`<td>${escapeHtml(row[key]??'—')}</td>`).join('')}</tr>`));
        }catch(error){status.textContent=error.message;}
        finally{test.disabled=false;}
    };
    dialog.addEventListener('input',()=>{status.textContent='配置已修改，可重新测试预览。';preview.innerHTML='';});
}

function collectionLogRows(records){
    const statuses={success:'成功',warning:'完成（有差异）',failed:'失败'};
    const time=value=>new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).format(new Date(value));
    return records.map(row=>{
        const source=collectionSources.find(item=>item.id===row.source);
        const detail=row.error||(row.conflicts?'已有非空值与来源不同，保留库内值，可在采集差异明细中核对。':'采集完成');
        return `<tr><td>${escapeHtml(time(row.started_at))}</td><td>${row.trigger==='scheduled'?'定时采集':'手动采集'}</td>
            <td>${escapeHtml(source?.name||(row.source||'全部已配置来源'))}</td>
            <td><span class="collection-log-state ${escapeHtml(row.status)}">${statuses[row.status]||escapeHtml(row.status)}</span></td>
            <td>${fmt(row.duration_seconds,1)} 秒</td><td>${row.fetched} / ${row.matched}</td>
            <td>${row.added} / ${row.updated}</td><td>${row.conflicts}</td>
            <td>${escapeHtml(row.source_latest||'—')}</td><td class="collection-log-detail">${escapeHtml(detail)}</td></tr>`;
    });
}

function openCollectionLogs(commodity,interfaceId){
    const source=collectionSources.find(item=>item.code===commodity.code&&item.interface===interfaceId);
    const dialog=modal('采集日志',`<p class="modal-tip">${escapeHtml(commodity.name)} · ${escapeHtml(source?.interfaceName||interfaceId)}。从本次更新开始记录，手动采集按来源记录，定时采集按接口批次记录。</p>
        <div class="collection-log-toolbar"><select aria-label="筛选采集结果" data-log-status>
        <option value="">全部结果</option><option value="success">成功</option><option value="warning">完成（有差异）</option><option value="failed">失败</option></select>
        <button type="button" class="btn" data-log-refresh>刷新</button></div>
        <div class="collection-log-list" aria-live="polite"></div>
        <div class="forecast-records-pager"><button type="button" class="btn" data-log-previous>上一页</button>
        <button type="button" class="btn" data-log-next>下一页</button></div>`);
    dialog.querySelector('.modal-box').classList.add('collection-log-dialog');
    const list=dialog.querySelector('.collection-log-list');
    const previous=dialog.querySelector('[data-log-previous]');
    const next=dialog.querySelector('[data-log-next]');
    const filter=dialog.querySelector('[data-log-status]');
    const refresh=dialog.querySelector('[data-log-refresh]');
    const cursors=[0];
    let nextBefore=null,request=0;
    async function load(){
        const current=++request;
        previous.disabled=next.disabled=refresh.disabled=true;
        list.textContent='正在读取采集日志…';
        try{
            const result=await api('collection-logs?'+new URLSearchParams({code:commodity.code,interface:interfaceId,status:filter.value,before:cursors.at(-1)}));
            if(current!==request||!dialog.isConnected)return;
            nextBefore=result.nextBefore;
            list.innerHTML=result.records.length?gridTable(['开始时间（北京时间）','触发方式','采集对象','结果','耗时','读取 / 匹配条数','新增行 / 更新字段','差异数','来源最新日期','说明'],collectionLogRows(result.records))
                :'<div class="empty">暂无符合条件的采集日志，下次手动或定时采集完成后会记录。</div>';
        }catch(error){
            if(current!==request)return;
            nextBefore=null;list.textContent=error.message;
        }finally{
            if(current===request){previous.disabled=cursors.length===1;next.disabled=nextBefore==null;refresh.disabled=false;}
        }
    }
    previous.onclick=()=>{cursors.pop();load();};
    next.onclick=()=>{cursors.push(nextBefore);load();};
    filter.onchange=refresh.onclick=()=>{cursors.splice(0,cursors.length,0);load();};
    load();
}

async function runSourceAction(button){
    const commodity=commodities[commodityIndex];
    if(button.dataset.sourceAction==='database-connections'){openDatabaseConnections();return;}
    if(button.dataset.sourceAction==='custom-new'){
        chooseCollectionType(commodity);return;
    }
    const sources=collectionSources.filter(item=>item.code===commodity.code&&(item.interface||item.id)===button.dataset.interface);
    if(!sources.length)throw new Error('采集接口不存在');
    if(button.dataset.sourceAction==='custom-edit'){
        const source=sources.find(source=>source.custom);
        if(source.config.kind==='database')openDatabaseTask(commodity,source);else openCustomInterface(commodity,source);
        return;
    }
    if(button.dataset.sourceAction==='custom-delete'){
        const source=sources.find(item=>item.custom);
        if(!source)throw new Error('只能删除自定义接口');
        modal('删除采集接口',`<p>删除「${escapeHtml(source.name)}」？</p><p class="modal-tip">将移除接口配置并停止其定时采集；已入库数据及采集日志保留。</p>`,async(_,mask)=>{
            const submit=mask.querySelector('[type="submit"]');submit.disabled=true;
            try{await save('custom_interface_delete',{id:source.id},commodity.code);delete collectionSelection[commodity.code];toast('接口已删除');}
            catch(error){toast(error.message);return false;}
            finally{submit.disabled=false;}
        },'确认删除');return;
    }
    if(button.dataset.sourceAction==='logs'){
        openCollectionLogs(commodity,button.dataset.interface);
        return;
    }
    if(button.dataset.sourceAction==='schedule'){
        configureSchedule(commodity,button.dataset.interface);
        return;
    }
    if(button.dataset.sourceAction==='differences'){
        const results=(commodity.collections||[]).filter(task=>task.lastResult?.conflicts&&sources.some(source=>source.id===task.source))
            .map(task=>({...task.lastResult,source:task.source}));
        showCollectionDifferences(results,sources,commodity.code);
        return;
    }
    if(button.dataset.sourceAction==='save-config'){
        const groups=sources.map(source=>{
            const task=commodity.collections?.find(item=>item.source===source.id);
            const selected=new Set(task?.fields||[]);
            const choices=Object.entries(source.fields).map(([code,label])=>`<label class="collection-field-choice"><input type="checkbox" name="collection-field" data-source="${escapeHtml(source.id)}" value="${escapeHtml(code)}" ${(selected.has(code)||(source.primary&&code==='close'))?'checked':''} ${source.primary&&code==='close'?'disabled':''}><span>${escapeHtml(label)}</span><small>${escapeHtml(code)}</small></label>`).join('');
            return `<div class="collection-field-group"><h4>${escapeHtml(source.name)} <small>${escapeHtml(source.symbol||'')}</small></h4><div class="collection-field-list">${choices}</div></div>`;
        }).join('');
        const name=sources[0].interfaceName||sources[0].name;
        modal('配置采集字段',`<p class="modal-tip">${escapeHtml(name)}</p>${groups}<p class="collection-test-result" role="status"></p>`,async (_,mask)=>{
            const submit=mask.querySelector('[type="submit"]');
            if(submit.disabled)return false;
            const selected=[...mask.querySelectorAll('input[name="collection-field"]:checked')];
            const configs=Object.fromEntries(sources.map(source=>[source.id,selected.filter(input=>input.dataset.source===source.id).map(input=>input.value)]));
            submit.disabled=true;
            try{
                await save('collection_interface',{interface:button.dataset.interface,sources:configs},commodity.code);
                toast('接口字段配置已保存');
            }catch(error){
                mask.querySelector('[role="status"]').textContent=error.message;
                submit.disabled=false;
                return false;
            }
        },'保存配置');
        return;
    }
    button.disabled=true;
    try{
        if(button.dataset.sourceAction==='test'){
            const tested=[];
            for(const source of sources){
                const r=await api('collection-test?'+new URLSearchParams({source:source.id,code:commodity.code}));
                tested.push(`${escapeHtml(source.name)}：${r.count} 条，最新${source.interface==='FRED_MACRO'?'估算可用日期':''} ${escapeHtml(r.latest)}`);
            }
            modal('接口测试结果',`<div class="detail-list">连接成功<br>${tested.join('<br>')}</div>`);
        } else if(button.dataset.sourceAction==='collect'){
            await collectConfiguredSources(commodity,sources);
        }
    }finally{button.disabled=false;}
}

const panel = document.createElement('section');
panel.className='card config inference-config';
panel.innerHTML=`<div class="forecast-records-heading"><h2>模型推理</h2><button type="button" class="btn" id="forecast-records">预测记录</button></div><form class="form-row" id="inference-form"><div class="field"><label for="inference-commodity">商品</label><select id="inference-commodity"></select></div><div class="field"><label for="inference-model">已启用模型</label><select id="inference-model" required></select></div><div class="field"><label for="inference-date">预测目标日期</label><div class="date-control"><input id="inference-date" type="text" inputmode="numeric" autocomplete="off" placeholder="YYYY-MM-DD" aria-haspopup="dialog" aria-controls="inference-calendar"><button type="button" id="inference-calendar-toggle" aria-label="选择预测目标日期" aria-expanded="false">▦</button><div id="inference-calendar" class="inference-calendar" role="dialog" aria-label="选择预测目标日期" hidden></div></div></div><div class="actions"><button class="btn primary" id="inference-run">运行推理</button></div></form><div id="inference-target" class="manage-caption"></div><div id="inference-output" class="hint" role="status"></div>`;
const legacyAnalysis=$('#analysis-form').closest('.config');
legacyAnalysis.before(panel);
const inferenceResult=document.createElement('section');
inferenceResult.className='card inference-result';
inferenceResult.id='inference-result';
inferenceResult.hidden=true;
panel.after(inferenceResult);
legacyAnalysis.hidden=true;
$('#results').hidden=true;
document.querySelector('.footnote')?.remove();
const scenario = document.createElement('section');
scenario.className='card config';
scenario.hidden=true;
scenario.innerHTML=`<h2>经营测算</h2><p class="manage-caption">比较采购价不变、上涨和下跌 5% 时的营收、成本与利润。金额以元计。</p><form class="form-row" id="business-form">${[['purchase','采购单价',10546],['quantity','采购量',5000],['sale','销售单价',12000],['sales','销售量',5000],['processing','单位加工费',15],['other','其他成本',1000000]].map(([id,label,value])=>field(label,id,'number',value)).join('')}<div class="actions"><button class="btn primary">计算情景</button></div></form><div id="business-output" role="status"></div>`;
$('#results').before(scenario);
function goalPanels(){const business=$('#goal').value==='business';panel.hidden=business;scenario.hidden=!business;}
$('#goal').addEventListener('change',goalPanels);
$('#reset').addEventListener('click',goalPanels);
$('#business-form').onsubmit=async event=>{
    event.preventDefault();
    const output=$('#business-output');
    try{
        const rows=await api('simulate?'+new URLSearchParams(new FormData(event.target)));
        output.innerHTML=gridTable(['采购价情景','营业收入','总成本','经营利润'],rows.map(r=>`<tr><td>${r.change===0?'不变':r.change>0?'上涨 5%':'下跌 5%'}</td><td>${fmt(r.revenue)}</td><td>${fmt(r.cost)}</td><td>${fmt(r.profit)}</td></tr>`));
    }catch(error){output.textContent=error.message;}
};
function updateInference() {
    const commoditySelector = $('#inference-commodity');
    const commodityBefore = commoditySelector.value;
    const available = commodities.filter(c=>c.enabled!==false&&registry.some(m=>m.enabled&&m.commodityCode===c.code));
    commoditySelector.innerHTML = available.length ? available.map(c=>`<option value="${escapeHtml(c.code)}">${escapeHtml(commodityDisplayName(c))}</option>`).join('') : '<option value="">暂无已启用模型</option>';
    if (available.some(c=>c.code===commodityBefore)) commoditySelector.value=commodityBefore;
    const selector = $('#inference-model');
    const previous = selector.value;
    const enabled = registry.filter(m=>m.enabled&&m.commodityCode===commoditySelector.value&&available.some(c=>c.code===m.commodityCode));
    selector.innerHTML = enabled.length ? enabled.map(m=>`<option value="${escapeHtml(m.id)}">${escapeHtml(m.commodity+' · '+m.name+' · '+m.version)}</option>`).join('') : '<option value="">请先在模型管理中启用模型</option>';
    if (enabled.some(m=>m.id===previous)) selector.value=previous;
    $('#inference-run').disabled = !enabled.length;
    updateInferenceTarget();
}
function inputStatusText(status){
    if(!status)return '';
    const lag=status.latestPriceDate&&status.sampleDate&&status.latestPriceDate>status.sampleDate;
    const warning=lag?`；最新行情缺少 ${status.missingFields.length} 个模型输入，本次沿用 ${status.sampleDate} 完整样本`:'';
    const schedule=status.automaticCollection?'':'；自动采集未开启';
    return `行情截至 ${status.latestPriceDate||'暂无'} · 可用样本 ${status.sampleDate||'暂无'}${warning}${schedule}`;
}
function updateInferenceTarget(){
    const model=registry.find(item=>item.id===$('#inference-model').value);
    const periodic=$('#inference-commodity').value==='H2SO4_98';
    const target=periodic?'指定日期的旬度监测价':'指定日期的收盘价';
    $('#inference-target').textContent=model
        ? `分析目标：${target}。${inputStatusText(model.inputStatus)}`
        : '';
}
updateInference();
function clearInferenceResult(){inferenceRequest++;inferenceResult.hidden=true;inferenceResult.innerHTML='';}
$('#inference-commodity').addEventListener('change',()=>{updateInference();$('#inference-date').value='';$('#inference-output').textContent='';clearInferenceResult();closeInferenceCalendar();});
$('#inference-model').addEventListener('change',()=>{updateInferenceTarget();clearInferenceResult();closeInferenceCalendar();});
$('#inference-date').addEventListener('change',()=>{
    $('#inference-output').textContent='';
    clearInferenceResult();
});

const inferenceCalendar=$('#inference-calendar');
const inferenceDate=$('#inference-date');
inferenceDate.value='2026-12-16';
const calendarToggle=$('#inference-calendar-toggle');
let calendarMonth='';
let calendarDates=[];
let calendarRequest=0;
function shiftMonth(month,offset){const [year,number]=month.split('-').map(Number);const next=new Date(Date.UTC(year,number-1+offset,1));return `${next.getUTCFullYear()}-${String(next.getUTCMonth()+1).padStart(2,'0')}`;}
function closeInferenceCalendar(){calendarRequest++;inferenceCalendar.hidden=true;calendarToggle.setAttribute('aria-expanded','false');}
function renderInferenceCalendar(){
    const dates=calendarDates;
    if(!dates.length){inferenceCalendar.innerHTML='<p class="calendar-empty">该商品暂无可选日期</p>';return;}
    const valid=new Set(dates),minMonth=dates[0].slice(0,7),maxMonth=dates.at(-1).slice(0,7);
    if(!calendarMonth||calendarMonth<minMonth||calendarMonth>maxMonth)calendarMonth=minMonth;
    const [year,month]=calendarMonth.split('-').map(Number);
    const firstDay=(new Date(Date.UTC(year,month-1,1)).getUTCDay()+6)%7;
    const monthDays=new Date(Date.UTC(year,month,0)).getUTCDate();
    const cells=Array.from({length:Math.ceil((firstDay+monthDays)/7)*7},(_,index)=>{
        const day=index-firstDay+1;
        if(day<1||day>monthDays)return '<span class="calendar-blank"></span>';
        const date=`${calendarMonth}-${String(day).padStart(2,'0')}`;
        return valid.has(date)?`<button type="button" class="calendar-day${date===inferenceDate.value?' selected':''}" data-calendar-date="${date}" aria-label="${date}">${day}</button>`:`<span class="calendar-day unavailable">${day}</span>`;
    }).join('');
    inferenceCalendar.innerHTML=`<div class="calendar-head"><button type="button" data-calendar-move="-1" aria-label="上个月" ${calendarMonth<=minMonth?'disabled':''}>‹</button><strong>${year}年${month}月</strong><button type="button" data-calendar-move="1" aria-label="下个月" ${calendarMonth>=maxMonth?'disabled':''}>›</button></div><div class="calendar-grid calendar-weekdays">${'一二三四五六日'.split('').map(day=>`<span>${day}</span>`).join('')}</div><div class="calendar-grid calendar-days">${cells}</div><div class="calendar-footer"><button type="button" data-calendar-default="1">使用最近目标日期</button><span>按最新完整样本推算</span></div>`;
}
calendarToggle.addEventListener('click',async ()=>{
    if(!inferenceCalendar.hidden){closeInferenceCalendar();return;}
    const model=$('#inference-model').value;
    if(!model){toast('请先选择已启用的模型');return;}
    const request=++calendarRequest;
    calendarMonth=inferenceDate.value.slice(0,7);
    inferenceCalendar.hidden=false;
    calendarToggle.setAttribute('aria-expanded','true');
    inferenceCalendar.innerHTML='<p class="calendar-empty">正在读取日期…</p>';
    try{
        const {dates}=await api('forecast-targets?'+new URLSearchParams({model}));
        if(request!==calendarRequest)return;
        calendarDates=dates;
        renderInferenceCalendar();
    }catch(error){
        if(request===calendarRequest)inferenceCalendar.querySelector('.calendar-empty').textContent=error.message;
    }
});
inferenceCalendar.addEventListener('click',event=>{
    const button=event.target.closest('button');if(!button)return;
    if(button.dataset.calendarMove){calendarMonth=shiftMonth(calendarMonth,Number(button.dataset.calendarMove));renderInferenceCalendar();return;}
    if(button.dataset.calendarDefault){inferenceDate.value=calendarDates[0];inferenceDate.dispatchEvent(new Event('change'));closeInferenceCalendar();return;}
    if(button.dataset.calendarDate){inferenceDate.value=button.dataset.calendarDate;inferenceDate.dispatchEvent(new Event('change'));closeInferenceCalendar();}
});
document.addEventListener('pointerdown',event=>{if(!event.target.closest('.date-control'))closeInferenceCalendar();});
document.addEventListener('keydown',event=>{if(event.key==='Escape')closeInferenceCalendar();});


let inferenceRequest=0;

function inferenceChart(points,unit){
    const W=960,H=320,L=78,R=54,T=24,B=52;
    const hasScenario=points.some(point=>point.projected&&Number.isFinite(point.scenario));
    const displayValue=point=>hasScenario?point.scenario:point.forecast;
    const values=points.flatMap(point=>[point.actual,point.projected?displayValue(point):point.forecast]).filter(Number.isFinite);
    const low=Math.min(...values),high=Math.max(...values);
    const pad=Math.max((high-low)*0.12,Math.abs(high)*0.003,1);
    const min=low-pad,max=high+pad;
    const x=i=>L+i*(W-L-R)/(points.length-1);
    const y=value=>H-B-(value-min)*(H-T-B)/(max-min);
    function trace(valueAt){
        let penDown=false;
        return points.map((point,i)=>{
            const value=valueAt(point,i);
            if(!Number.isFinite(value)){penDown=false;return '';}
            const command=penDown?'L':'M';
            penDown=true;
            return `${command}${x(i).toFixed(1)} ${y(value).toFixed(1)}`;
        }).join(' ');
    }
    const grid=Array.from({length:5},(_,i)=>{
        const value=min+(max-min)*i/4,gy=y(value);
        return `<line x1="${L}" x2="${W-R}" y1="${gy}" y2="${gy}" stroke="#e9eef5" stroke-dasharray="4 5"/><text x="${L-10}" y="${gy+5}" text-anchor="end" fill="#8495a9" font-size="13">${fmt(value,0)}</text>`;
    }).join('');
    const forecastStart=points.findIndex(point=>point.projected);
    const sampleIndex=forecastStart-1;
    const sample=points[sampleIndex];
    const divider=x(sampleIndex);
    const tickCount=Math.min(6,points.length);
    const ticks=Array.from({length:tickCount},(_,i)=>{
        const index=Math.round(i*(points.length-1)/(tickCount-1));
        return `<text x="${x(index)}" y="${H-18}" text-anchor="middle" fill="#687e95" font-size="12">${points[index].date}</text>`;
    }).join('');
    const valueText=value=>Number.isFinite(value)?fmt(value):'—';
    const last=points.at(-1);
    const projectedDots=points.map((point,i)=>point.projected&&Number.isFinite(displayValue(point))
        ? `<circle data-forecast-point cx="${x(i)}" cy="${y(displayValue(point))}" r="${i===points.length-1?4.5:2.5}" fill="#d68035"/>`
        : '').join('');
    const hover=points.map((point,i)=>{
        const width=(W-L-R)/(points.length-1);
        return `<rect x="${x(i)-width/2}" y="${T}" width="${width}" height="${H-T-B}" fill="transparent"><title>${point.date}${point.estimatedDate?'（预计）':''}｜实际 ${valueText(point.actual)}｜模型预测 ${valueText(point.forecast)}${hasScenario?'｜历史情景 '+valueText(point.scenario):''}</title></rect>`;
    }).join('');
    return `<div class="inference-legend"><span><i class="observed"></i>实际价格</span><span><i class="historical-forecast"></i>历史回算</span><span><i class="forecast"></i>${hasScenario?'历史相似情景':'本次预测'}</span></div>
    <div class="inference-chart-scroll"><svg class="inference-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${points[0].date} 至 ${last.date} 的实际和预测价格">
      <rect data-forecast-window x="${divider}" y="${T}" width="${W-R-divider}" height="${H-T-B}" fill="#fff7ed"/>
      ${grid}<line x1="${L}" x2="${W-R}" y1="${H-B}" y2="${H-B}" stroke="#c9d5e3"/>
      <line x1="${divider}" x2="${divider}" y1="${T}" y2="${H-B}" stroke="#ae7337" stroke-dasharray="3 4"/>
      <text x="${divider-6}" y="${T-7}" text-anchor="end" fill="#8c5d31" font-size="12">样本日 ${sample.date}</text>
      <path data-series="actual" d="${trace(point=>point.actual)}" fill="none" stroke="#409eff" stroke-width="3" stroke-linejoin="round"/>
      <path data-series="historical-forecast" d="${trace(point=>point.projected?null:point.forecast)}" fill="none" stroke="#a96e42" stroke-width="2" stroke-dasharray="3 4" stroke-linejoin="round"/>
      <path data-series="${hasScenario?'historical-scenario':'forecast'}" d="${trace((point,i)=>i===sampleIndex?point.actual:point.projected?displayValue(point):null)}" fill="none" stroke="#d68035" stroke-width="2.5" stroke-dasharray="6 4" stroke-linejoin="round"/>
      <circle cx="${divider}" cy="${y(sample.actual)}" r="4" fill="#409eff"/>
      ${projectedDots}${ticks}${hover}
    </svg></div>
    <details class="forecast-date-details"><summary>查看各日期价格</summary>
      ${gridTable(['目标日期','实际价格','模型预测'],points.map(point=>`<tr><td>${point.date}${point.estimatedDate?'（预计）':''}</td><td>${valueText(point.actual)}</td><td>${valueText(point.forecast)}</td></tr>`))}
    </details>`;
}

function forecastAnalysis(result,periodic){
    const recent=result.points.filter(point=>!point.projected&&Number.isFinite(point.actual)).slice(-5);
    const direction=change=>Math.abs(change)<0.005?0:Math.sign(change);
    const movement=change=>direction(change)>0?'上涨':direction(change)<0?'下跌':'持平';
    const predictedChange=result.value-result.close;
    const predictedDirection=direction(predictedChange);
    let trend='近期价格样本不足，暂无法比较走势。';
    let context='';
    if(recent.length>1){
        const start=recent[0].actual;
        const recentChange=recent.at(-1).actual-start;
        const recentDirection=direction(recentChange);
        trend=`最近 ${recent.length} 个${periodic?'统计旬':'交易日'}，价格较区间起点${movement(recentChange)}`;
        if(recentDirection&&start>0)trend+=` ${fmt(100*Math.abs(recentChange)/start)}%`;
        trend+='。';
        if(predictedDirection&&recentDirection){
            context=predictedDirection===recentDirection
                ?'预测方向与近期净变化一致。'
                :'预测方向与近期净变化相反，后续行情可用于验证这一判断。';
        }
    }
    let outlook=`模型预计目标日期价格较样本${periodic?'旬':'日'}${movement(predictedChange)}。${context}`;
    const actual=result.points.at(-1).actual;
    if(Number.isFinite(actual)){
        const actualChange=actual-result.close;
        const error=result.value-actual;
        const comparison=predictedDirection===direction(actualChange)?'预测与实际方向一致':'预测与实际方向不同';
        const deviation=direction(error)?`，预测价${error>0?'高于':'低于'}实际价 ${fmt(Math.abs(error))} ${result.unit}`:'，预测价与实际价一致';
        outlook+=`目标日期实际价格${movement(actualChange)}，${comparison}${deviation}。`;
    }
    return `<p><strong>近期走势</strong>　${escapeHtml(trend)}</p><p><strong>预测解读</strong>　${escapeHtml(outlook)}</p>`;
}

function openAnalysisConfig(config){
    modal('大模型配置',`
      <div class="field"><label for="analysis-url">接口地址</label>
        <input id="analysis-url" type="url" name="url" required maxlength="500"
          placeholder="https://你的服务地址/v1" value="${escapeHtml(config.url)}"></div>
      <div class="field"><label for="analysis-model">模型名称</label>
        <input id="analysis-model" name="model" required maxlength="200" value="${escapeHtml(config.model)}"></div>
      <div class="field"><label for="analysis-key">API Key</label>
        <input id="analysis-key" type="password" name="key" maxlength="1500" autocomplete="new-password"
          placeholder="${config.hasKey?'同一接口留空可沿用已保存密钥':'按服务要求填写'}"></div>
      ${config.hasKey?'<label class="collection-schedule-toggle"><input type="checkbox" name="clearKey"> 清除已保存的密钥</label>':''}
      <p class="modal-tip">支持 Chat Completions 兼容接口。点击生成时，当前图表的价格数据会发送至该接口。</p>
      <p class="collection-test-result" role="status"></p>`,async (form,mask)=>{
        const submit=mask.querySelector('[type="submit"]');
        if(submit.disabled)return false;
        submit.disabled=true;
        try{
            await api('analysis-config',{url:form.get('url'),model:form.get('model'),
                key:form.get('key'),clearKey:form.has('clearKey')});
            toast('大模型配置已保存');
        }catch(error){
            mask.querySelector('[role="status"]').textContent=error.message;
            return false;
        }finally{submit.disabled=false;}
    },'保存配置');
}

function bindAnalysisActions(result,commodity,model,period){
    const configButton=inferenceResult.querySelector('#analysis-config');
    const generateButton=inferenceResult.querySelector('#analysis-generate');
    const status=inferenceResult.querySelector('#llm-analysis-status');
    const output=inferenceResult.querySelector('#llm-analysis-output');
    configButton.onclick=async ()=>{
        configButton.disabled=true;
        try{
            const config=await api('analysis-config');
            if(configButton.isConnected)openAnalysisConfig(config);
        }catch(error){status.textContent=error.message;}
        finally{configButton.disabled=false;}
    };
    generateButton.onclick=async ()=>{
        generateButton.disabled=true;
        status.textContent='正在生成分析…';
        try{
            const config=await api('analysis-config');
            if(!generateButton.isConnected)return;
            if(!config.configured){
                status.textContent='';
                openAnalysisConfig(config);
                return;
            }
            const response=await api('llm-analysis',{
                commodity:commodityDisplayName(commodity), forecastModel:model.name,
                unit:result.unit,period,points:result.points
            });
            if(!generateButton.isConnected)return;
            output.querySelector('strong').textContent='大模型解读 · '+response.model;
            output.querySelector('div').textContent=response.text;
            output.hidden=false;
            status.textContent='';
        }catch(error){if(generateButton.isConnected)status.textContent=error.message;}
        finally{generateButton.disabled=false;}
    };
}

function showInferenceResult(result,commodity,model){
    const periodic=commodity.code==='H2SO4_98';
    const label=periodic?'旬度监测价':'收盘价';
    const timeUnit=periodic?'统计旬':'交易日';
    const change=result.value-result.close;
    const percentage=result.close?100*change/result.close:0;
    const sign=change>0?'+':change<0?'−':'';
    const forecastPoints=result.points.filter(point=>point.projected);
    const forecastCount=forecastPoints.length;
    const multiDay=forecastCount>1;
    const inputNote=inputStatusText(result.inputStatus);
    const scenarioNote=result.scenario?`橙线取自 ${result.scenario.sourceStart} 至 ${result.scenario.sourceEnd} 的真实历史涨跌，并按近期波动幅度调整，展示一种可能路径，不代表逐日预测。上方目标价为模型预测。`:'';
    const matched=forecastPoints.filter(point=>Number.isFinite(point.actual)&&Number.isFinite(point.forecast));
    const meanError=matched.length?matched.reduce((sum,point)=>sum+Math.abs(point.forecast-point.actual),0)/matched.length:null;
    const errorCard=meanError===null?'':`<div><span>${multiDay?'本次平均绝对误差':'本次绝对误差'}</span>
        <strong>${fmt(meanError)}</strong><small>${escapeHtml(result.unit)} · ${multiDay
          ? `已对比 ${matched.length} / ${forecastCount} 个${timeUnit}`
          : `实际${label} ${fmt(matched[0].actual)}`}</small></div>`;
    const method=multiDay?`本次滚动预测覆盖 ${forecastCount} 个${timeUnit}。每期用前一期预测价更新可计算的指标后继续推算，外部因子沿用样本期数值。`:'';
    const dateNote=result.estimatedDate?(periodic?'未来日期按统计旬末估算。':'未来日期按工作日推算，未扣除交易所休市日。'):'';
    inferenceResult.innerHTML=`<div class="inference-result-head"><div><h2>分析结果</h2><p>${escapeHtml(commodityDisplayName(commodity))} · ${escapeHtml(model.name)} · 样本 ${result.date}</p>${inputNote?`<p data-input-status>${escapeHtml(inputNote)}</p>`:''}</div></div>
    <div class="inference-metrics${errorCard?' with-error':''}"><div><span>样本日${label}</span><strong>${fmt(result.close)}</strong><small>${escapeHtml(result.unit)}</small></div>
    <div><span>${result.scenario?'模型目标日期预测':'目标日期预测'}${label}</span><strong>${fmt(result.value)}</strong><small>${escapeHtml(result.unit)} · ${result.targetDate}${result.estimatedDate?'（预计）':''}</small></div>
    <div><span>${multiDay?'区间末变化':'预测变化'}</span><strong class="${change>0?'up':change<0?'down':''}">${sign}${fmt(Math.abs(change))}</strong><small>${sign}${fmt(Math.abs(percentage))}%</small></div>
    ${errorCard}</div>
    <div class="inference-chart-heading"><h3${scenarioNote?` title="${escapeHtml(scenarioNote)}"`:''}>${multiDay?`实际价格与后续 ${forecastCount} 个${timeUnit}${result.scenario?'预测 / 波动情景':'预测'}`:'实际价格与预测对比'}</h3><div class="forecast-chart-tools"><span>单位：${escapeHtml(result.unit)}</span></div></div>
    ${inferenceChart(result.points,result.unit)}
    <div class="inference-summary"><div class="inference-analysis-heading"><h3>结果分析</h3>
    <div class="inference-analysis-actions"><button type="button" class="btn" id="analysis-config">模型配置</button>
    <button type="button" class="btn primary" id="analysis-generate">生成大模型分析</button></div></div>
    ${forecastAnalysis(result,periodic)}
    <p id="llm-analysis-status" class="inference-caution" role="status"></p>
    <section id="llm-analysis-output" class="llm-analysis-output" hidden><strong></strong><div></div></section>
    ${method||dateNote?`<p class="inference-caution">${method}${dateNote}</p>`:''}</div>`;
    inferenceResult.hidden=false;
    bindAnalysisActions(result,commodity,model,'target');
}

async function runInferenceForecast(commodity,model,day){
    const request=++inferenceRequest;
    const output=$('#inference-output');
    output.textContent='计算中…';
    try{
        const result=await api('predict',{model:model.id,target:day,period:'target'});
        if(request!==inferenceRequest)return;
        if(!day)inferenceDate.value=result.targetDate;
        showInferenceResult(result,commodity,model);
        output.textContent=`分析已完成 · 样本日期 ${result.date} · 目标日期 ${result.targetDate}`+
            (result.trainingCutoff?` · ${commodity.code==='H2SO4_98'?'训练报告发布截至':'训练标签截至'} ${result.trainingCutoff}`:'');
    }catch(error){
        if(request===inferenceRequest)output.textContent=error.message;
    }
}

$('#forecast-records').onclick=()=>{
    const code=$('#inference-commodity').value;
    if(!code){toast('请先选择商品');return;}
    const dialog=modal('预测记录',`<p class="modal-tip">按目标日期自动匹配入库收盘价，绝对误差为预测价与实际价之差的绝对值。历史试算同样展示误差；未收盘或尚无行情时暂不计算。</p>
        <div class="forecast-records-list" aria-live="polite"></div>
        <div class="forecast-records-pager"><button type="button" class="btn" data-previous>上一页</button>
        <button type="button" class="btn" data-next>下一页</button></div>`);
    dialog.querySelector('.modal-box').classList.add('forecast-records-dialog');
    const list=dialog.querySelector('.forecast-records-list');
    const previous=dialog.querySelector('[data-previous]');
    const next=dialog.querySelector('[data-next]');
    const cursors=[0];
    let nextBefore=null;
    const periods={day:'日',week:'周',month:'月',period:'旬',target:'指定日期'};
    async function load(){
        previous.disabled=next.disabled=true;
        list.textContent='正在读取预测记录…';
        try{
            const reply=await api('forecast-records?'+new URLSearchParams({code,before:cursors.at(-1)}));
            nextBefore=reply.nextBefore;
            if(!reply.records.length){
                list.innerHTML='<div class="empty">暂无预测记录。运行一次推理即可保存。</div>';
                return;
            }
            const price=(value,unit)=>value==null?'—':`${fmt(value)} ${escapeHtml(unit)}`;
            const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
            const missingActual=row=>row.target_date>=today?'待收盘':'待行情';
            list.innerHTML=gridTable(['运行时间（北京时间）','模型与版本','样本日期','周期','目标日期','预测价','实际价','绝对误差','状态'],
                reply.records.map(row=>`<tr>
                    <td>${escapeHtml(row.issued_at.slice(0,19).replace('T',' '))}</td>
                    <td>${escapeHtml(row.model_name)} · ${escapeHtml(row.model_version)}</td>
                    <td>${escapeHtml(row.sample_date)}</td><td>${periods[row.period]}</td>
                    <td>${escapeHtml(row.target_date)}${row.estimated_date&&row.actual==null?'（预计）':''}</td>
                    <td>${price(row.forecast,row.unit)}</td><td>${row.actual==null?missingActual(row):price(row.actual,row.unit)}</td>
                    <td>${row.actual==null?'暂不可计算':price(row.absolute_error,row.unit)}</td>
                    <td>${row.historical?'历史试算':row.actual==null?'待对账':'已对账'}</td></tr>`));
        }catch(error){
            nextBefore=null;
            list.textContent=error.message;
        }finally{
            previous.disabled=cursors.length===1;
            next.disabled=nextBefore==null;
        }
    }
    previous.onclick=()=>{cursors.pop();load();};
    next.onclick=()=>{cursors.push(nextBefore);load();};
    load();
};

$('#inference-form').onsubmit=event=>{
    event.preventDefault();
    clearInferenceResult();
    const output=$('#inference-output');
    const day=inferenceDate.value.trim().replaceAll('/','-');
    if(day&&!/^\d{4}-\d{2}-\d{2}$/.test(day)){output.textContent='日期格式请使用 YYYY-MM-DD';return;}
    inferenceDate.value=day;
    closeInferenceCalendar();
    const commodity=commodities.find(c=>c.code===$('#inference-commodity').value);
    const model=registry.find(m=>m.id===$('#inference-model').value);
    if(!commodity||!model){output.textContent='请先选择商品和模型';return;}
    runInferenceForecast(commodity,model,day);
};


async function runAction(button) {
    const c=button.dataset.commodityCode?commodities.find(commodity=>commodity.code===button.dataset.commodityCode):commodities[commodityIndex], id=button.dataset.manage, index=Number(button.dataset.index);
    const confirm = (title,body,submit,label) => modal(title,body,async (form,mask)=>{
        const control=mask.querySelector('[type=submit]');
        control.disabled=true;
        try { await submit(form); toast('操作成功'); }
        catch (error) { toast(error.message); return false; }
        finally { control.disabled=false; }
    },label);
    const data = form => Object.fromEntries(form);
    if(id==='commodity-list'){commodityView='list';commodityPage();return;}
    if(id==='commodity-data'){
        commodityIndex=commodities.findIndex(commodity=>commodity.code===c.code);
        commodityView='details';commodityTab='data';commodityPageNumber=1;commodityPage();return;
    }
    if (id==='commodity') confirm('新增商品',field('商品名称','name')+field('商品代码','code')+field('价格单位','unit')+'<p class="modal-tip">例如元/吨、元/千克。商品代码创建后不可修改。</p>',async f=>{
        await save('commodity',data(f));commodityIndex=commodities.length-1;commodityView='list';commoditySearch='';commodityStatus='all';
    });
    if(id==='commodity-edit'){
        const locked=c.rows.length>0||registry.some(model=>model.commodityCode===c.code);
        confirm('编辑商品',field('商品名称','name','text',c.name)+field('商品代码','code','text',c.code).replace(' required',' readonly')
            +field('价格单位','unit','text',c.unit).replace(' required',locked?' readonly':' required')
            +'<p class="modal-tip">商品代码固定；已有行情或模型时，价格单位不可直接修改。</p>',form=>save('commodity_edit',data(form),c.code));
    }
    if(id==='commodity-toggle'){
        const enabled=c.enabled===false;
        confirm(enabled?'启用商品':'停用商品',`<p>${enabled?'启用':'停用'}「${escapeHtml(c.name)}」？</p><p class="modal-tip">${enabled?'启用后可继续预测，已配置的采集任务恢复运行。':'保留行情、模型和预测记录，暂停该商品的预测及自动采集。'}</p>`,()=>save('commodity_toggle',{enabled},c.code),enabled?'确认启用':'确认停用');
    }
    if(id==='commodity-delete'){
        confirm('删除商品',`<p>确认删除「${escapeHtml(c.name)}」（${escapeHtml(c.code)}）？</p><p class="modal-tip">仅允许删除没有行情、关联模型或预测记录的商品。</p>`,async()=>{
            await save('commodity_delete',{},c.code);commodityView='list';
        },'确认删除');
    }
    if (id==='factor') confirm('新增影响因子',field('字段名称','name')+field('字段标识','code')+selectField('数据类型','type',['数值','文本'])+field('单位','unit','text','—')+field('来源','source','text','手动维护'),f=>save('factor',data(f)));
    if (id==='entry') {
        const inputs=c.factors.filter(f=>f.code!=='X_白银收盘价').map(f=>field(f.name,f.code,f.type==='数值'?'number':'text').replace(' required','')).join('');
        confirm('手动录入',field(commodityDateLabel(c),'date','date')+field(commodityPriceLabel(c),'close','number')+inputs,f=>save('rows',{rows:[data(f)]}));
    }
    if (id==='import') {
        let rows=[];
        const dialog=confirm('导入商品数据','<p class="modal-tip">上传 UTF-8 CSV。必填列为 date、close，其他列使用因子的字段标识。同日期可补齐已有记录的空字段。</p><input type="file" name="file" accept=".csv" required><p class="import-info" role="status"></p>',()=>{
            if(!rows.length) throw new Error('请先选择有效的 CSV 文件');
            return save('rows',{rows});
        },'确认导入');
        dialog.querySelector('input').onchange=async e=>{
            rows=[];
            const status=dialog.querySelector('.import-info');
            try {
                const file=e.target.files[0];
                if(!file || file.size>2e6) throw new Error('请选择 2 MB 以内的 CSV');
                const records=parseCSV((await file.text()).replace(/^\uFEFF/,''));
                const keys=records.shift()?.map(x=>x.trim())||[];
                if(!keys.includes('date')||!keys.includes('close')||new Set(keys).size!==keys.length||records.some(r=>r.length!==keys.length)) throw new Error('CSV 表头或列数无效');
                rows=records.map(r=>Object.fromEntries(keys.map((k,i)=>[k,r[i].trim()])));
                status.textContent=`读取 ${rows.length} 条。首条：${rows[0]?.date||'—'}，收盘价 ${rows[0]?.close||'—'}。`;
            } catch(error) {status.textContent=error.message;}
        };
    }
    if (id==='collection') confirm('配置采集来源','<p>新浪财经 · 白银 AG0 日线</p><p class="modal-tip">手动触发。保存后在采集页点击“开始采集”。</p>',()=>save('collection'));
    if (id==='collect') {
        button.disabled=true;
        try{const result=await save('collect');commodityPage();toast(`采集完成，新增 ${result.added} 条`);}
        catch(error){toast(error.message);}
        finally{button.disabled=false;}
    }
    if (id==='algorithm') {
        const a=algorithms[index];
        modal(a[0],algorithmIntroduction(a)).querySelector('.modal-box').classList.add('algorithm-modal');
    }
    if (id==='detail') {
        const m=registry[index];
        const score=modelScore(m);
        const target=m.commodityCode==='H2SO4_98'?'下一旬监测价':'下一交易日收盘价';
        modal('模型详情',`<div class="detail-list">${escapeHtml(m.name)} · ${escapeHtml(m.version)}<br>
            适用商品：${escapeHtml(m.commodity)}<br>
            回测目标：${target}<br>
            平均绝对误差（MAE）：${escapeHtml(modelPriceError(m))}<br>
            ${score?`回测目标日期：${escapeHtml(score.start)} 至 ${escapeHtml(score.end)}<br>`:''}
            ${Number.isFinite(score?.baselineMAE)?`同期价格不变基线 MAE：${fmt(score.baselineMAE)} ${escapeHtml(commodities.find(c=>c.code===m.commodityCode)?.unit||'')}<br>回测样本：${score.samples} 期<br>`:''}
            训练标签截止：${escapeHtml(m.trainingCutoff||'未登记')}<br>
            输入字段：${m.features.map(escapeHtml).join('、')}</div>
            ${score?'<p class="modal-tip">平均绝对误差越低，预测价格越接近实际。比较时请选同一商品、同一回测区间和目标。</p>':''}`);
    }
    if (id==='toggle') {await save('toggle',{id:registry[index].id});modelPage();toast('模型调用状态已更新');}
    if (id==='register') confirm('导入已训练模型',field('模型名称','name')+selectField('适用商品','commodity',commodities.map(c=>c.code))+field('版本','version','text','v1.0')+'<label for="model-artifact">线性模型 JSON 文件</label><input id="model-artifact" type="file" name="artifact" accept=".json" required><p class="modal-tip">文件包含 kind（linear 或 ridge）、features、weights、intercept。登记后可启用推理。</p>',async f=>{
        const file=f.get('artifact');
        if(file.size>100000)throw new Error('模型 JSON 请控制在 100 KB 以内');
        await save('register',{name:f.get('name'),version:f.get('version'),file:file.name,artifact:JSON.parse(await file.text())},f.get('commodity'));
    });
}

document.addEventListener('click',async e=>{
    const sourceButton=e.target.closest('[data-source-action]');
    if(sourceButton){try{await runSourceAction(sourceButton);}catch(error){toast(error.message);}return;}
    const pageButton=e.target.closest('[data-page-step]');
    if(pageButton){
        if(pageButton.disabled)return;
        const step=pageButton.dataset.pageStep;
        commodityPageNumber+=Number(step);
        commodityPage();
        const nextButton=management.querySelector(`[data-page-step="${step}"]`);
        (nextButton.disabled ? $('#commodity-page-status') : nextButton).focus();
        return;
    }
    const nav=e.target.closest('[data-nav]');
    const workspaceTab=e.target.closest('[data-workspace-tab]');
    const tab=e.target.closest('[data-ctab]');
    const modelTabButton=e.target.closest('[data-mtab]');
    const modelFilter=e.target.closest('[data-model-filter]');
    const button=e.target.closest('[data-manage]');
    try {
        if(workspaceTab){
            const page=workspaceTab.dataset.workspaceTab;
            navigate(page);
            document.querySelector(`[data-workspace-tab="${page}"]`)?.focus();
            return;
        }
        if(nav){if(nav.dataset.nav==='commodities')commodityView='list';navigate(nav.dataset.nav);}
        if(tab){commodityTab=tab.dataset.ctab;commodityPage();}
        if(modelTabButton){modelTab=modelTabButton.dataset.mtab;modelPage();management.querySelector(`[data-mtab="${modelTab}"]`).focus();}
        if(modelFilter){
            if(modelTab==='algorithms')algorithmCategory=modelFilter.dataset.modelFilter;
            else trainedCategory=modelFilter.dataset.modelFilter;
            modelPage();
            management.querySelector(`[data-model-filter="${modelFilter.dataset.modelFilter}"]`).focus();
        }
        if(button) await runAction(button);
    } catch(error){toast(error.message);}
});
management.addEventListener('change',e=>{
    if(e.target.id==='commodity-status'){
        commodityStatus=e.target.value;commodityListPage();return;
    }
    if(e.target.id==='commodity-picker'){
        commodityIndex=Number(e.target.value);
        commodityPageNumber=1;
        commodityPage();
    } else if(e.target.id==='collection-source'){
        collectionSelection[commodities[commodityIndex].code]=e.target.value;
        commodityPage();
        management.querySelector('#collection-source')?.focus();
    } else if(e.target.id==='commodity-row-limit'){
        commodityRowLimit=Number(e.target.value);
        commodityPageNumber=1;
        commodityPage();
        $('#commodity-row-limit').focus();
    }
});
management.addEventListener('input',event=>{
    if(event.target.id!=='commodity-search')return;
    commoditySearch=event.target.value;
    const rows=commodityListRows();
    management.querySelector('.commodity-list-card tbody').innerHTML=rows;
    const table=management.querySelector('.commodity-list-card .manage-table');
    table.querySelector('.empty')?.remove();
    if(!rows)table.insertAdjacentHTML('beforeend','<div class="empty">没有匹配的商品</div>');
});
api('state').then(result=>{sync(result);if(managementPage!=='analysis')renderManagement();}).catch(error=>toast(error.message));
