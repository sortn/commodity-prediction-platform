"""Load silver warehouse reports published before each forecast sample."""
import datetime as dt
import html
import json
import re
import shutil
import subprocess
import urllib.request


SHFE_REPORT_BASE = 'https://www.shfe.com.cn/data/tradedata/future/'
DAILY = ('shfe_ag_receipts_kg', 'shfe_ag_receipts_change_kg')
WEEKLY = ('shfe_ag_weekly_registered_kg', 'shfe_ag_weekly_registered_change_kg')


def report_totals(body, weekly):
    text=body.decode('utf-8-sig')
    if text.lstrip().startswith('{'):
        rows=json.loads(text)['o_cursor']
        matches=[row for row in rows if str(row.get('VARID','')).strip().lower()=='ag'
                 and str(row.get('ROWSTATUS'))=='2' and str(row.get('WGHTUNIT'))=='1']
        if len(matches)!=1:
            raise ValueError('上期所报告缺少唯一的千克口径白银总计')
        row=matches[0]
        current,change=int(row['WRTWGHTS']),int(row['WRTCHANGE'])
        prior=int(row['PREWRTWGHTS']) if weekly else None
    else:
        start=re.search(r'>\s*白银\s*</div>\s*</td>\s*<td[^>]*>\s*<div[^>]*>\s*单位[：:]千克',text)
        if not start:
            raise ValueError('上期所报告缺少千克口径的白银段')
        fragment=text[start.end():text.index('</table>',start.end())]
        for line in re.findall(r'<tr\b[^>]*>(.*?)</tr>',fragment,re.S):
            cells=[html.unescape(re.sub('<[^>]*>','',cell)).strip()
                   for cell in re.findall(r'<td\b[^>]*>(.*?)</td>',line,re.S)]
            if cells and cells[0]=='总计':
                if weekly:
                    prior,current,change=map(int,cells[1:4])
                else:
                    current,change=map(int,cells[1:3])
                    prior=None
                break
        else:
            raise ValueError('上期所报告缺少白银总计行')
    if current<0 or (weekly and current-prior!=change):
        raise ValueError('上期所报告的白银库存总计不一致')
    return current,change


def download_report(day,weekly):
    short=day.replace('-','')
    kind='weeklystock' if weekly else 'dailystock'
    paths=(f'stockdata/{kind}_{short}/ZH/all.html',
           f'{"weeklydata" if weekly else "dailydata"}/{short}{kind}.dat')
    if day<'2025-01-01':
        paths=paths[::-1]
    error=None
    for path in paths:
        url=SHFE_REPORT_BASE+path
        request=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0'})
        try:
            try:
                with urllib.request.urlopen(request,timeout=6) as response:
                    body=response.read(1_500_000)
            except OSError:
                curl=shutil.which('curl.exe')
                if not curl:
                    raise
                body=subprocess.run([curl,'-fsSL','--max-time','8','--max-filesize','1500000',
                                     '-A','Mozilla/5.0',url],check=True,capture_output=True,timeout=10).stdout
            return report_totals(body,weekly)
        except (ValueError,KeyError,IndexError,OSError,subprocess.SubprocessError) as exc:
            error=exc
    raise OSError(f'上期所{"库存周报" if weekly else "仓单日报"} {day} 暂不可用') from error


def collect_inventory(rows,fields,*,probe=False):
    rows=sorted(rows,key=lambda row:row['date'])
    if len(rows)<2:
        raise ValueError('白银需要至少两个交易日才能对齐上期所报告')
    selected=set(fields)
    cache={}
    def get(day,weekly):
        key=day,weekly
        if key not in cache:
            try:
                cache[key]=download_report(day,weekly)
            except OSError:
                cache[key]=None
        return cache[key]

    records=[]
    current_week=None
    last_completed_week=None
    last_trade=None
    for row in rows:
        day=row['date']
        week=dt.date.fromisoformat(day).isocalendar()[:2]
        if week!=current_week:
            last_completed_week=last_trade
            current_week=week
        record={'d':day}
        for fields,report_day,weekly in ((DAILY,last_trade,False),(WEEKLY,last_completed_week,True)):
            wants=selected.intersection(fields)
            if report_day and wants and ((probe and row is rows[-1]) or
                                         (not probe and any(row.get(key) in (None,'') for key in wants))):
                totals=get(report_day,weekly)
                if totals is not None:
                    record.update((key,value) for key,value in zip(fields,totals) if key in wants)
        if len(record)>1:
            records.append(record)
        last_trade=day
    if not records and (probe or cache):
        raise OSError('没有取得匹配的上期所白银仓单或库存报告')
    return records
