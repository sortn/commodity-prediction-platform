function chooseCollectionType(commodity){
    const dialog=modal('选择采集来源',`<div class="database-source-choice"><button type="button" class="btn" data-choose-http>HTTP 接口</button><button type="button" class="btn" data-choose-database>数据库采集</button></div><p class="modal-tip">HTTP 接口配置请求和返回路径；数据库采集复用已保存连接并读取表或视图，两者共用字段映射、校验、定时任务和日志。</p>`);
    dialog.querySelector('[data-choose-http]').onclick=()=>{dialog.querySelector('[data-close]').click();openCustomInterface(commodity);};
    dialog.querySelector('[data-choose-database]').onclick=()=>{dialog.querySelector('[data-close]').click();openDatabaseTask(commodity);};
}

function openDatabaseConnections(onChanged=()=>{}){
    const dialog=modal('数据库连接',`<p class="modal-tip">连接可在多个商品的采集任务中复用。请使用只读账号，密码保存后不回显。修改连接会暂停相关定时任务并重置增量水位，确认后重新开启。</p><div class="manage-toolbar"><h3>已保存连接</h3><button type="button" class="btn primary" data-db-new>新增连接</button></div><div data-db-list></div><p class="modal-tip" role="status" data-db-status></p>`);
    dialog.querySelector('.modal-box').classList.add('database-connections-dialog');
    const list=dialog.querySelector('[data-db-list]');
    const status=dialog.querySelector('[data-db-status]');
    function render(){
        const entries=Object.entries(databaseConnections);
        list.innerHTML=entries.length?gridTable(['连接名称','类型','服务器 / 数据库','账号','操作'],entries.map(([id,value])=>`<tr><td>${escapeHtml(value.name)}</td><td>${escapeHtml(databaseEngines.find(engine=>engine.id===value.engine)?.name||value.engine)}</td><td>${escapeHtml(value.host)}:${value.port}<br>${escapeHtml(value.database)}</td><td>${escapeHtml(value.username)}</td><td><div class="actions"><button type="button" class="btn" data-db-edit="${id}">编辑</button><button type="button" class="btn" data-db-check="${id}">测试连接</button><button type="button" class="btn" data-db-delete="${id}">删除</button></div></td></tr>`)):'<div class="empty">暂无数据库连接，请先新增。</div>';
    }
    const changed=()=>{render();onChanged();};
    dialog.querySelector('[data-db-new]').onclick=()=>openDatabaseConnectionEditor(null,changed);
    list.addEventListener('click',async event=>{
        const edit=event.target.closest('[data-db-edit]');
        if(edit){openDatabaseConnectionEditor(edit.dataset.dbEdit,changed);return;}
        const check=event.target.closest('[data-db-check]');
        if(check){
            check.disabled=true;status.textContent='正在测试连接…';
            try{const result=await api('database-test',{id:check.dataset.dbCheck,version:revision});status.textContent=result.engine+' 连接成功';}
            catch(error){status.textContent=error.message;}finally{check.disabled=false;}
        }
        const remove=event.target.closest('[data-db-delete]');
        if(remove){
            const id=remove.dataset.dbDelete;
            modal('删除数据库连接',`<p>确认移除「${escapeHtml(databaseConnections[id].name)}」？</p><p class="modal-tip">正在被采集任务引用的连接不能删除。</p>`,async(_,mask)=>{
                const submit=mask.querySelector('[type="submit"]');submit.disabled=true;
                try{await save('database_connection_delete',{id});changed();}
                catch(error){toast(error.message);return false;}finally{submit.disabled=false;}
            },'确认删除');
        }
    });
    render();
}

function openDatabaseConnectionEditor(id,onSaved=()=>{}){
    const saved=databaseConnections[id];
    const value=saved||{name:'',engine:'mysql',host:'',port:3306,database:'',username:'',tls:false};
    const input=(label,name,type='text')=>`<div class="field"><label for="connection-${name}">${label}</label><input id="connection-${name}" name="${name}" type="${type}" value="${escapeHtml(value[name])}" required></div>`;
    const body=`<div class="custom-interface-grid">${input('连接名称','name')}<div class="field"><label for="connection-engine">数据库类型</label><select id="connection-engine" name="engine">${databaseEngines.map(engine=>`<option value="${engine.id}" ${engine.id===value.engine?'selected':''} ${engine.available?'':'disabled'}>${escapeHtml(engine.name)}${engine.available?'':'（驱动未安装）'}</option>`).join('')}</select></div>${input('数据库主机（IP 或主机名）','host')}${input('端口','port','number')}${input('数据库名','database')}${input('只读账号','username')}<div class="field"><label for="connection-password">密码${saved?.hasPassword?'（留空沿用）':''}</label><input id="connection-password" name="password" type="password" autocomplete="new-password"><label class="custom-clear-secret"><input type="checkbox" name="clearPassword">清除已保存密码</label></div><div class="field"><label class="custom-clear-secret"><input type="checkbox" name="tls" ${value.tls?'checked':''}>要求加密连接（TLS）</label></div></div><p class="modal-tip">变更主机、账号、库名、类型或加密设置后，需要重新填写密码。查询通过表/视图和参数生成，不提供任意 SQL 执行。</p><div class="custom-preview-actions"><button type="button" class="btn" data-db-test-draft>测试连接</button><span role="status" data-db-editor-status></span></div>`;
    const dialog=modal(saved?'编辑数据库连接':'新增数据库连接',body,async(form,mask)=>{
        const button=mask.querySelector('[type="submit"]');button.disabled=true;
        try{await save('database_connection',{id,config:read(form)});onSaved();toast('数据库连接已保存');}
        catch(error){status.textContent=error.message;return false;}finally{button.disabled=false;}
    },'保存连接');
    dialog.querySelector('.modal-box').classList.add('database-connection-editor');
    const status=dialog.querySelector('[data-db-editor-status]');
    function read(form){
        const password=form.get('password');
        return {name:form.get('name').trim(),engine:form.get('engine'),host:form.get('host').trim(),port:Number(form.get('port')),database:form.get('database').trim(),username:form.get('username').trim(),tls:form.has('tls'),password:form.has('clearPassword')?'':password||(saved?null:'')};
    }
    dialog.querySelector('[name="engine"]').onchange=event=>{dialog.querySelector('[name="port"]').value=databaseEngines.find(engine=>engine.id===event.target.value)?.port||'';};
    dialog.querySelector('[data-db-test-draft]').onclick=async event=>{
        const button=event.target;button.disabled=true;status.textContent='正在连接数据库…';
        try{const result=await api('database-test',{id,config:read(new FormData(dialog.querySelector('form'))),version:revision});status.textContent=result.engine+' 连接成功（未保存）';}
        catch(error){status.textContent=error.message;}finally{button.disabled=false;}
    };
}

function databaseMappingRows(dialog){
    const mapping={};
    for(const row of dialog.querySelectorAll('.custom-mapping-table tbody tr')){
        const target=row.querySelector('[data-map-target]').value;
        if(Object.hasOwn(mapping,target))throw new Error('商品字段不能重复映射');
        const scale=row.querySelector('[data-map-scale]').value,offset=row.querySelector('[data-map-offset]').value;
        if(!scale.trim()||!offset.trim())throw new Error('请填写倍率和偏移');
        mapping[target]={path:row.querySelector('[data-map-path]').value.trim(),scale:Number(scale),offset:Number(offset)};
    }
    return mapping;
}

function openDatabaseTask(commodity,source=null){
    const config=source?.config||{name:'',connectionId:'',table:'',dateColumn:'trade_date',dateFormat:'iso',primary:true,availableAfter:'18:00',mode:'range',updatedColumn:'',lookbackDays:7,startDate:'',endDate:'',filterColumn:'',filterValue:'',mapping:{close:{path:'close',scale:1,offset:0}}};
    const entry=(label,name,type='text',list='')=>`<div class="field"><label for="database-task-${name}">${label}</label><input id="database-task-${name}" name="${name}" type="${type}" value="${escapeHtml(config[name]??'')}" ${list?`list="${list}"`:''}></div>`;
    const rows=Object.entries(config.mapping).map(([target,rule])=>customMappingRow(commodity,target,rule)).join('');
    const body=`<div class="custom-interface-grid">${entry('采集任务名称','name')}<div class="field"><label for="database-task-connection">数据库连接</label><div class="database-inline-controls"><select id="database-task-connection" name="connectionId"></select><button type="button" class="btn" data-db-manage>连接管理</button></div></div>
        <div class="field"><label for="database-task-table">表或视图（可带 schema）</label><div class="database-inline-controls"><input id="database-task-table" name="table" list="database-tables" value="${escapeHtml(config.table)}"><button type="button" class="btn" data-db-load-tables>读取库表</button><button type="button" class="btn" data-db-load-columns>读取字段</button></div><datalist id="database-tables"></datalist><datalist id="database-columns"></datalist></div>
        ${entry('日期列','dateColumn','text','database-columns')}
        <div class="field"><label for="database-task-dateFormat">日期列格式</label><select id="database-task-dateFormat" name="dateFormat">${[['iso','DATE/DATETIME 或 YYYY-MM-DD'],['compact','YYYYMMDD'],['slash','YYYY/MM/DD']].map(([key,label])=>`<option value="${key}" ${config.dateFormat===key?'selected':''}>${label}</option>`).join('')}</select></div>
        <div class="field"><label for="database-task-primary">采集用途</label><select id="database-task-primary" name="primary"><option value="true" ${config.primary?'selected':''}>行情采集：可新增日期</option><option value="false" ${config.primary?'':'selected'}>因子补齐：仅补齐已有日期</option></select></div>
        ${entry('开始日期（留空不限起点）','startDate','date')}${entry('结束日期（留空截至当天）','endDate','date')}
        ${entry('商品筛选列（可选）','filterColumn','text','database-columns')}${entry('商品筛选值（与筛选列配对填写）','filterValue')}
        <div class="field"><label for="database-task-mode">读取方式</label><select id="database-task-mode" name="mode"><option value="range" ${config.mode==='range'?'selected':''}>按日期范围读取</option><option value="incremental" ${config.mode==='incremental'?'selected':''}>按更新时间增量读取</option></select></div>
        ${entry('更新时间列（增量必填）','updatedColumn','text','database-columns')}${entry('增量回查天数（1～30）','lookbackDays','number')}${entry('当日数据可用时间（北京时间）','availableAfter','time')}</div>
        <div class="custom-mapping-heading"><h3>字段映射</h3><button type="button" class="btn" data-map-add>添加映射</button></div>
        <p class="modal-tip">选择商品标准字段，填写对应的数据库列名。可先读取字段，再从提示中选择。数值入库 = 来源值 × 倍率 + 偏移。复杂计算、表连接或去重请在数据库视图中完成。</p>
        <div class="manage-table custom-mapping-table"><table><thead><tr><th>商品目标字段</th><th>数据库列名</th><th>倍率</th><th>偏移</th><th>操作</th></tr></thead><tbody>${rows}</tbody></table></div>
        <p class="modal-tip">首次增量读取按日期范围查询，以后按已成功入库的更新时间水位回查最近几天；校验失败或超过10000条/3MB不入库、不推进水位。已有非空值保留，修订记为差异。更新时间须采用数据库本地北京时间，不含时区。</p>
        <div class="custom-preview-actions"><button type="button" class="btn" data-db-task-test>测试并预览</button><span role="status" data-db-task-status></span></div><div data-db-task-preview></div>`;
    const dialog=modal(source?'编辑数据库采集':'新增数据库采集',body,async(form,mask)=>{
        const button=mask.querySelector('[type="submit"]');button.disabled=true;
        try{
            const draft=read(form);
            await save('custom_interface',{id:source?.id,config:draft},commodity.code);
            const saved=Object.entries(commodities.find(item=>item.code===commodity.code).customInterfaces||{}).find(([,item])=>item.name===draft.name);
            if(saved)collectionSelection[commodity.code]=saved[0];
            toast('数据库采集任务已保存');
        }catch(error){status.textContent=error.message;return false;}finally{button.disabled=false;}
    },'保存采集任务');
    dialog.querySelector('.modal-box').classList.add('custom-interface-dialog');
    const status=dialog.querySelector('[data-db-task-status]');
    const preview=dialog.querySelector('[data-db-task-preview]');
    const connections=dialog.querySelector('[name="connectionId"]');
    function renderConnections(){
        const current=connections.value||config.connectionId;
        connections.innerHTML='<option value="">请选择数据库连接</option>'+Object.entries(databaseConnections).map(([id,item])=>`<option value="${id}" ${id===current?'selected':''}>${escapeHtml(item.name)} · ${escapeHtml(item.database)}</option>`).join('');
    }
    renderConnections();
    dialog.querySelector('[data-db-manage]').onclick=()=>openDatabaseConnections(()=>{if(dialog.isConnected)renderConnections();});
    function mappingHints(){dialog.querySelectorAll('[data-map-path]').forEach(input=>{input.setAttribute('list','database-columns');input.setAttribute('aria-label','数据库列名');input.placeholder='数据库列名';});}
    mappingHints();
    dialog.querySelector('[data-map-add]').onclick=()=>{
        const selected=new Set([...dialog.querySelectorAll('[data-map-target]')].map(input=>input.value));
        const next=['close',...commodity.factors.map(field=>field.code)].find(key=>!selected.has(key));
        if(!next){status.textContent='所有商品字段已添加';return;}
        dialog.querySelector('tbody').insertAdjacentHTML('beforeend',customMappingRow(commodity,next));mappingHints();
    };
    dialog.addEventListener('click',event=>{if(event.target.closest('[data-map-remove]'))event.target.closest('tr').remove();});
    function read(form){
        return {kind:'database',name:form.get('name').trim(),connectionId:form.get('connectionId'),table:form.get('table').trim(),dateColumn:form.get('dateColumn').trim(),dateFormat:form.get('dateFormat'),primary:form.get('primary')==='true',startDate:form.get('startDate'),endDate:form.get('endDate'),filterColumn:form.get('filterColumn').trim(),filterValue:form.get('filterValue').trim(),mode:form.get('mode'),updatedColumn:form.get('updatedColumn').trim(),lookbackDays:Number(form.get('lookbackDays')),availableAfter:form.get('availableAfter'),mapping:databaseMappingRows(dialog)};
    }
    connections.onchange=()=>{
        dialog.querySelector('[name="table"]').value='';
        dialog.querySelector('#database-tables').innerHTML='';dialog.querySelector('#database-columns').innerHTML='';
        status.textContent='连接已变更，请重新选择库表并核对字段。';preview.innerHTML='';
    };
    for(const [selector,route] of [['[data-db-load-tables]','database-tables'],['[data-db-load-columns]','database-columns']]){
        dialog.querySelector(selector).onclick=async event=>{
            const button=event.target;button.disabled=true;status.textContent='正在读取数据库结构…';
            try{
                const result=await api(route,{id:connections.value,table:dialog.querySelector('[name="table"]').value.trim(),version:revision});
                if(route==='database-tables'){
                    dialog.querySelector('#database-tables').innerHTML=result.tables.map(item=>`<option value="${escapeHtml(item.value)}">${escapeHtml(item.type)}</option>`).join('');
                    status.textContent=`读取到 ${result.tables.length} 个表/视图${result.truncated?'（超过1000项，已截断）':''}，可输入名称选择。`;
                }else{
                    dialog.querySelector('#database-columns').innerHTML=result.columns.map(item=>`<option value="${escapeHtml(item.name)}">${escapeHtml(item.type)}</option>`).join('');
                    status.textContent=`读取到 ${result.columns.length} 个字段，可在日期列、筛选列和映射中选择。`;
                }
            }catch(error){status.textContent=error.message;}finally{button.disabled=false;}
        };
    }
    dialog.querySelector('[data-db-task-test]').onclick=async event=>{
        const button=event.target;button.disabled=true;status.textContent='正在只读查询并校验映射…';preview.innerHTML='';
        try{
            const draft=read(new FormData(dialog.querySelector('form')));
            const result=await api('custom-collection-test',{code:commodity.code,id:source?.id,config:draft,version:revision});
            if(!dialog.isConnected)return;
            status.textContent=`读取 ${result.count} 条；预计新增 ${result.result.added} 行、补齐 ${result.result.updated} 字段、差异 ${result.result.conflicts} 处、跳过 ${result.result.skipped||0} 条（未入库，不推进增量水位）。`;
            const keys=Object.keys(draft.mapping);
            preview.innerHTML=gridTable(['日期',...keys.map(escapeHtml)],result.preview.map(row=>`<tr><td>${escapeHtml(row.d)}</td>${keys.map(key=>`<td>${escapeHtml(row[key]??'—')}</td>`).join('')}</tr>`));
        }catch(error){status.textContent=error.message;}finally{button.disabled=false;}
    };
}
