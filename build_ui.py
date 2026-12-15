"""Assemble the local web UI from the existing prototype and the service adapter."""
import csv
import json
import sys
from pathlib import Path
from statistics import mean


def read_model_scores(outputs):
    scores = {}
    for registry in sorted(outputs.rglob('registry.json')):
        predictions = next((path for name in ('holdout_predictions.csv', 'test_predictions.csv')
                            if (path := registry.with_name(name)).is_file()), None)
        if predictions is None:
            continue
        with predictions.open(encoding='utf-8-sig', newline='') as source:
            rows = list(csv.DictReader(source))
        for model in json.loads(registry.read_text(encoding='utf-8')):
            model_id = model['id']
            column = model_id.split('_', 2)[-1]
            if column not in rows[0]:
                continue
            actual = [float(row.get('actual_price') or row.get('actual_close') or row['actual_next_price'])
                      for row in rows]
            forecast = [float(row[column]) for row in rows]
            mae = mean(abs(predicted-observed) for predicted,observed in zip(forecast,actual))
            if abs(mae-float(model['mae'])) > 0.00501:
                raise ValueError(f'{model_id}: holdout predictions do not match registered MAE')

            dates = sorted(row.get('target_date') or row['target_period_end'] for row in rows)
            scores[model_id] = dict(version=model['version'], mae=model['mae'], start=dates[0], end=dates[-1])
    return scores

work = Path(sys.argv[1])
root = Path(__file__).parent
template = (work/'simple_algorithm.template.html').read_text(encoding='utf-8')
report = json.loads((work/'silver_forecast_project/results/backtest.json').read_text(encoding='utf-8'))
payload = {key:report[key] for key in ('summary','predictions')}
template = template.replace('__SIMPLE_DATA__',json.dumps(payload,ensure_ascii=False).replace('<','\\u003c'))
template = template.replace('前端原型','初版')
template = template.replace('前端交互演示 · 未接入实时预测与计算服务','历史结果与模型推理分别展示')
css = (work/'management.css').read_text(encoding='utf-8')
management = (work/'management.js').read_text(encoding='utf-8')
management = management[management.index('const escapeHtml'):management.index('async function handleManage')]
start,end = management.index('const commodities='),management.index('const algorithms=')
management = management[:start]+ 'let commodities=[], registry=[];\n'+management[end:]
start,end = management.index('const registry='),management.index('let managementPage=')
management = management[:start]+management[end:]
start,end = management.index('function modelPage()'),management.index('function field(')
management = management[:start]+(work/'model_page.js').read_text(encoding='utf-8')+management[end:]
management = management.replace('前端原型','初版')
management = management.replace('${escapeHtml(c.name)} · ${escapeHtml(c.code)}', '${escapeHtml(commodityDisplayName(c))} · ${escapeHtml(c.code)}')
management = management.replace('<p class="subtitle">管理商品数据、影响因子和数据来源。</p></div><span class="prototype">初版</span>','</div>')
management = management.replace('<span class="subtitle">${c.name===\'白银\'?\'历史样本预览 · 仅展示最近 5 条\':\'当前页面录入的数据草稿\'}</span>', '<div class="commodity-row-size"><span>共 ${c.rows.length} 条</span><select id="commodity-row-limit" aria-label="显示条数">${[10,30,60].map(size=>`<option value="${size}" ${size===commodityRowLimit?\'selected\':\'\'}>显示 ${size} 条</option>`).join(\'\')}</select></div>')
management = management.replace('<p class="manage-note">新录入与导入内容仅保留在当前页面，刷新后恢复。字段在“影响因子 / 字段”中维护。</p>','')
management = management.replace("['factors','影响因子 / 字段']", "['factors','影响因子']")
management = management.replace('共 ${c.factors.length} 个影响因子字段', '共 ${c.factors.length} 个影响因子')
management = management.replace("['日期','收盘价 / 元·千克⁻¹'","[commodityDateLabel(c),commodityPriceLabel(c)+(c.unit?' / '+escapeHtml(c.unit):'')")
management = management.replace('c.factors.filter(f=>f.custom)','c.factors').replace('c.rows.map(r=>','commodityPageRows(c).map(r=>')
management = management.replace('...c.factors.map(f=>escapeHtml(f.name))', "...c.factors.filter(f=>f.code!=='source_url').map(f=>escapeHtml(f.name))")
management = management.replace('<td>${escapeHtml(r.close)}</td>', '<td>${commodityCell(r.close,c.unit)}</td>')
management = management.replace("${c.factors.map(f=>`<td>${escapeHtml(r[f.code]??'—')}</td>`).join('')}", "${c.factors.filter(f=>f.code!=='source_url').map(f=>`<td>${commodityCell(r[f.code],f.unit,f.type)}</td>`).join('')}")
management = management.replace("</tr>`))}`:commodityTab==='factors'", "</tr>`))}${commodityPager(c)}`:commodityTab==='factors'")
management = management.replace('配置外部数据来源和采集频率','白银 AG0 日线行情采集').replace("${action('配置数据采集','collection')}","${c.code==='AG0'?action('配置数据采集','collection'):''}")
management = management.replace('此处只保存配置草稿。“试采集”展示操作反馈，不发送请求或启动定时任务。','当前支持手动采集白银 AG0 收盘价，已有日期保留原记录。其他模型因子可通过导入补齐。')
management = management.replace('配置草稿 · 未执行',"${c.collection.lastRun?'已采集：'+escapeHtml(c.collection.lastRun.slice(0,10)):'待采集'}").replace("action('试采集','collect')","action('开始采集','collect')")
management = management.replace("button='保存草稿'","button='保存'").replace('const c=commodities[commodityIndex];management.innerHTML','const c=commodities[commodityIndex];if(!c){management.textContent=\'数据加载中…\';return}management.innerHTML')
model_scores = json.dumps(read_model_scores(work.parent/'outputs'), ensure_ascii=False).replace('<','\\u003c')
template=template.replace('</style>',css+'\n</style>').replace('</script>','const modelHoldoutScores='+model_scores+';\n'+management+'\n'+(root/'service_ui.js').read_text(encoding='utf-8')+'\n'+(root/'database_ui.js').read_text(encoding='utf-8')+'\n</script>')
(root/'index.html').write_text(template,encoding='utf-8')
