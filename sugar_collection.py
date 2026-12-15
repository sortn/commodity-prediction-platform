"""Collect white sugar warehouse receipts and the configured production-region weather factors."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
import math
import re
from statistics import mean
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

CZCE_URL = 'https://www.czce.com.cn/cn/DFSStaticFiles/Future/'
POWER_URL = 'https://power.larc.nasa.gov/api/temporal/daily/point'
RECEIPTS = {'sr_receipts':'仓单数量','sr_receipts_change':'当日增减','sr_receipts_forecast':'有效预报'}
LOCATIONS = {'nanning': (22.82, 108.32), 'ribeirao': (-21.17, -47.81)}
WEATHER = {'rain7':'PRECTOTCORR','tmax7':'T2M_MAX'}


def download(url, timeout):
    request = Request(url, headers={'User-Agent':'Mozilla/5.0'})
    with urlopen(request, timeout=timeout) as response:
        return response.read(2_000_000)


def parse_receipts(raw, day):
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('gb18030')
    section = re.search(r'品种[：:]\s*白糖\s*SR[^\n]*' + day + r'[^\n]*\n(.*?)(?=\n\s*品种[：:]|\Z)', text, re.S)
    if not section:
        raise ValueError(f'{day} 郑商所仓单日报缺少白糖数据')
    lines = section[1].splitlines()
    header = next((line for line in lines if '仓单数量' in line and '当日增减' in line), '')
    totals = [line for line in lines if line.strip().startswith('总计')]
    names = [part.strip() for part in header.split('|')]
    values = [part.strip().replace(',','') for part in totals[0].split('|')] if len(totals)==1 else []
    if len(values)!=len(names) or not set(RECEIPTS.values())<=set(names):
        raise ValueError(f'{day} 郑商所白糖仓单日报总计格式不符')
    result = {field:int(values[names.index(column)]) for field,column in RECEIPTS.items()}
    if min(result['sr_receipts'],result['sr_receipts_forecast'])<0:
        raise ValueError(f'{day} 郑商所白糖仓单或有效预报小于零')
    return result


def collect_receipts(rows, fields, *, probe=False):
    ordered = sorted(rows,key=lambda row:row['date'])
    pairs = list(zip(ordered,ordered[1:]))
    missing = [(previous,current) for previous,current in pairs if any(current.get(field) in (None,'') for field in fields)]
    # Bound requests when a large import is missing receipts. The latest gaps take priority.
    selected = pairs[-4:] if probe else (missing[-20:] or pairs[-4:])

    def fetch(pair):
        previous,current = pair
        day = previous['date']
        url = f"{CZCE_URL}{day[:4]}/{day.replace('-','')}/FutureDataWhsheet.txt"
        try:
            raw = download(url,10)
        except HTTPError as error:
            if error.code==404:
                return None
            raise
        values = parse_receipts(raw,day)
        return dict(d=current['date'], **{field:values[field] for field in fields})

    with ThreadPoolExecutor(max_workers=4) as pool:
        records = [record for record in pool.map(fetch,selected) if record]
    if not records:
        raise ValueError('郑商所暂无可与白糖交易日匹配的仓单日报')
    return records


def weather_values(location, fields, days):
    stop = days[-1]-timedelta(days=5)
    start = days[0]-timedelta(days=11)
    lat, lon = LOCATIONS[location]
    metrics = {field:WEATHER[field.removeprefix(location+'_')] for field in fields}
    query = urlencode({'parameters':','.join(dict.fromkeys(metrics.values())),'community':'AG',
                       'latitude':lat,'longitude':lon,'start':start.strftime('%Y%m%d'),
                       'end':stop.strftime('%Y%m%d'),'format':'JSON','time-standard':'LST'})
    payload = json.loads(download(POWER_URL+'?'+query,25))
    parameters = payload['properties']['parameter']
    missing = payload['header']['fill_value']
    values = {}
    for day in days:
        dates = [(day-timedelta(days=i)).strftime('%Y%m%d') for i in range(11,4,-1)]
        record = {}
        for field,series in metrics.items():
            window = [parameters[series].get(key) for key in dates]
            if all(value is not None and value!=missing and math.isfinite(value) for value in window):
                if series=='PRECTOTCORR':
                    if min(window)>=0:
                        record[field] = math.fsum(window)
                else:
                    record[field] = mean(window)
        if record:
            values[day.isoformat()] = record
    return values


def collect_weather(rows, fields, *, probe=False):
    ordered = sorted(rows,key=lambda row:row['date'])
    missing = [row for row in ordered if any(row.get(field) in (None,'') for field in fields)]
    selected = ordered[-5:] if probe else (missing or ordered[-5:])
    if not selected:
        raise ValueError('请先采集白糖期货日线')
    days = [date.fromisoformat(row['date']) for row in selected]
    groups = [(location,[field for field in fields if field.startswith(location+'_')]) for location in LOCATIONS]
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(weather_values,location,selected_fields,days) for location,selected_fields in groups if selected_fields]
        record_sets = [task.result() for task in tasks]
    records = []
    for day in days:
        key = day.isoformat()
        factors = {field:value for records_by_day in record_sets for field,value in records_by_day.get(key,{}).items()}
        if factors:
            records.append(dict(d=key, **factors))
    if not records or set(fields)-{field for record in records for field in record}:
        raise ValueError('NASA POWER 暂无完整天气窗口，请在数据发布后重试')
    return records
