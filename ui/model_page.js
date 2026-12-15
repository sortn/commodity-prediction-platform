let modelTab='algorithms';
let algorithmCategory='all';
let trainedCategory='all';

const algorithmGroups=[
  {id:'forecast',name:'价格预测',indexes:[0,1,2,3,6,9,10,11]},
  {id:'classification',name:'分类判断',indexes:[4,5]},
  {id:'exploration',name:'数据探索',indexes:[7,8]},
];
const algorithmSymbols=['岭','X','森','线','逻','树','向','K','关','神','弹','提'];
const modelSymbols={'岭回归':'岭','XGBoost':'X','随机森林':'森','支持向量回归':'向','弹性网络回归':'弹','梯度提升树':'提'};
const algorithmDetails={
  '岭回归':{idea:'在线性回归的误差之外增加 L2 正则化，限制系数过大，让多个相关因子同时进入模型时更稳定。',use:'连续数值预测；适合先建立价格预测基线，观察各输入因子与目标的近似线性关系。',benefit:'训练快、所需数据量相对少，结果容易解释，也便于与复杂模型比较。',caution:'主要表达线性关系；因子关系明显非线性时可能欠拟合。系数不能直接解释为因果影响。'},
  'XGBoost':{idea:'依次训练多棵树，每棵树修正前面模型的预测误差，再把各棵树的输出合并。',use:'结构化表格上的价格预测或分类；适合因子间存在非线性和交互作用的情况。',benefit:'可刻画较复杂的关系，通常无需事先手工指定交互项。',caution:'参数和训练时段会影响结果；小样本容易过拟合。树模型对训练范围外的价格水平外推能力有限。'},
  '随机森林':{idea:'从样本和字段中多次随机抽取，训练许多决策树，再对回归结果取平均。',use:'多因子数值预测或分类，适合建立稳健的树模型对照。',benefit:'能处理非线性与因子交互，对单棵树的波动较不敏感。',caution:'模型体积较大，解释单次预测较难；预测常受训练数据价格范围约束。'},
  '线性回归':{idea:'用各因子的加权和估计目标值，通过训练求出截距和每个因子的系数。',use:'连续数值预测，以及需要简单、可解释对照模型的场景。',benefit:'计算快、容易解释，也能帮助发现数据处理和标签定义问题。',caution:'容易受异常值、强相关因子及非线性关系影响；系数相关不等于因果。'},
  '逻辑回归':{idea:'先计算因子的线性组合，再转换为某一类别发生的概率。',use:'上涨或下跌、风险是否发生等分类任务；不直接输出下一期价格。',benefit:'概率输出和系数较容易说明，适合做简单分类基线。',caution:'需要事先定义类别标签；对复杂非线性关系通常要增加特征或改用其他算法。'},
  '决策树':{idea:'根据字段阈值把数据逐层分组，在叶节点输出价格或类别。',use:'需要直观规则的回归或分类任务。',benefit:'分支条件便于展示，可描述不同因子区间下的判断路径。',caution:'单棵树容易受样本变化影响而过拟合；深度和叶节点样本数需要控制。'},
  '支持向量机':{idea:'通过间隔与核函数建立预测边界；用于价格时采用支持向量回归（SVR），在允许的误差带外拟合样本。',use:'中小规模数据上的价格回归或类别判断；本平台训练的是 RBF 核支持向量回归。',benefit:'核函数可表达非线性关系，在特征缩放合适时能提供不同于树模型的对照。',caution:'对缩放和参数较敏感；样本增多后训练与推理成本上升，解释性也较弱。'},
  'K-Means':{idea:'按特征距离把样本反复分配到若干组，并更新每组中心。',use:'探索价格波动或市场因子的相似状态；属于无监督聚类。',benefit:'无需价格预测标签，可以辅助发现数据分组和异常状态。',caution:'必须指定组数且对变量缩放敏感；分组标签本身不是未来价格预测。'},
  '关联规则':{idea:'统计多个离散事件共同出现的频率，寻找支持度和置信度较高的组合规则。',use:'探索例如“库存下降”和“价格上涨”是否经常同时出现。',benefit:'规则形式直观，适合业务人员浏览模式并提出进一步分析问题。',caution:'连续价格需先分箱；共同出现不等于因果，也不自动具备样本外预测能力。'},
  '神经网络':{idea:'通过多层可训练单元逐级变换输入，用反向传播调整参数以拟合目标。',use:'数据量较大且关系复杂的价格预测或分类任务。',benefit:'表达能力强，可组合多种输入信息。',caution:'通常需要更多样本、调参和稳定的验证流程；小样本易过拟合，解释较困难。'},
  '弹性网络回归':{idea:'在线性回归中同时使用 L1 和 L2 正则化，压缩系数并允许部分因子的系数趋近于零。',use:'多因子价格预测，尤其是因子相关性较强、希望控制模型复杂度时。',benefit:'保留线性模型的清晰结构，同时有一定筛选因子的能力。',caution:'需要统一因子量纲并选择正则化强度；对明显非线性的价格关系仍可能欠拟合。'},
  '梯度提升树':{idea:'逐棵加入浅决策树，让新树修正已有预测的残差，最终累加得到价格估计。',use:'结构化因子的非线性价格预测，与随机森林、XGBoost形成算法对照。',benefit:'能够捕捉阈值和因子交互，模型复杂度可通过树深、树数和学习率控制。',caution:'对时间变化和训练范围外的价格外推可能不稳；当前三个商品的回测结果差异较大，不能仅凭模型可调用就认定效果好。'},
};

function algorithmIntroduction(algorithm){
  const detail=algorithmDetails[algorithm[0]];
  const modelName=algorithm[0]==='支持向量机'?'支持向量回归':algorithm[0];
  const trained=registry.filter(model=>model.algorithm===modelName);
  const status=trained.length?`当前已训练 ${trained.length} 个模型：${trained.map(model=>escapeHtml(model.commodity)).join('、')}。可在“已训练模型”中查看版本和回测指标。`:'当前尚无已训练模型，可在完成数据准备和回测后添加。';
  return `<div class="algorithm-intro"><span class="tag">${escapeHtml(algorithm[1])}</span><section><h3>算法原理</h3><p>${escapeHtml(detail.idea)}</p></section><section><h3>适用场景</h3><p>${escapeHtml(detail.use)}</p></section><section><h3>主要优点</h3><p>${escapeHtml(detail.benefit)}</p></section><section><h3>使用限制</h3><p>${escapeHtml(detail.caution)}</p></section><div class="algorithm-intro-status"><strong>本平台应用</strong><p>${status}</p></div></div>`;
}

function catalogFilters(groups,selected,extra=''){
  return `<div class="catalog-toolbar"><div class="catalog-filters" role="group" aria-label="分类筛选">
    <button type="button" data-model-filter="all" aria-pressed="${selected==='all'}" class="${selected==='all'?'active':''}">全部分类</button>
    ${groups.map(group=>`<button type="button" data-model-filter="${escapeHtml(group.id)}" aria-pressed="${selected===group.id}" class="${selected===group.id?'active':''}">${escapeHtml(group.name)}</button>`).join('')}
  </div>${extra}</div>`;
}

function algorithmCatalog(){
  const filters=catalogFilters(algorithmGroups,algorithmCategory);
  const sections=algorithmGroups.filter(group=>algorithmCategory==='all'||algorithmCategory===group.id).map((group,groupIndex)=>{
    const cards=group.indexes.map(index=>{
      const algorithm=algorithms[index];
      return `<article class="catalog-card"><span class="catalog-icon hue-${(index+groupIndex)%4}" aria-hidden="true">${algorithmSymbols[index]}</span>
        <div class="catalog-card-main"><h3 title="${escapeHtml(algorithm[0])}">${escapeHtml(algorithm[0])}</h3><p>${escapeHtml(algorithm[2])}</p></div>
        <div class="catalog-card-actions">${action('介绍','algorithm',`data-index="${index}"`)}</div></article>`;
    }).join('');
    return `<section class="catalog-section"><h2>${escapeHtml(group.name)} · ${group.indexes.length}</h2><div class="catalog-grid">${cards}</div></section>`;
  }).join('');
  return filters+sections;
}

function modelScore(model){
  if(model.evaluation?.version===model.version&&model.evaluation.mae===model.mae)return model.evaluation;
  const score=Object.hasOwn(modelHoldoutScores,model.id)?modelHoldoutScores[model.id]:null;
  return score?.version===model.version&&score.mae===model.mae?score:null;
}

function modelPriceError(model){
  if(!Number.isFinite(model.mae))return '未评估';
  const unit=commodities.find(commodity=>commodity.code===model.commodityCode)?.unit;
  return fmt(model.mae)+(unit?' '+unit:'');
}

function trainedCatalog(){
  const groups=commodities.filter(c=>registry.some(m=>m.commodityCode===c.code)).map(c=>({id:c.code,name:commodityDisplayName(c)}));
  const filters=catalogFilters(groups,trainedCategory,action('登记 / 导入模型','register'));
  const sections=groups.filter(group=>trainedCategory==='all'||trainedCategory===group.id).map((group,groupIndex)=>{
    const models=registry.map((model,index)=>({model,index})).filter(item=>item.model.commodityCode===group.id);
    const cards=models.map(({model,index})=>{
      const symbol=modelSymbols[model.algorithm]||model.algorithm.slice(0,1);
      return `<article class="catalog-card trained-card"><span class="catalog-icon hue-${groupIndex%4}" aria-hidden="true">${escapeHtml(symbol)}</span>
        <div class="catalog-card-main"><h3 title="${escapeHtml(model.name)}">${escapeHtml(model.name)}</h3>
          <p>${escapeHtml(model.algorithm)} · ${escapeHtml(model.version)} · ${model.enabled?'已启用':'未启用'}</p></div>
        <div class="catalog-card-actions">${action('详情','detail',`data-index="${index}"`)}
          <a class="btn model-download" href="/api/model-export?${new URLSearchParams({id:model.id})}" download
            aria-label="导出 ${escapeHtml(model.name)}">导出</a>
          ${action(model.enabled?'停用':'启用','toggle',`data-index="${index}"`)}</div></article>`;
    }).join('');
    return `<section class="catalog-section"><h2>${escapeHtml(group.name)} · ${models.length}</h2><div class="catalog-grid">${cards}</div></section>`;
  }).join('');
  return filters+(sections||'<div class="empty">暂无已训练模型</div>');
}

function modelPage(){
  const tabs=`<div class="model-switch" role="tablist" aria-label="模型管理内容">
    <button type="button" role="tab" data-mtab="algorithms" aria-selected="${modelTab==='algorithms'}" class="${modelTab==='algorithms'?'active':''}">算法介绍</button>
    <button type="button" role="tab" data-mtab="trained" aria-selected="${modelTab==='trained'}" class="${modelTab==='trained'?'active':''}">已训练模型 <span class="model-count">${registry.length}</span></button>
  </div>`;
  management.innerHTML=`<div class="heading"><h1>模型管理</h1></div>${tabs}${modelTab==='algorithms'?algorithmCatalog():trainedCatalog()}`;
}
