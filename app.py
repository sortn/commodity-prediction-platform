"""Local commodity and model service. Python 3.11+, standard library only."""
import argparse
from bisect import bisect_right
import calendar
import csv
from functools import lru_cache
import io
from ipaddress import IPv4Address, IPv4Network
import datetime as dt
import json
import math
import re
import shutil
import sqlite3
import struct
import subprocess
import threading
import uuid
import urllib.request
import zipfile
from contextlib import ExitStack, closing, contextmanager
from copy import deepcopy
from statistics import stdev
import llm_analysis
import custom_collection
import database_collection
from shfe_collection import DAILY as SHFE_DAILY, WEEKLY as SHFE_WEEKLY, collect_inventory
from sugar_collection import CZCE_URL, POWER_URL, collect_receipts, collect_weather
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
SEED = json.loads((DATA / 'seed.json').read_text(encoding='utf-8'))
SOURCE = 'https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_AG02021_08_17=/InnerFuturesNewService.getDailyKLine?symbol=AG0&_=2021_08_17'
DB = DATA / 'app.sqlite3'
BEIJING = dt.timezone(dt.timedelta(hours=8))
COLLECTION_INTERVAL_MINUTES = {'15m':15, '30m':30, '1h':60, '2h':120, '4h':240, '6h':360, '12h':720}
COLLECTION_CLOCK_FREQUENCIES = ('daily','weekdays')
COLLECTION_INTERVAL_UNITS = {'minutes':1, 'hours':60, 'days':1440}
MAX_COLLECTION_INTERVAL = 30*1440
FRED_CSV = 'https://fred.stlouisfed.org/graph/fredgraph.csv'
FRED_URL = FRED_CSV+'?id=DTWEXBGS,DEXCHUS,DFII10,VIXCLS&cosd=2023-01-01'
FRED_CHANGES = {
    'X_美元指数观测变化':('X_广义美元指数','DTWEXBGS'),
    'X_实际利率观测变化':('X_美国实际利率','DFII10'),
    'X_汇率观测变化':('X_美元兑人民币','DEXCHUS'),
}
COLLECTION_INTERFACES = {
    'FRED_MACRO': dict(name='FRED 宏观数据接口', url=FRED_URL),
    'SHFE_INVENTORY': dict(name='上期所仓单与库存',url='https://www.shfe.com.cn/reports/tradedata/'),
    'CZCE_RECEIPTS': dict(name='郑商所仓单日报',url=CZCE_URL),
    'NASA_POWER': dict(name='NASA POWER 产区天气接口',url=POWER_URL),
    'SINA_FUTURES_DAILY': dict(name='新浪期货日线接口',
        url='https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_{symbol}2021_08_17=/InnerFuturesNewService.getDailyKLine?symbol={symbol}&_=2021_08_17'),
}
COLLECTION_SOURCES = {
    'AG0_PRICE': dict(code='AG0', name='白银期货日线', symbol='AG0', primary=True,
                      fields={'close':'收盘价', 'X_白银开盘价':'开盘价', 'X_白银最高价':'最高价',
                              'X_白银最低价':'最低价', 'X_白银成交量':'成交量', 'X_白银持仓量':'持仓量'},
                      mapping={'close':'c', 'X_白银开盘价':'o', 'X_白银最高价':'h',
                               'X_白银最低价':'l', 'X_白银成交量':'v', 'X_白银持仓量':'p'}),
    'AG0_GOLD': dict(code='AG0', name='黄金期货影响因子', symbol='AU0', primary=False,
                     fields={'X_黄金开盘价':'黄金开盘价', 'X_黄金最高价':'黄金最高价',
                             'X_黄金最低价':'黄金最低价', 'X_黄金收盘价':'黄金收盘价'},
                     mapping={'X_黄金开盘价':'o', 'X_黄金最高价':'h',
                              'X_黄金最低价':'l', 'X_黄金收盘价':'c'}),
    'AG0_COPPER': dict(code='AG0', name='铜期货影响因子', symbol='CU0', primary=False,
                       fields={'X_铜开盘价':'铜开盘价', 'X_铜最高价':'铜最高价',
                               'X_铜最低价':'铜最低价', 'X_铜收盘价':'铜收盘价'},
                       mapping={'X_铜开盘价':'o', 'X_铜最高价':'h',
                                'X_铜最低价':'l', 'X_铜收盘价':'c'}),
    'SR_PRICE': dict(code='SR', name='白砂糖期货日线', symbol='SR0', primary=True,
                     fields={'close':'收盘价', 'open':'开盘价', 'high':'最高价', 'low':'最低价',
                             'volume':'成交量', 'open_interest':'持仓量', 'settlement':'结算价'},
                     mapping={'close':'c', 'open':'o', 'high':'h', 'low':'l',
                              'volume':'v', 'open_interest':'p', 'settlement':'s'}),
    'SR_FRED': dict(code='SR', name='外盘原糖、汇率和原油', symbol='', primary=False, interface='FRED_MACRO',
                    fields={'imf_sugar11':'国际11号原糖月均价','usdcny':'美元兑人民币','usdbrl':'美元兑巴西雷亚尔',
                            'wti':'WTI原油现货价','brent':'布伦特原油现货价'},
                    mapping={'imf_sugar11':'PSUGAISAUSDM','usdcny':'DEXCHUS','usdbrl':'DEXBZUS',
                             'wti':'DCOILWTICO','brent':'DCOILBRENTEU'}),
    'SR_CZCE': dict(code='SR', name='郑商所白糖仓单', symbol='', primary=False, interface='CZCE_RECEIPTS',
                    fields={'sr_receipts':'郑商所白糖仓单量','sr_receipts_change':'郑商所白糖仓单日变动',
                            'sr_receipts_forecast':'郑商所白糖有效预报'},
                    mapping={key:key for key in ('sr_receipts','sr_receipts_change','sr_receipts_forecast')}),
    'SR_WEATHER': dict(code='SR', name='南宁和里贝朗普雷图天气', symbol='', primary=False, interface='NASA_POWER',
                       fields={'nanning_rain7':'广西南宁过去7天累计降雨','nanning_tmax7':'广西南宁过去7天日最高温均值',
                               'ribeirao_rain7':'巴西里贝朗普雷图过去7天累计降雨','ribeirao_tmax7':'巴西里贝朗普雷图过去7天日最高温均值'},
                       mapping={key:key for key in ('nanning_rain7','nanning_tmax7','ribeirao_rain7','ribeirao_tmax7')}),
    'AG0_FRED': dict(code='AG0', name='宏观影响因子', symbol='', primary=False,
                     interface='FRED_MACRO',
                     fields={'X_广义美元指数':'广义美元指数', 'X_美国实际利率':'美国实际利率',
                             'X_美元兑人民币':'美元兑人民币', 'X_VIX指数':'VIX 指数',
                             'X_美元指数观测变化':'美元指数观测变化','X_实际利率观测变化':'实际利率观测变化',
                             'X_汇率观测变化':'美元兑人民币观测变化'},
                     mapping={'X_广义美元指数':'DTWEXBGS', 'X_美国实际利率':'DFII10',
                              'X_美元兑人民币':'DEXCHUS', 'X_VIX指数':'VIXCLS',
                              **{field:series+'_change' for field,(_,series) in FRED_CHANGES.items()}}),
    'AG0_SHFE': dict(code='AG0',name='白银仓单日报和库存周报',symbol='',primary=False,interface='SHFE_INVENTORY',
                     fields=dict(zip((*SHFE_DAILY,*SHFE_WEEKLY),('白银仓单量','白银仓单日变动','白银周报期货库存','白银期货库存周变动'))),
                     mapping={key:key for key in (*SHFE_DAILY,*SHFE_WEEKLY)}),
}


def source_url(symbol):
    return ('https://stock2.finance.sina.com.cn/futures/api/jsonp.php/'
            f'var%20_{symbol}2021_08_17=/InnerFuturesNewService.getDailyKLine?symbol={symbol}&_=2021_08_17')


def sugar_fred_url(series):
    return FRED_CSV+'?id='+','.join(series)+'&cosd=2023-08-01'


def collection_sources(commodity=None,connections=None):
    sources=dict(COLLECTION_SOURCES)
    if commodity:
        sources.update({identifier:custom_collection.source(identifier,config,commodity)
                        for identifier,config in commodity.get('customInterfaces',{}).items()})
        for source in sources.values():
            if source.get('config',{}).get('kind')=='database':
                source['databaseConnection']=(connections or {}).get(source['config']['connectionId'])
    return sources


def source_catalog(data=None):
    catalog = []
    for key,source in COLLECTION_SOURCES.items():
        interface = source.get('interface','SINA_FUTURES_DAILY')
        endpoint = COLLECTION_INTERFACES[interface]
        interface_url = sugar_fred_url(source['mapping'].values()) if key=='SR_FRED' else endpoint['url']
        catalog.append(dict(id=key,code=source['code'],name=source['name'],fields=source['fields'],
                            primary=source['primary'],interface=interface,interfaceName=endpoint['name'],
                            symbol=source['symbol'],interfaceUrl=interface_url,
                            url=interface_url if 'interface' in source else source_url(source['symbol'])))
    for commodity in (data or {}).get('commodities',[]):
        for identifier,config in commodity.get('customInterfaces',{}).items():
            source=custom_collection.source(identifier,config,commodity)
            address=config.get('url',config.get('table',''))
            catalog.append(dict(id=identifier,code=commodity['code'],name=config['name'],
                fields=source['fields'],primary=source['primary'],interface=identifier,
                interfaceName=config['name'],symbol='',interfaceUrl=address,url=address,
                custom=True,config=custom_collection.public_config(config)))
    return catalog


def interface_sources(code, interface, commodity=None):
    return {key:source for key,source in collection_sources(commodity).items()
            if source['code']==code and source.get('interface','SINA_FUTURES_DAILY')==interface}


def interface_tasks(commodity, interface):
    allowed = interface_sources(commodity['code'], interface,commodity)
    return [task for task in commodity.get('collections', []) if task['source'] in allowed]


@contextmanager
def connect():
    with closing(sqlite3.connect(DB,timeout=10)) as db, db:
        yield db


def initialize():
    factors = [dict(code=d[0], name=d[2], unit=d[3], source=d[4], type='数值') for d in SEED['definitions']]
    commodities = [dict(name='白银', code='AG0', unit='元/千克', factors=factors,
                        rows=SEED['observations'], collection=None)]
    commodities.append(dict(name='白砂糖',code='SR',unit='元/吨',factors=[],rows=[],collection=None))
    models = []
    with connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS workspace (id INTEGER PRIMARY KEY, version INTEGER, content TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS llm_settings (id INTEGER PRIMARY KEY, config TEXT NOT NULL)')
        db.execute('''CREATE TABLE IF NOT EXISTS forecast_records (
            id INTEGER PRIMARY KEY,
            commodity_code TEXT NOT NULL, unit TEXT NOT NULL,
            model_id TEXT NOT NULL, model_name TEXT NOT NULL, model_version TEXT NOT NULL,
            issued_at TEXT NOT NULL, sample_date TEXT NOT NULL, period TEXT NOT NULL,
            target_date TEXT NOT NULL, estimated_date INTEGER NOT NULL, forecast REAL NOT NULL,
            historical INTEGER NOT NULL, actual REAL, reconciled_at TEXT
        )''')
        db.execute('CREATE INDEX IF NOT EXISTS forecast_by_commodity ON forecast_records(commodity_code, id)')
        db.execute('''CREATE TABLE IF NOT EXISTS collection_logs (
            id INTEGER PRIMARY KEY,
            commodity_code TEXT NOT NULL, interface TEXT NOT NULL, source TEXT NOT NULL,
            trigger TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT NOT NULL,
            duration_seconds REAL NOT NULL, status TEXT NOT NULL,
            fetched INTEGER NOT NULL, matched INTEGER NOT NULL, added INTEGER NOT NULL,
            updated INTEGER NOT NULL, conflicts INTEGER NOT NULL,
            source_latest TEXT, error TEXT NOT NULL
        )''')
        db.execute('CREATE INDEX IF NOT EXISTS collection_logs_by_interface ON collection_logs(commodity_code, interface, id)')
        db.execute('''CREATE INDEX IF NOT EXISTS forecast_pending ON forecast_records(commodity_code, target_date)
                      WHERE historical=0 AND actual IS NULL''')
        db.execute('INSERT OR IGNORE INTO workspace VALUES (1,0,?)',(json.dumps(dict(commodities=commodities, models=models),ensure_ascii=False),))
        version,state=read(db)
        changed=False
        candidates = [model for model in state['models'] if model.get('candidate')]
        if candidates:
            state.setdefault('archivedCandidates', []).extend(candidates)
            state['models'] = [model for model in state['models'] if not model.get('candidate')]
            changed=True
        for commodity in state['commodities']:
            if 'collections' not in commodity:
                commodity['collections']=[dict(source=key, fields=list(source['fields'])) for key,source in COLLECTION_SOURCES.items() if source['code']==commodity['code']]
                changed=True
            if commodity['code']=='AG0' and not state.get('silverCollectionV2'):
                tasks=commodity['collections']
                if not any(task['source']=='AG0_SHFE' for task in tasks):
                    tasks.append(dict(source='AG0_SHFE',fields=list(COLLECTION_SOURCES['AG0_SHFE']['fields'])))
                for task in tasks:
                    if task['source']=='AG0_FRED':
                        task['fields']+= [field for field,(base,_) in FRED_CHANGES.items()
                                          if base in task['fields'] and field not in task['fields']]
                state['silverCollectionV2']=True
                changed=True
            if commodity['code']=='SR' and not state.get('sugarCollectionV1'):
                existing = {task['source'] for task in commodity['collections']}
                factors = {factor['code'] for factor in commodity['factors']}
                for source_id in ('SR_FRED','SR_CZCE','SR_WEATHER'):
                    fields = [field for field in COLLECTION_SOURCES[source_id]['fields'] if field in factors]
                    if fields and source_id not in existing:
                        commodity['collections'].append(dict(source=source_id, fields=fields))
                state['sugarCollectionV1']=True
                changed=True
        if changed:
            db.execute('UPDATE workspace SET version=?,content=? WHERE id=1',
                       (version+1,json.dumps(state,ensure_ascii=False,allow_nan=False)))
        for commodity in state['commodities']:
            reconcile_forecasts(db, commodity)


def read(db):
    version, raw = db.execute('SELECT version,content FROM workspace WHERE id=1').fetchone()
    return version, json.loads(raw)


def number(value):
    if isinstance(value,bool) or value is None or isinstance(value,(list,dict)):
        raise ValueError('数值不能为空')
    result = float(value)
    if not math.isfinite(result) or abs(result)>1e20:
        raise ValueError('数值超出范围')
    return result


def date(value):
    return dt.date.fromisoformat(value).isoformat()


def validate_record(row, commodity):
    lookup = {f['code']:f for f in commodity['factors']}
    result = {'date':date(row['date']), 'close':number(row['close'])}
    if result['close'] < 0:
        raise ValueError('收盘价不能为负')
    for code,value in row.items():
        if code in ('date','close'):
            continue
        if code not in lookup:
            raise ValueError(f'未定义字段：{code}')
        if value in (None,''):
            continue
        result[code] = number(value) if lookup[code]['type']=='数值' else str(value)[:500]
    if commodity['code']=='AG0':
        key = 'X_白银收盘价'
        if key in result and result[key]!=result['close']:
            raise ValueError('白银收盘价字段与 close 必须相同')
        result[key] = result['close']
    return result


def validate_linear(artifact, commodity):
    features = artifact['features']
    weights = artifact['weights']
    allowed = {f['code'] for f in commodity['factors']} | {'close'}
    if artifact.get('kind') not in ('linear','ridge') or not isinstance(features,list) or not features or len(features)>100:
        raise ValueError('模型文件必须是线性回归或岭回归 JSON')
    if not isinstance(weights,list) or len(features)!=len(weights) or len(set(features))!=len(features) or not set(features)<=allowed:
        raise ValueError('模型特征、权重或商品字段不匹配')
    return dict(kind='linear',features=features,weights=[number(w) for w in weights],intercept=number(artifact['intercept']))


def align_fred(records, days, series):
    histories = {key: [(row['d'], row[key]) for row in records if key in row] for key in series}
    aligned = []
    for day in days:
        row = {'d': day}
        for key, history in histories.items():
            index = bisect_right(history, day, key=lambda item: item[0])
            if index:
                row[key] = history[index-1][1]
        if len(row) > 1:
            aligned.append(row)
    return aligned


def silver_price_indicators(prices):
    close=prices[-1]
    if close<=0:
        return {}
    result={}
    for window in (1,5,10,20):
        if len(prices)>window and prices[-window-1]>0:
            result[f'X_白银{window}日涨跌幅']=close/prices[-window-1]-1
    for window in (5,10,20):
        if len(prices)>=window and all(value>0 for value in prices[-window:]):
            result[f'X_白银{window}日均价']=sum(prices[-window:])/window
    if 'X_白银20日均价' in result:
        result['X_白银20日均价偏离']=close/result['X_白银20日均价']-1
    if len(prices)>=21 and all(value>0 for value in prices[-21:]):
        result['X_白银20日波动率']=stdev(b/a-1 for a,b in zip(prices[-21:-1],prices[-20:]))
    return result


def fill_silver_indicators(commodity, days):
    fields={field['code'] for field in commodity['factors']}
    rows=commodity['rows']
    closes=[number(row['close']) for row in rows]
    updated=0
    for i,row in enumerate(rows):
        if row['date'] not in days:
            continue
        close=closes[i]
        values=silver_price_indicators(closes[max(0,i-20):i+1])
        if i:
            previous=rows[i-1]
            if closes[i-1]>0 and all(row.get(key) not in (None,'') for key in ('X_白银最高价','X_白银最低价')):
                values['X_白银日内振幅']=(number(row['X_白银最高价'])-number(row['X_白银最低价']))/closes[i-1]
            for source,result in (('X_白银成交量','X_白银成交量日变化'),('X_白银持仓量','X_白银持仓量日变化'),
                                  ('X_黄金收盘价','X_黄金1日涨跌幅'),('X_铜收盘价','X_铜1日涨跌幅')):
                if row.get(source) not in (None,'') and previous.get(source) not in (None,'') and number(previous[source])>0:
                    values[result]=number(row[source])/number(previous[source])-1
        if close>0 and row.get('X_黄金收盘价') not in (None,''):
            values['X_金银比']=1000*number(row['X_黄金收盘价'])/close
        for key,value in values.items():
            if key in fields and row.get(key) in (None,''):
                row[key]=value
                updated+=1
    return updated


def fill_sugar_indicators(commodity, days):
    fields={field['code'] for field in commodity['factors']}
    rows=commodity['rows']
    closes=[number(row['close']) for row in rows]
    updated=0
    for i,row in enumerate(rows):
        if row['date'] not in days:
            continue
        values={}
        if i and closes[i-1]>0 and closes[i]>0:
            values['sr_ret1']=100*(closes[i]/closes[i-1]-1)
        for window in (5,20):
            history=closes[max(0,i-window+1):i+1]
            if len(history)==window and all(value>0 for value in history):
                values[f'sr_ma{window}']=sum(history)/window
        for key,value in values.items():
            if key in fields and row.get(key) in (None,''):
                row[key]=value
                updated+=1
    return updated


def apply_collected(commodity, task, source, records, now=None):
    if source.get('custom'):
        indicators=fill_silver_indicators if commodity['code']=='AG0' else fill_sugar_indicators
        return custom_collection.merge(commodity,task,source,records,number,validate_record,indicators,now)
    fields=task['fields']
    existing={row['date']:row for row in commodity['rows']}
    latest=max(existing,default='')
    added=updated=conflicts=matched=0
    conflict_details=[]
    matched_dates=set()
    aligned = records
    if source.get('interface')=='FRED_MACRO':
        keys={source['mapping'][field] for field in fields}
        keys.update(series for field,(_,series) in FRED_CHANGES.items() if field in fields)
        aligned = align_fred(records,sorted(existing),keys)
    if source.get('interface','SINA_FUTURES_DAILY')=='SINA_FUTURES_DAILY':
        local = (now or dt.datetime.now(BEIJING)).astimezone(BEIJING)
        # Leave a publication buffer after the domestic day session. A partial
        # bar must never occupy a date whose nonempty values are kept on retries.
        date_limit = local.date() if local.hour>=18 else local.date()-dt.timedelta(days=1)
        aligned = [raw for raw in aligned if raw['d']<=date_limit.isoformat()]
    for raw in aligned:
        day=date(raw['d'])
        if day in existing:
            row=existing[day]
        elif source['primary'] and day>latest:
            if 'close' not in fields:
                raise ValueError('价格采集必须包含收盘价')
            row=validate_record(dict(date=day,close=raw[source['mapping']['close']]),commodity)
            commodity['rows'].append(row)
            existing[day]=row
            added+=1
        else:
            continue
        matched+=1
        matched_dates.add(day)
        for field in fields:
            key=source['mapping'][field]
            if key not in raw:
                continue
            if field in FRED_CHANGES:
                base,series=FRED_CHANGES[field]
                if row.get(base) not in (None,'') and series in raw and not math.isclose(number(row[base]),number(raw[series]),rel_tol=1e-9,abs_tol=1e-8):
                    continue
            value=number(raw[key])
            if field in row and row[field] not in (None,''):
                previous=number(row[field])
                if not math.isclose(previous,value,rel_tol=1e-9,abs_tol=1e-8):
                    conflicts+=1
                    if len(conflict_details)<30:
                        conflict_details.append(dict(date=day,field=field,stored=previous,received=value))
                continue
            row[field]=value
            updated+=1
    commodity['rows'].sort(key=lambda row:row['date'])
    if commodity['code']=='AG0' and source.get('symbol') in ('AG0','AU0','CU0'):
        updated+=fill_silver_indicators(commodity,matched_dates)
    elif commodity['code']=='SR' and source.get('symbol')=='SR0':
        updated+=fill_sugar_indicators(commodity,matched_dates)
    result=dict(fetched=len(records), matched=matched, added=added, updated=updated,
                conflicts=conflicts, conflictDetails=conflict_details, sourceLatest=records[-1]['d'] if records else None)
    task['lastRun']=dt.datetime.now(dt.timezone.utc).isoformat()
    task['lastResult']=result
    return result


def resolve_fred_differences(data, commodity, item, records):
    source_id = 'AG0_FRED'
    task = next((t for t in commodity.get('collections', []) if t['source'] == source_id), None)
    choices = item.get('choices')
    if commodity['code'] != 'AG0' or task is None or records is None:
        raise ValueError('白银 FRED 采集来源不可用')
    if not isinstance(choices, list) or not 1 <= len(choices) <= 30:
        raise ValueError('请选择要采纳的差异')
    result = task.get('lastResult', {})
    pending = {(d['date'], d['field']): d for d in result.get('conflictDetails', [])}
    mapping = COLLECTION_SOURCES[source_id]['mapping']
    rows = {row['date']: row for row in commodity['rows']}
    selected = {}
    for choice in choices:
        key = (choice['date'], choice['field'])
        difference = pending.get(key)
        if (difference is None or key in selected or key[1] not in task['fields']
                or any(number(choice[k]) != difference[k] for k in ('stored', 'received'))):
            raise ValueError('差异记录已更新，请关闭弹窗后重新查看')
        selected[key] = difference

    days = sorted({day for day, _ in selected})
    aligned = {row['d']: row for row in align_fred(records, days, set(mapping.values()))}
    for (day, field), difference in selected.items():
        if rows.get(day, {}).get(field) != difference['stored']:
            raise ValueError('库内值已更新，请重新采集后再确认')
        if aligned.get(day, {}).get(mapping[field]) != difference['received']:
            raise ValueError('接口值已变化，请重新采集后再确认')

    updates = {key: d['received'] for key, d in selected.items()}
    for day, field in selected:
        for derived, (base, series) in FRED_CHANGES.items():
            if field not in (base, derived):
                continue
            observed = aligned[day].get(series)
            if observed is None or updates.get((day, base), rows[day].get(base)) != observed:
                raise ValueError('请先采纳对应的宏观指标原值，或同时选择两项')
            change = aligned[day].get(mapping[derived])
            if change is None:
                raise ValueError('接口缺少对应的观测变化，本次未保存，请重新采集后再确认')
            updates[day, derived] = change

    changes = [dict(date=day, field=field, old=rows[day].get(field), new=value)
               for (day, field), value in updates.items() if rows[day].get(field) != value]
    for change in changes:
        rows[change['date']][change['field']] = change['new']
    data.setdefault('collectionCorrectionAudit', []).append(dict(
        code=commodity['code'], source=source_id, at=dt.datetime.now(dt.timezone.utc).isoformat(),
        changes=changes))
    resolved = {key for key, value in updates.items()
                if key in pending and pending[key]['received'] == value}
    result['conflictDetails'] = [d for key, d in pending.items() if key not in resolved]
    result['conflicts'] = max(0, result['conflicts'] - len(resolved))
    return dict(adopted=len(selected), linked=len(changes) - len(selected), remaining=result['conflicts'])


def commodity_text(value, limit):
    if not isinstance(value,str) or not value.strip() or len(value.strip())>limit or any(ord(char)<32 for char in value):
        raise ValueError('请填写有效的商品名称、代码和价格单位')
    return value.strip()


def apply(data, cmd, collected=None):
    action, item = cmd['action'], cmd.get('item',{})
    commodities, models = data['commodities'],data['models']
    if action=='database_connection':
        identifier=item.get('id')
        connections=data.get('databaseConnections',{})
        if identifier and identifier not in connections:raise ValueError('数据库连接不存在')
        if not identifier and len(connections)>=30:raise ValueError('最多保存30个数据库连接')
        config=database_collection.validate_connection(item.get('config'),connections.get(identifier))
        if any(saved['name']==config['name'] and key!=identifier for key,saved in connections.items()):raise ValueError('连接名称已存在')
        identifier=identifier or 'DB_'+uuid.uuid4().hex
        data['databaseConnections']=connections
        connections[identifier]=config
        for commodity in commodities:
            for source_id,source in commodity.get('customInterfaces',{}).items():
                if source.get('connectionId')==identifier:
                    schedule=commodity.get('collectionSchedules',{}).get(source_id)
                    if schedule:schedule.update(enabled=False,nextRun=None)
                    for task in commodity.get('collections',[]):
                        if task['source']==source_id:task.pop('databaseCheckpoint',None)
        return dict(id=identifier)
    if action=='database_connection_delete':
        identifier=item.get('id')
        if identifier not in data.get('databaseConnections',{}):raise ValueError('数据库连接不存在')
        if any(config.get('connectionId')==identifier for commodity in commodities for config in commodity.get('customInterfaces',{}).values()):
            raise ValueError('连接仍被采集任务引用，请先编辑或删除相关采集任务')
        del data['databaseConnections'][identifier]
        return
    if action=='commodity':
        code,name = commodity_text(item.get('code'),64),commodity_text(item.get('name'),100)
        if any(c['code'].casefold()==code.casefold() for c in commodities):
            raise ValueError('商品代码已存在')
        commodities.append(dict(code=code,name=name,unit=commodity_text(item.get('unit'),40),
                                enabled=True,factors=[],rows=[],collection=None))
        return
    if action=='toggle':
        model = next((m for m in models if m['id']==item['id']),None)
        if model is None:
            raise ValueError('模型不存在')
        model['enabled'] = not model['enabled']
        return
    commodity = next((c for c in commodities if c['code']==cmd.get('code')),None)
    if commodity is None:
        raise ValueError('商品不存在')
    if action=='custom_interface':
        identifier=item.get('id')
        configs=commodity.get('customInterfaces',{})
        if identifier and identifier not in configs:
            raise ValueError('自定义接口不存在')
        if not identifier and len(configs)>=20:raise ValueError('每个商品最多配置20个自定义接口')
        config=custom_collection.validate(item.get('config'),commodity,configs.get(identifier))
        if config.get('kind')=='database' and config['connectionId'] not in data.get('databaseConnections',{}):
            raise ValueError('数据库连接不存在，请先保存连接')
        if any(saved['name']==config['name'] and key!=identifier for key,saved in configs.items()):
            raise ValueError('当前商品已存在同名自定义接口')
        identifier=identifier or custom_collection.PREFIX+uuid.uuid4().hex
        commodity['customInterfaces']=configs
        configs[identifier]=config
        tasks=commodity.setdefault('collections',[])
        tasks[:]=[task for task in tasks if task['source']!=identifier]
        tasks.append(dict(source=identifier,fields=list(config['mapping'])))
        schedule=commodity.get('collectionSchedules',{}).get(identifier)
        if schedule:schedule.update(enabled=False,nextRun=None)
        return dict(id=identifier)
    if action=='custom_interface_delete':
        identifier=item.get('id')
        if identifier not in commodity.get('customInterfaces',{}):raise ValueError('自定义接口不存在')
        del commodity['customInterfaces'][identifier]
        commodity['collections']=[task for task in commodity.get('collections',[]) if task['source']!=identifier]
        commodity.get('collectionSchedules',{}).pop(identifier,None)
        return
    if action=='commodity_edit':
        if item.get('code',commodity['code'])!=commodity['code']:
            raise ValueError('商品代码创建后不可修改')
        name,unit=commodity_text(item.get('name'),100),commodity_text(item.get('unit'),40)
        linked = [model for model in models+data.get('archivedCandidates',[])
                  if model['commodityCode']==commodity['code']]
        if unit!=commodity['unit'] and (commodity['rows'] or linked):
            raise ValueError('已有行情或模型的商品不可直接修改价格单位')
        commodity.update(name=name,unit=unit)
        for model in linked:
            model['commodity']=name
        return
    if action=='commodity_toggle':
        if type(item.get('enabled')) is not bool:
            raise ValueError('商品状态无效')
        commodity['enabled']=item['enabled']
        return
    if action=='commodity_delete':
        if commodity['rows'] or any(model['commodityCode']==commodity['code']
                for model in models+data.get('archivedCandidates',[])):
            raise ValueError('已有行情或关联模型的商品不能删除，请停用商品')
        commodities.remove(commodity)
        return
    if action=='resolve_fred_differences':
        return resolve_fred_differences(data,commodity,item,collected)
    if action=='factor':
        code = item['code']
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}',code) or code in {'date','close','constructor','prototype'} or any(f['code']==code for f in commodity['factors']):
            raise ValueError('字段标识无效或已存在')
        if item['type'] not in ('数值','文本') or not item['name'].strip():
            raise ValueError('请输入字段名称和有效类型')
        commodity['factors'].append({**{k:str(item[k])[:150] for k in ('code','name','type','unit','source')},'custom':True})
    elif action=='rows':
        records = item['rows']
        existing = {r['date']:r for r in commodity['rows']}
        seen = set()
        for row in records:
            validated = validate_record(row,commodity)
            day = validated['date']
            if day in existing:
                if day in seen or any(k in existing[day] and existing[day][k] not in (None,'') and existing[day][k]!=v for k,v in validated.items()):
                    raise ValueError(f'日期重复或与已有记录冲突：{day}')
                existing[day].update(validated)
            else:
                commodity['rows'].append(validated)
                existing[day] = validated
            seen.add(day)
        commodity['rows'].sort(key=lambda r:r['date'])
    elif action=='collection_schedule':
        interface = item.get('interface')
        tasks = interface_tasks(commodity, interface)
        enabled, at, frequency = (item.get(key) for key in ('enabled','at','frequency'))
        if not interface_sources(commodity['code'], interface,commodity):
            raise ValueError('采集接口不存在')
        valid_clock = isinstance(at,str) and re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',at)
        if (type(enabled) is not bool or not isinstance(frequency,str)
            or frequency not in (*COLLECTION_CLOCK_FREQUENCIES,*COLLECTION_INTERVAL_MINUTES,'interval')
            or (frequency not in COLLECTION_INTERVAL_MINUTES and not valid_clock)):
            raise ValueError('请选择有效的采集时间和频率')
        if enabled and not tasks:
            raise ValueError('请先保存采集字段')
        schedules = commodity.setdefault('collectionSchedules', {})
        previous = schedules.get(interface, {})
        schedule = {**previous, 'enabled':enabled, 'at':at if valid_clock else previous.get('at','18:30'),
                    'frequency':frequency}
        now = dt.datetime.now(BEIJING)
        if frequency=='interval':
            value,unit = item.get('intervalValue'),item.get('intervalUnit')
            if type(value) is not int or not isinstance(unit,str) or unit not in COLLECTION_INTERVAL_UNITS:
                raise ValueError('采集间隔须为正整数，并选择分钟、小时或天')
            minutes = value*COLLECTION_INTERVAL_UNITS[unit]
            if not 1<=minutes<=MAX_COLLECTION_INTERVAL:
                raise ValueError('采集间隔须在 1 分钟至 30 天之间')
            anchor = previous.get('intervalAnchor')
            if not anchor or previous.get('frequency')!='interval' or previous.get('intervalMinutes')!=minutes or previous.get('at')!=at:
                hour, minute = map(int,at.split(':'))
                anchor = now.replace(hour=hour,minute=minute,second=0,microsecond=0).isoformat()
            schedule.update(intervalValue=value,intervalUnit=unit,intervalMinutes=minutes,intervalAnchor=anchor)
        else:
            for key in ('intervalValue','intervalUnit','intervalMinutes','intervalAnchor'):
                schedule.pop(key,None)
        schedule['nextRun'] = next_collection_run(schedule,now).isoformat() if enabled else None
        schedules[interface] = schedule
    elif action=='collection_interface':
        interface=item.get('interface')
        if not interface_sources(commodity['code'],interface,commodity) or not isinstance(item.get('sources'),dict):
            raise ValueError('采集接口配置无效')
        configs=item['sources']
        allowed=interface_sources(commodity['code'], interface,commodity)
        if set(configs)!=set(allowed) or not any(configs.values()):
            raise ValueError('至少选择一个可采字段')
        for source_id,fields in configs.items():
            source=allowed[source_id]
            if not isinstance(fields,list) or len(fields)!=len(set(fields)) or not set(fields)<=source['fields'].keys():
                raise ValueError('采集字段配置无效')
            if source['primary'] and fields and 'close' not in fields:
                raise ValueError('价格采集必须包含收盘价')
        tasks=commodity.setdefault('collections',[])
        previous={task['source']:task for task in tasks if task['source'] in allowed}
        tasks[:]=[task for task in tasks if task['source'] not in allowed]
        tasks.extend({**previous.get(source_id,{}),'source':source_id,'fields':fields}
                     for source_id,fields in configs.items() if fields)
    elif action=='collection':
        source_id=item['source']
        source=collection_sources(commodity).get(source_id)
        fields=item['fields']
        if source is None or source['code']!=commodity['code'] or not isinstance(fields,list) or len(fields)!=len(set(fields)) or not set(fields)<=source['fields'].keys():
            raise ValueError('采集来源或字段配置无效')
        if source['primary'] and fields and 'close' not in fields:
            raise ValueError('价格采集必须包含收盘价')
        tasks=commodity.setdefault('collections',[])
        task=next((task for task in tasks if task['source']==source_id),None)
        if not fields:
            if task: tasks.remove(task)
        elif task:
            task['fields']=fields
        else:
            tasks.append(dict(source=source_id,fields=fields))
    elif action=='collect':
        source_id=item['source']
        source=collection_sources(commodity).get(source_id)
        task=next((task for task in commodity.get('collections',[]) if task['source']==source_id),None)
        if source is None or source['code']!=commodity['code'] or task is None or collected is None:
            raise ValueError('请先配置可用的采集来源')
        return apply_collected(commodity,task,source,collected)
    elif action=='register':
        name,version = item['name'].strip(),item['version'].strip()
        if not name or not version or any(m['name']==name and m['version']==version and m['commodityCode']==commodity['code'] for m in models):
            raise ValueError('请填写模型名称和唯一版本')
        artifact = validate_linear(item['artifact'],commodity)
        models.append(dict(id=str(uuid.uuid4()),name=name,version=version,commodity=commodity['name'],commodityCode=commodity['code'],
                           algorithm='线性模型',features=artifact['features'],mae='未评估',file=item['file'],status='已登记 · 未评估',enabled=False,artifact=artifact))
    else:
        raise ValueError('操作不存在')


@lru_cache(maxsize=32)
def federal_holidays(year):
    def nth(month, weekday, n):
        first = dt.date(year, month, 1)
        return first + dt.timedelta(days=(weekday-first.weekday())%7+7*(n-1))

    holidays = {nth(1,0,3), nth(2,0,3), nth(9,0,1), nth(10,0,2), nth(11,3,4)}
    last = dt.date(year, 5, 31)
    holidays.add(last-dt.timedelta(days=last.weekday()))
    for month, day in [(1,1),(6,19),(7,4),(11,11),(12,25)]:
        holiday = dt.date(year, month, day)
        shift = {5:-1, 6:1}.get(holiday.weekday(), 0)
        holidays.add(holiday+dt.timedelta(days=shift))
    return holidays


def fred_available_date(series, observed):
    # Match the conservative publication lag used to build the silver dataset.
    def next_business(day):
        while (day.weekday() >= 5 or day in federal_holidays(day.year)
               or day in federal_holidays(day.year+1)):
            day += dt.timedelta(days=1)
        return day

    if series in ('DTWEXBGS', 'DEXCHUS'):
        release = next_business(observed + dt.timedelta(days=7-observed.weekday()))
        return release + dt.timedelta(days=2)
    tomorrow = next_business(observed+dt.timedelta(days=1))
    return next_business(tomorrow+dt.timedelta(days=1)) + dt.timedelta(days=1)


def sugar_fred_available_date(series, observed):
    # First eligible trading date under the existing white sugar dataset's strict alignment.
    if series=='PSUGAISAUSDM':
        end = observed.replace(day=calendar.monthrange(observed.year,observed.month)[1])
        return end+dt.timedelta(days=46)
    if series in ('DEXCHUS','DEXBZUS'):
        return observed+dt.timedelta(days=11-observed.weekday())
    return observed+dt.timedelta(days=8)


def parse_fred(body, series, available_date=fred_available_date):
    series = {key.removesuffix('_change') for key in series}
    payload = io.BytesIO(body)
    if zipfile.is_zipfile(payload):
        with zipfile.ZipFile(payload) as archive:
            tables = [archive.read(item).decode('utf-8-sig') for item in archive.infolist()
                      if item.filename.endswith('.csv') and item.file_size < 3_000_000]
    else:
        tables = [body.decode('utf-8-sig')]
    by_series = {key:{} for key in series}
    for table in tables:
        reader = csv.DictReader(io.StringIO(table))
        keys = set(series).intersection(reader.fieldnames or [])
        for row in reader:
            stamp = row.get('observation_date') or row.get('DATE')
            if not stamp:
                continue
            for key in keys:
                if row[key] in (None, '', '.'):
                    continue
                by_series[key][stamp] = number(row[key])
    if any(not values for values in by_series.values()):
        raise ValueError('FRED 返回的数据缺少预设指标')
    observations={}
    for key,values in by_series.items():
        previous=None
        for stamp,value in sorted(values.items()):
            day=available_date(key,dt.date.fromisoformat(stamp)).isoformat()
            row=observations.setdefault(day,{'d':day})
            row[key]=value
            if previous is not None:
                if key=='DFII10':
                    row[key+'_change']=value-previous
                elif key in ('DTWEXBGS','DEXCHUS') and previous:
                    row[key+'_change']=value/previous-1
            previous=value
    return [observations[day] for day in sorted(observations)]


def collect(source, commodity=None, fields=None, *, probe=False):
    if source.get('custom'):
        if source['config'].get('kind')=='database':
            connection=source.get('databaseConnection')
            if not connection:raise ValueError('数据库连接不存在')
            task=deepcopy(next((task for task in (commodity or {}).get('collections',[]) if task['source']==source['interface']),{}))
            task['_knownDates']=[row['date'] for row in (commodity or {}).get('rows',[])]
            return database_collection.collect(source['config'],connection,task)
        return custom_collection.collect(source['config'])
    if source.get('interface')=='SHFE_INVENTORY':
        return collect_inventory(commodity['rows'],fields or list(source['fields']),probe=probe)
    if source.get('interface')=='CZCE_RECEIPTS':
        return collect_receipts(commodity['rows'],fields or list(source['fields']),probe=probe)
    if source.get('interface')=='NASA_POWER':
        return collect_weather(commodity['rows'],fields or list(source['fields']),probe=probe)
    if source.get('interface') == 'FRED_MACRO':
        sugar = source['code']=='SR'
        series = source['mapping'].values()
        url = sugar_fred_url(series) if sugar else FRED_URL
        req = urllib.request.Request(url, headers={'User-Agent':'Mozilla/5.0'})
        try:
            with urllib.request.urlopen(req, timeout=8) as response:
                body = response.read(3_000_000)
        except OSError as error:
            curl = shutil.which('curl.exe')
            if not curl:
                raise
            try:
                body = subprocess.run([curl, '--fail', '--silent', '--show-error', '--location',
                                       '--max-time', '15', '--max-filesize', '3000000', url],
                                      check=True, capture_output=True, timeout=17).stdout
            except (subprocess.SubprocessError, OSError) as fallback_error:
                raise OSError(f'FRED 下载失败：{error}') from fallback_error
        return parse_fred(body, series, sugar_fred_available_date if sugar else fred_available_date)
    request = urllib.request.Request(source_url(source['symbol']),headers={'User-Agent':'Mozilla/5.0','Referer':'https://finance.sina.com.cn/'})
    with urllib.request.urlopen(request,timeout=12) as response:
        body = response.read(3_000_000).decode('utf-8-sig')
    start,end = body.find('(['),body.rfind('])')
    if start<0 or end<start:
        raise ValueError('采集来源返回了未知格式')
    records = json.loads(body[start+1:end+1])
    if not isinstance(records,list) or not records:
        raise ValueError('采集来源未返回数据')
    if not all(isinstance(row,dict) and 'd' in row and all(field in row for field in source['mapping'].values()) for row in records):
        raise ValueError('采集来源字段与预设映射不符')
    records.sort(key=lambda row:row['d'])
    return records


def evaluate(model, values):
    if model.get('kind')=='gradient_boosting':
        result = model['intercept']
        for tree in model['trees']:
            node = 0
            while tree['children_left'][node]!=-1:
                feature = tree['feature'][node]
                node = tree['children_left'][node] if values[feature]<=tree['threshold'][node] else tree['children_right'][node]
            result += model['learning_rate']*tree['value'][node]
        return result
    if model.get('kind')=='random_forest':
        total = 0.0
        for tree in model['trees']:
            node = 0
            while tree['children_left'][node]!=-1:
                feature = tree['feature'][node]
                node = tree['children_left'][node] if values[feature]<=tree['threshold'][node] else tree['children_right'][node]
            total += tree['value'][node]
        return total/len(model['trees'])
    if model.get('kind')=='svr_rbf':
        scaled = [(value-mean)/scale for value,mean,scale in zip(values,model['mean'],model['scale'])]
        total = model['intercept']
        for weight,vector in zip(model['dual_coef'],model['support_vectors']):
            distance = math.fsum((value-support)**2 for value,support in zip(scaled,vector))
            total += weight*math.exp(-model['gamma']*distance)
        return total
    if 'trees' not in model:
        return model['intercept'] + math.fsum(w*x for w,x in zip(model['weights'],values))
    def f32(n):
        return struct.unpack('f',struct.pack('f',n))[0]
    values = list(map(f32,values))
    result = f32(model['intercept'])
    for tree in model['trees']:
        node = 0
        while tree['left_children'][node]!=-1:
            value = values[tree['split_indices'][node]]
            direction = 'left_children' if value < f32(tree['split_conditions'][node]) else 'right_children'
            node = tree[direction][node]
        result = f32(result+f32(tree['split_conditions'][node]))
    return result


def prediction_context(data, model_id, day=''):
    model = next((m for m in data['models'] if m['id']==model_id and m['enabled']),None)
    if model is None:
        raise ValueError('请先在模型管理中启用该模型')
    artifact = model['artifact']
    commodity = next(c for c in data['commodities'] if c['code']==model['commodityCode'])
    if commodity.get('enabled') is False:
        raise ValueError('该商品已停用，请先在大宗商品管理中启用')
    row = next((r for r in commodity['rows'] if r['date']==day),None) if day else max(
        (r for r in commodity['rows'] if all(r.get(k) not in (None,'') for k in artifact['features'])),
        key=lambda r:r['date'],default=None)
    if row is None:
        raise ValueError('没有该模型可用的完整样本')
    missing = [k for k in artifact['features'] if row.get(k) in (None,'')]
    if missing:
        raise ValueError(f"{row['date']} 缺少模型输入：{', '.join(missing)}")
    return model, commodity, row


def model_input_status(commodity, artifact):
    latest = max(commodity['rows'],key=lambda row:row['date'],default=None)
    complete = max((row['date'] for row in commodity['rows']
                    if all(row.get(key) not in (None,'') for key in artifact['features'])),default=None)
    missing = [key for key in artifact['features'] if latest is None or latest.get(key) in (None,'')]
    return dict(latestPriceDate=latest['date'] if latest else None,sampleDate=complete,
                missingFields=missing,
                automaticCollection=any(schedule.get('enabled') for schedule in commodity.get('collectionSchedules',{}).values()))


def predict(data, query):
    model_id = query.get('model',[''])[0]
    day = query.get('date',[''])[0]
    target = query.get('target',[''])[0]
    period = query.get('period',[''])[0]
    if day and (target or period=='target'):
        raise ValueError('请分别使用样本日期和目标日期进行预测')
    model, commodity, row = prediction_context(data,model_id,day)
    artifact = model['artifact']
    value = evaluate(artifact,[number(row[k]) for k in artifact['features']])
    result = dict(date=row['date'],model=model['name'],value=value,close=row['close'],
                  unit=commodity['unit'],trainingCutoff=artifact.get('training_cutoff'),
                  inputStatus=model_input_status(commodity,artifact))
    if period or target:
        result.update(prediction_series(commodity, artifact, row['date'], period, value,target))
    return result


def next_simulated_inputs(code, inputs, prices):
    """Advance own-price inputs while holding unavailable future factors fixed."""
    previous, close = prices[-2:]
    ratio = close/previous
    updates = {'close':close}
    if code=='AG0':
        for field in ('X_白银开盘价','X_白银最高价','X_白银最低价'):
            if inputs.get(field) not in (None,''):
                updates[field] = number(inputs[field])*ratio
        updates['X_白银收盘价'] = close
        updates.update(silver_price_indicators(prices))
        if 'X_白银最高价' in updates and 'X_白银最低价' in updates:
            updates['X_白银日内振幅'] = (updates['X_白银最高价']-updates['X_白银最低价'])/previous
        if inputs.get('X_黄金收盘价') not in (None,''):
            updates['X_金银比'] = 1000*number(inputs['X_黄金收盘价'])/close
        for field in ('X_白银成交量日变化','X_白银持仓量日变化','X_黄金1日涨跌幅','X_铜1日涨跌幅',
                      'X_美元指数观测变化','X_实际利率观测变化','X_汇率观测变化',
                      'shfe_ag_receipts_change_kg','shfe_ag_weekly_registered_change_kg'):
            updates[field] = 0
    elif code=='SR':
        for field in ('open','high','low','settlement'):
            if inputs.get(field) not in (None,''):
                updates[field] = number(inputs[field])*ratio
        updates['sr_ret1'] = 100*(ratio-1)
        for window in (5,20):
            if len(prices)>=window:
                updates[f'sr_ma{window}'] = sum(prices[-window:])/window
        updates['sr_receipts_change'] = 0
    elif code=='H2SO4_98':
        updates['price_change'] = close-previous
        updates['price_change_pct'] = 100*(ratio-1)
    return {**inputs,**updates}


def forecast_timeline(ordered, end, periodic, horizon):
    target = dt.date.fromisoformat(ordered[end]['date'])
    for step in range(1,horizon+1):
        actual = ordered[end+step] if end+step<len(ordered) else None
        if actual:
            target = dt.date.fromisoformat(actual['date'])
        elif periodic:
            if target.day<10:
                target = target.replace(day=10)
            elif target.day<20:
                target = target.replace(day=20)
            else:
                month_end = (target.replace(day=28)+dt.timedelta(days=4)).replace(day=1)-dt.timedelta(days=1)
                target = month_end if target<month_end else (month_end+dt.timedelta(days=1)).replace(day=10)
        else:
            target += dt.timedelta(days=1)
            while target.weekday()>=5:
                target += dt.timedelta(days=1)
        yield target.isoformat(), actual


def selectable_forecast_dates(timeline):
    today = dt.datetime.now(BEIJING).date().isoformat()
    return {day:step for step,(day,actual) in enumerate(timeline,1) if day>=today and actual is None}


def forecast_target_horizon(periodic):
    return 6 if periodic else 20


def forecast_targets(data, model_id):
    _, commodity, row = prediction_context(data,model_id)
    ordered = sorted(commodity['rows'],key=lambda item:item['date'])
    end = next(i for i,item in enumerate(ordered) if item['date']==row['date'])
    periodic = commodity['code']=='H2SO4_98'
    timeline = forecast_timeline(ordered,end,periodic,forecast_target_horizon(periodic))
    return dict(sampleDate=row['date'], dates=list(selectable_forecast_dates(timeline)))


def historical_price_scenario(ordered, end, points, span):
    """Replay a past continuation matched only on its preceding price returns.

    This is an illustrative scenario, separate from the model forecast. Use a
    fixed span so changing the selected target never changes the shared prefix.
    All source prices, including the continuation, must be known at the sample.
    """
    projected = [point for point in points if point['projected']]
    lookback = 20
    if len(projected)<2 or end<lookback+span:
        return None
    prices = [number(row['close']) for row in ordered[:end+1]]
    returns = [None]+[math.log(close/previous) if close>0 and previous>0 else None
                      for previous,close in zip(prices,prices[1:])]
    recent = returns[end-lookback+1:end+1]
    if any(value is None for value in recent):
        return None
    volatility = stdev(recent)
    if volatility<1e-10:
        return None
    candidates = []
    for anchor in range(max(lookback,end-252),end-span+1):
        context = returns[anchor-lookback+1:anchor+1]
        continuation = returns[anchor+1:anchor+span+1]
        if any(value is None for value in context+continuation):
            continue
        source_volatility = stdev(context)
        if source_volatility<1e-10:
            continue
        distance = (math.fsum((a-b)**2 for a,b in zip(context,recent))
                    /lookback/volatility**2+math.log(source_volatility/volatility)**2)
        candidates.append((distance,-anchor,source_volatility))
    if not candidates:
        return None
    _, negative_anchor, source_volatility = min(candidates)
    anchor = -negative_anchor
    scale = min(2.0,max(0.5,volatility/source_volatility))
    # Rebase an observed historical price path, with no random or forced turns.
    scenario = []
    cumulative = 0.0
    for step in range(1,len(projected)+1):
        cumulative += returns[anchor+step]*scale
        if abs(cumulative)>40:
            return None
        value = prices[-1]*math.exp(cumulative)
        if not math.isfinite(value) or not 0<value<=1e20:
            return None
        scenario.append(value)
    for point,value in zip(projected,scenario):
        point['scenario'] = value
    return dict(method='historical_analogue_v1',
                sourceStart=ordered[anchor+1]['date'],
                sourceEnd=ordered[anchor+len(projected)]['date'],
                matchedThrough=ordered[anchor]['date'],
                lookback=lookback,volatilityScale=scale)


def prediction_series(commodity, artifact, sample, period, day_prediction, target_date=''):
    periodic = commodity['code']=='H2SO4_98'
    periods = {'period':(1,20)} if periodic else {'day':(1,20), 'week':(5,45), 'month':(20,90)}
    ordered = sorted(commodity['rows'], key=lambda row:row['date'])
    end = next(i for i,row in enumerate(ordered) if row['date']==sample)
    if target_date or period=='target':
        maximum = forecast_target_horizon(periodic)
        choices = selectable_forecast_dates(forecast_timeline(ordered,end,periodic,maximum))
        if not choices:
            raise ValueError('当前样本推算范围内暂无可选目标日期，请先更新商品数据')
        target_date = target_date or next(iter(choices))
        horizon = choices.get(target_date)
        if horizon is None:
            raise ValueError('请选择日历内尚无实际价格的预测目标日期')
        window = 20 if horizon==1 else 45 if horizon<=5 else 90
    else:
        if period not in periods:
            raise ValueError('该商品不支持所选预测周期')
        horizon, window = periods[period]
    def next_price(row):
        if any(row.get(key) in (None,'') for key in artifact['features']):
            return None
        return evaluate(artifact,[number(row[key]) for key in artifact['features']])

    points = [dict(date=ordered[i]['date'], actual=number(ordered[i]['close']),
                   forecast=next_price(ordered[i-1]) if i else None, projected=False)
              for i in range(max(0,end-window+1),end+1)]
    inputs = ordered[end]
    history = [number(row['close']) for row in ordered[max(0,end-20):end+1]]
    if horizon>1 and any(price<=0 for price in history):
        raise ValueError('样本及最近历史价格必须大于零才可滚动预测')
    forecast = day_prediction
    for steps,(target,actual) in enumerate(forecast_timeline(ordered,end,periodic,horizon),1):
        if forecast is None or not math.isfinite(forecast) or forecast<=0:
            raise ValueError(f'第 {steps} 期的模型预测无效，无法继续滚动预测')
        points.append(dict(date=target, actual=actual['close'] if actual else None,
                           forecast=forecast, projected=True, estimatedDate=actual is None))
        if steps<horizon:
            history.append(forecast)
            inputs = next_simulated_inputs(commodity['code'],inputs,history)
            forecast = next_price(inputs)
    latest = points[-1]
    scenario = historical_price_scenario(ordered,end,points,forecast_target_horizon(periodic))
    return dict(value=latest['forecast'], targetDate=latest['date'],
                estimatedDate=latest['estimatedDate'], points=points, scenario=scenario)


def record_forecast(db, data, cmd, now):
    query = {key: [cmd.get(key, '')] for key in ('model', 'date', 'period', 'target')}
    if not all(isinstance(value[0], str) for value in query.values()) or not (query['period'][0] or query['target'][0]):
        raise ValueError('请选择有效模型、样本日期和预测周期')
    model_id = query['model'][0]
    result = predict(data, query)
    period = 'target' if query['target'][0] else query['period'][0]
    model = next(m for m in data['models'] if m['id'] == model_id and m['enabled'])
    issued_at, issued_date = now.isoformat(timespec='seconds'), now.date().isoformat()
    saved = []
    for point in result['points']:
        if point['projected']:
            historical = point['actual'] is not None or point['date'] <= issued_date
            saved.append((model['commodityCode'], result['unit'], model_id, model['name'], model['version'],
                          issued_at, result['date'], period, point['date'], point['estimatedDate'],
                          point['forecast'], historical, point['actual']))
    db.executemany('''INSERT INTO forecast_records
        (commodity_code, unit, model_id, model_name, model_version, issued_at, sample_date, period,
         target_date, estimated_date, forecast, historical, actual)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)''', saved)
    return result


def reconcile_forecasts(db, commodity):
    code = commodity['code']
    pending = {target for target, in db.execute('''
        SELECT DISTINCT target_date FROM forecast_records
        WHERE commodity_code=? AND actual IS NULL''', (code,))}
    if pending:
        now = dt.datetime.now(BEIJING).isoformat(timespec='seconds')
        db.executemany('''UPDATE forecast_records SET actual=?, reconciled_at=?
            WHERE commodity_code=? AND target_date=? AND actual IS NULL''',
            ((row['close'], now, code, row['date']) for row in commodity['rows']
             if row['date'] in pending and row.get('close') is not None))


def forecast_records_page(db, query):
    code = query.get('code', [''])[0]
    before = int(query.get('before', ['0'])[0])
    db.row_factory = sqlite3.Row
    rows = db.execute('''SELECT id, unit, model_name, model_version, issued_at, sample_date, period,
        target_date, estimated_date, forecast, historical, actual, reconciled_at,
        ABS(forecast-actual) AS absolute_error
        FROM forecast_records WHERE commodity_code=? AND id<=? ORDER BY id DESC LIMIT 21''',
        (code, before or 9223372036854775807)).fetchall()
    return dict(records=[dict(row) for row in rows[:20]], nextBefore=rows[20]['id'] if len(rows)>20 else None)


def record_collection_log(db, run, result=None, error=''):
    if run is None:
        return
    result = result or {}
    finished = dt.datetime.now(BEIJING)
    status = 'failed' if error else 'warning' if result.get('conflicts',0) else 'success'
    db.execute('''INSERT INTO collection_logs
        (commodity_code,interface,source,trigger,started_at,finished_at,duration_seconds,status,
         fetched,matched,added,updated,conflicts,source_latest,error)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
        (run['code'],run['interface'],run.get('source',''),run['trigger'],run['started'].isoformat(),
         finished.isoformat(),max(0,(finished-run['started']).total_seconds()),status,
         *(int(result.get(key,0)) for key in ('fetched','matched','added','updated','conflicts')),
         result.get('sourceLatest'),str(error)[:1000]))


def failed_collection_log(run, error):
    if run is not None:
        with connect() as db:
            record_collection_log(db,run,error=str(error) or type(error).__name__)


def collection_logs_page(db, query):
    code = query.get('code',[''])[0]
    interface = query.get('interface',[''])[0]
    status = query.get('status',[''])[0]
    before = int(query.get('before',['0'])[0])
    if not code or (interface not in COLLECTION_INTERFACES and not custom_collection.is_custom(interface)) or before<0 or status not in ('','success','warning','failed'):
        raise ValueError('请选择有效的商品、采集接口和日志筛选条件')
    db.row_factory = sqlite3.Row
    rows = db.execute('''SELECT * FROM collection_logs
        WHERE commodity_code=? AND interface=? AND id<=? AND (?='' OR status=?)
        ORDER BY id DESC LIMIT 21''',
        (code,interface,before or 9223372036854775807,status,status)).fetchall()
    return dict(records=[dict(row) for row in rows[:20]],nextBefore=rows[20]['id'] if len(rows)>20 else None)


def next_collection_run(schedule, now):
    now = now.astimezone(BEIJING)
    frequency = schedule['frequency']
    if frequency=='interval':
        anchor=dt.datetime.fromisoformat(schedule['intervalAnchor'])
        if now<anchor:
            return anchor
        interval=dt.timedelta(minutes=schedule['intervalMinutes'])
        return anchor+interval*((now-anchor)//interval+1)
    interval = COLLECTION_INTERVAL_MINUTES.get(frequency)
    if interval:
        midnight = now.replace(hour=0,minute=0,second=0,microsecond=0)
        minute = now.hour*60+now.minute
        return midnight+dt.timedelta(minutes=(minute//interval+1)*interval)
    hour, minute = map(int, schedule['at'].split(':'))
    run = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if run <= now:
        run += dt.timedelta(days=1)
    if frequency=='weekdays':
        while run.weekday() >= 5:
            run += dt.timedelta(days=1)
    return run


def run_due_collections(now):
    with connect() as db:
        _, snapshot = read(db)
    for commodity in snapshot['commodities']:
        if commodity.get('enabled') is False:
            continue
        schedules=commodity.get('collectionSchedules',{})
        order={'SINA_FUTURES_DAILY':0,'FRED_MACRO':1,'SHFE_INVENTORY':2}
        for interface, schedule in sorted(schedules.items(),key=lambda item:order.get(item[0],99)):
            if schedule['enabled'] and dt.datetime.fromisoformat(schedule['nextRun']) <= now:
                run_scheduled_collection(commodity, interface, schedule)


def run_scheduled_collection(commodity, interface, schedule):
    with connect() as db:
        _,latest=read(db)
    commodity=next((c for c in latest['commodities'] if c['code']==commodity['code']),None)
    if commodity is None or commodity.get('enabled') is False:
        return
    if commodity.get('collectionSchedules',{}).get(interface)!=schedule:
        return
    tasks = interface_tasks(commodity, interface)
    selected = {task['source']:task['fields'] for task in tasks}
    sources=collection_sources(commodity,latest.get('databaseConnections',{}))
    custom_snapshot=deepcopy(commodity.get('customInterfaces',{}).get(interface))
    run = dict(code=commodity['code'],interface=interface,trigger='scheduled',started=dt.datetime.now(BEIJING))
    records = {}
    # Fetch outside the write transaction so the app remains usable during downloads.
    try:
        if not tasks:
            raise ValueError('没有已配置的采集字段')
        records = {source:collect(sources[source],commodity,fields) for source,fields in selected.items()}
        failure = None
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        failure = str(error) or type(error).__name__

    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        version, data = read(db)
        current = next((c for c in data['commodities'] if c['code']==commodity['code']),None)
        if current is None:
            record_collection_log(db,run,error='商品已移除，本次结果未入库')
            return
        saved = current.get('collectionSchedules', {}).get(interface)
        current_tasks = interface_tasks(current, interface)
        if current.get('enabled') is False or saved != schedule or {task['source']:task['fields'] for task in current_tasks} != selected or current.get('customInterfaces',{}).get(interface)!=custom_snapshot:
            record_collection_log(db,run,error='商品状态或采集配置已变更，本次结果未入库')
            return
        totals = dict(added=0, updated=0, conflicts=0)
        results = []
        if failure is None:
            collected_commodity = deepcopy(current)
            try:
                for task in interface_tasks(collected_commodity, interface):
                    source = task['source']
                    result = apply_collected(collected_commodity, task, collection_sources(collected_commodity)[source], records[source])
                    results.append(result)
                    for key in totals:
                        totals[key] += result[key]
            except (ValueError, TypeError, KeyError) as error:
                failure = str(error) or type(error).__name__
            else:
                current.update(collected_commodity)
                saved = current['collectionSchedules'][interface]
                reconcile_forecasts(db, current)
        finished = dt.datetime.now(BEIJING)
        saved['lastRun'] = finished.isoformat()
        saved['lastResult'] = {'error':failure[:300]} if failure is not None else totals
        saved['nextRun'] = next_collection_run(saved, finished).isoformat()
        log_result = dict(fetched=sum(len(rows) for rows in records.values()))
        if failure is None:
            log_result.update(totals,matched=sum(result['matched'] for result in results),
                              sourceLatest=max((result['sourceLatest'] for result in results if result['sourceLatest']),default=None))
        record_collection_log(db,run,log_result,error=failure or '')
        db.execute('UPDATE workspace SET version=?,content=? WHERE id=1',
                   (version+1,json.dumps(data,ensure_ascii=False,allow_nan=False)))


def collection_scheduler():
    while True:
        try:
            run_due_collections(dt.datetime.now(BEIJING))
        except Exception:
            import traceback
            traceback.print_exc()
        threading.Event().wait(15)


def public_state(version,data):
    commodities = {commodity['code']:commodity for commodity in data['commodities']}
    public_commodities=deepcopy(data['commodities'])
    for commodity in public_commodities:
        if 'customInterfaces' in commodity:
            commodity['customInterfaces']={key:custom_collection.public_config(config) for key,config in commodity['customInterfaces'].items()}
    return dict(version=version, commodities=public_commodities, models=[{
                    **{k:v for k,v in model.items() if k!='artifact'},
                    'inputStatus':model_input_status(commodities[model['commodityCode']],model['artifact'])}
                    for model in data['models']],
                collectionSources=source_catalog(data),
                databaseConnections={key:database_collection.public_connection(config) for key,config in data.get('databaseConnections',{}).items()},
                databaseEngines=database_collection.driver_status())


def simulate(query):
    fields = ('purchase','quantity','sale','sales','processing','other')
    p,q,s,n,f,o = (number(query[k][0]) for k in fields)
    if min(p,q,s,n,f,o)<0:
        raise ValueError('经营参数不能为负数')
    revenue = s*n
    return [dict(change=i,revenue=revenue,cost=(p*(1+i)+f)*q+o,profit=revenue-(p*(1+i)+f)*q-o) for i in (0,0.05,-0.05)]


class LanHTTPServer(ThreadingHTTPServer):
    def __init__(self, address, handler, network):
        self.network = network
        super().__init__(address, handler)

    def verify_request(self, request, client_address):
        return IPv4Address(client_address[0]) in self.network


class Handler(BaseHTTPRequestHandler):
    @property
    def lan_request(self):
        return isinstance(self.server, LanHTTPServer)

    def valid_lan_host(self):
        host, port = self.server.server_address
        return self.headers.get('Host') in ({host, f'{host}:80'} if port==80 else {f'{host}:{port}'})

    def send_data(self,status,payload,media='application/json; charset=utf-8',*,filename=None):
        body = payload if isinstance(payload,bytes) else json.dumps(payload,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type',media)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        if filename is not None:
            fallback = re.sub(r'[^A-Za-z0-9._-]+', '_', filename)
            self.send_header('Content-Disposition',
                             f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{quote(filename, safe="")}')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        if self.lan_request and not self.valid_lan_host():
            return self.send_data(403,{'error':'请使用项目的内网地址访问'})
        if self.lan_request and url.path in ('/api/analysis-config','/api/model-export'):
            return self.send_data(403,{'error':'此功能需要在项目电脑上操作'})
        if url.path in ('/','/index.html'):
            page = (ROOT/'index.html').read_bytes()
            if self.lan_request:
                page = page.replace(b'<body>', b'<body data-lan>', 1)
            return self.send_data(200,page,'text/html; charset=utf-8')
        try:
            with connect() as db:
                if url.path=='/api/analysis-config':
                    return self.send_data(200,llm_analysis.public_config(llm_analysis.read_config(db)))
                if url.path=='/api/forecast-records':
                    return self.send_data(200,forecast_records_page(db,parse_qs(url.query)))
                if url.path=='/api/collection-logs':
                    return self.send_data(200,collection_logs_page(db,parse_qs(url.query)))
                version,data = read(db)
            if url.path=='/api/state':
                return self.send_data(200,public_state(version,data))
            if url.path=='/api/model-export':
                model_id = parse_qs(url.query).get('id', [''])[0]
                model = next((m for m in data['models'] if m['id'] == model_id), None)
                if model is None or not model.get('artifact'):
                    return self.send_data(404, {'error':'模型文件不存在'})
                artifact = dict(model['artifact'])
                artifact['metadata'] = {key: model[key] for key in
                                        ('id','name','version','algorithm','commodity','commodityCode')}
                filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', '_',
                                  f"{model['commodityCode']}-{model['name']}-{model['version']}")[:80] + '.json'
                return self.send_data(200, artifact, filename=filename)
            if url.path=='/api/collection-schedules':
                return self.send_data(200,{c['code']:c.get('collectionSchedules', {}) for c in data['commodities']})
            if url.path=='/api/collection-test':
                query=parse_qs(url.query)
                commodity=next((c for c in data['commodities'] if c['code']==query.get('code',[''])[0]),None)
                source=collection_sources(commodity,data.get('databaseConnections',{})).get(query.get('source',[''])[0])
                if source is None or source['code']!=query.get('code',[''])[0]:
                    raise ValueError('未知采集来源')
                commodity=next(c for c in data['commodities'] if c['code']==source['code'])
                records=collect(source,commodity,probe=True)
                last=records[-1] if records else {}
                return self.send_data(200,dict(source=query['source'][0],count=len(records),latest=last.get('d'),
                    sample={field:next((row[key] for row in reversed(records) if key in row), None)
                            for field,key in source['mapping'].items()}))
            if url.path=='/api/predict':
                return self.send_data(200,predict(data,parse_qs(url.query)))
            if url.path=='/api/forecast-targets':
                return self.send_data(200,forecast_targets(data,parse_qs(url.query).get('model',[''])[0]))
            if url.path=='/api/simulate':
                return self.send_data(200,simulate(parse_qs(url.query)))
            self.send_data(404,{'error':'路径不存在'})
        except (ValueError,TypeError,KeyError) as exc:
            self.send_data(400,{'error':str(exc)})
        except OSError as exc:
            self.send_data(502,{'error':f'采集源暂不可用：{exc}'})

    def do_POST(self):
        if self.lan_request and (not self.valid_lan_host() or self.path not in ('/api/predict','/api/actions','/api/custom-collection-test','/api/database-test','/api/database-tables','/api/database-columns')):
            return self.send_data(403,{'error':'此功能需要在项目电脑上操作'})
        if self.path not in ('/api/actions','/api/analysis-config','/api/llm-analysis','/api/predict','/api/custom-collection-test','/api/database-test','/api/database-tables','/api/database-columns'):
            return self.send_data(404,{'error':'路径不存在'})
        if self.headers.get_content_type()!='application/json' or self.headers.get('Origin') not in (None,f"http://{self.headers.get('Host')}"):
            return self.send_data(403,{'error':'仅接受同源页面 JSON 请求'})
        collection_run = None
        try:
            size = int(self.headers.get('Content-Length','0'))
            if not 0<size<=4_000_000:
                raise ValueError('请求大小超出限制')
            cmd = json.loads(self.rfile.read(size))
            if not isinstance(cmd,dict):
                raise ValueError('请求格式无效')
            if self.lan_request and self.path=='/api/actions' and cmd.get('action') not in (
                    'commodity','commodity_edit','commodity_toggle','commodity_delete',
                    'rows','factor','collection','collection_interface','collection_schedule',
                    'collect','resolve_fred_differences','custom_interface','custom_interface_delete','database_connection','database_connection_delete'):
                return self.send_data(403,{'error':'内网入口支持商品管理，模型及大模型配置请在项目电脑上操作'})
            if self.path in ('/api/database-test','/api/database-tables','/api/database-columns'):
                with connect() as db:version,state=read(db)
                if cmd.get('version')!=version:return self.send_data(409,{'error':'数据已更新，请刷新后重试'})
                identifier=cmd.get('id')
                previous=state.get('databaseConnections',{}).get(identifier)
                if identifier and previous is None:raise ValueError('数据库连接不存在')
                if self.path=='/api/database-test':
                    config=database_collection.validate_connection(cmd.get('config',previous),previous)
                    result=database_collection.test_connection(config)
                else:
                    if previous is None:raise ValueError('请先选择已保存的数据库连接')
                    result=database_collection.tables(previous) if self.path=='/api/database-tables' else database_collection.columns(previous,cmd.get('table'))
                return self.send_data(200,result)
            if self.path=='/api/custom-collection-test':
                with connect() as db:
                    version,state=read(db)
                if cmd.get('version')!=version:
                    return self.send_data(409,{'error':'数据已更新，请刷新后重试'})
                commodity=next((c for c in state['commodities'] if c['code']==cmd.get('code')),None)
                if commodity is None:raise ValueError('商品不存在')
                identifier=cmd.get('id')
                if identifier and identifier not in commodity.get('customInterfaces',{}):raise ValueError('自定义接口不存在')
                config=custom_collection.validate(cmd.get('config'),commodity,commodity.get('customInterfaces',{}).get(identifier))
                temporary=deepcopy(commodity)
                if config.get('kind')=='database':
                    for task in temporary.get('collections',[]):task.pop('databaseCheckpoint',None)
                source=custom_collection.source(identifier or 'preview',config,temporary)
                if config.get('kind')=='database':
                    source['databaseConnection']=state.get('databaseConnections',{}).get(config['connectionId'])
                records=collect(source,temporary)
                task=dict(source=identifier or 'preview',fields=list(config['mapping']))
                result=apply_collected(temporary,task,source,records)
                return self.send_data(200,dict(count=len(records),preview=records[:5],result=result,
                    latest=records[-1]['d'] if records else None))
            if self.path=='/api/predict':
                if self.lan_request:
                    with connect() as db:
                        _,data = read(db)
                    query = {key:[cmd.get(key,'')] for key in ('model','date','period','target')}
                    if not all(isinstance(value[0],str) for value in query.values()):
                        raise ValueError('预测请求格式无效')
                    return self.send_data(200,predict(data,query))
                issued_at = dt.datetime.now(BEIJING)
                with connect() as db:
                    db.execute('BEGIN IMMEDIATE')
                    _,data = read(db)
                    result = record_forecast(db, data, cmd, issued_at)
                return self.send_data(200,result)
            if self.path!='/api/actions':
                if urlsplit('http://'+self.headers.get('Host','')).hostname not in ('127.0.0.1','localhost','::1'):
                    return self.send_data(403,{'error':'大模型功能仅接受本地项目请求'})
                with connect() as db:
                    if self.path=='/api/analysis-config':
                        db.execute('BEGIN IMMEDIATE')
                        config=llm_analysis.save_config(db,cmd)
                    else:
                        config=llm_analysis.read_config(db)
                if self.path=='/api/analysis-config':
                    return self.send_data(200,config)
                return self.send_data(200,llm_analysis.generate(config,cmd))
            collected = None
            if cmd['action'] in ('collect','resolve_fred_differences'):
                with connect() as db:
                    current_version,state = read(db)
                if cmd['version']!=current_version:
                    return self.send_data(409,{'error':'数据已更新，请刷新后重试'})
                source_id=('AG0_FRED' if cmd['action']=='resolve_fred_differences'
                           else cmd.get('item',{}).get('source'))
                commodity=next((c for c in state['commodities'] if c['code']==cmd.get('code')),None)
                source=collection_sources(commodity,state.get('databaseConnections',{})).get(source_id)
                active=next((task for task in (commodity or {}).get('collections',[]) if task['source']==source_id),None)
                if source is None or commodity is None or source['code']!=commodity['code'] or active is None:
                    raise ValueError('请先配置可用的采集来源')
                if cmd['action']=='collect':
                    collection_run = dict(code=commodity['code'],source=source_id,
                        interface=source.get('interface','SINA_FUTURES_DAILY'),
                        trigger='manual',started=dt.datetime.now(BEIJING))
                collected = collect(source,commodity,active['fields'])
            with connect() as db:
                db.execute('BEGIN IMMEDIATE')
                version,data = read(db)
                if cmd['version']!=version:
                    record_collection_log(db,collection_run,error='数据在采集期间已更新，本次结果未入库，请重试')
                    return self.send_data(409,{'error':'数据已更新，请刷新后重试'})
                if cmd['action'] in ('commodity_delete','commodity_edit'):
                    has_records = db.execute('SELECT 1 FROM forecast_records WHERE commodity_code=? LIMIT 1',
                                             (cmd.get('code'),)).fetchone()
                    if has_records and cmd['action']=='commodity_delete':
                        raise ValueError('有关联预测记录的商品不能删除，请停用商品')
                    if has_records and cmd['action']=='commodity_edit':
                        commodity=next((c for c in data['commodities'] if c['code']==cmd.get('code')),None)
                        if commodity and cmd.get('item',{}).get('unit')!=commodity['unit']:
                            raise ValueError('有关联预测记录的商品不可修改价格单位')
                effect=apply(data,cmd,collected)
                if cmd['action'] in ('rows','collect'):
                    commodity=next(c for c in data['commodities'] if c['code']==cmd['code'])
                    reconcile_forecasts(db, commodity)
                db.execute('UPDATE workspace SET version=?,content=? WHERE id=1',(version+1,json.dumps(data,ensure_ascii=False,allow_nan=False)))
                result = public_state(version+1,data)
                if collected is not None:
                    result['collectionResult']=effect
                if collection_run is not None:
                    record_collection_log(db,collection_run,effect)
            collection_run = None
            self.send_data(200,result)
        except llm_analysis.AnalysisError as exc:
            self.send_data(502,{'error':str(exc)})
        except (ValueError,TypeError,KeyError,OverflowError) as exc:
            failed_collection_log(collection_run,exc)
            self.send_data(400,{'error':str(exc)})
        except (OSError,zipfile.BadZipFile) as exc:
            failed_collection_log(collection_run,exc)
            self.send_data(502,{'error':f'采集源暂不可用：{exc}'})


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=8780)
    parser.add_argument('--lan-host',type=IPv4Address)
    parser.add_argument('--lan-network',type=IPv4Network)
    args = parser.parse_args()
    if bool(args.lan_host)!=bool(args.lan_network) or (args.lan_host and
            (args.lan_host not in args.lan_network or not args.lan_network.is_private or args.lan_host.is_loopback)):
        parser.error('请同时指定内网 IPv4 地址及其所属的私有网段')
    initialize()
    with ExitStack() as stack:
        server = stack.enter_context(ThreadingHTTPServer(('127.0.0.1',args.port),Handler))
        addresses = [f'http://127.0.0.1:{args.port}']
        if args.lan_host:
            lan_address = str(args.lan_host)
            lan = stack.enter_context(LanHTTPServer((lan_address,args.port),Handler,args.lan_network))
            threading.Thread(target=lan.serve_forever,daemon=True).start()
            addresses.append(f'http://{lan_address}:{args.port}')
        threading.Thread(target=collection_scheduler,daemon=True).start()
        print(' · '.join(addresses),flush=True)
        server.serve_forever()
