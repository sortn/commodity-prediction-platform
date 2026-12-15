"""Reusable relational connections and parameterized table/view collection."""
from contextlib import contextmanager
from copy import deepcopy
import datetime as dt
from decimal import Decimal
import importlib
from ipaddress import ip_address
import json
from pathlib import Path
import re
import ssl
import sys

import custom_collection as custom

VENDOR=Path(__file__).resolve().parent/'vendor'
if str(VENDOR) not in sys.path:sys.path.insert(0,str(VENDOR))
ENGINES={'mysql':dict(name='MySQL',module='pymysql',port=3306),
         'postgresql':dict(name='PostgreSQL',module='pg8000.dbapi',port=5432),
         'sqlserver':dict(name='SQL Server',module='pymssql',port=1433)}


def identifier(value,qualified=False):
    value=custom.text(value,'数据库表或列名',128)
    parts=value.split('.') if qualified else [value]
    if not 1<=len(parts)<=2 or any(not re.fullmatch(r'[^\W\d][\w$]*',part,re.UNICODE) for part in parts):
        raise ValueError('表名和列名须由字母、汉字、数字、下划线组成；表名可带 schema.table')
    return value


def quote(value,engine,qualified=False):
    value=identifier(value,qualified)
    parts=value.split('.') if qualified else [value]
    left,right=('`','`') if engine=='mysql' else ('[',']') if engine=='sqlserver' else ('"','"')
    return '.'.join(left+part+right for part in parts)


def validate_connection(item,previous=None):
    if not isinstance(item,dict):raise ValueError('数据库连接配置无效')
    previous=previous or {}
    engine=item.get('engine')
    if engine not in ENGINES:raise ValueError('请选择MySQL、PostgreSQL或SQL Server')
    host=custom.text(item.get('host'),'数据库主机',253)
    if any(char in host for char in '/\\@?#') or not re.fullmatch(r'[\w.:-]+',host):raise ValueError('请填写主机名或IP，不要包含协议和路径')
    try:address=ip_address(host)
    except ValueError:address=None
    if address and (address.is_link_local or address.is_multicast or address.is_unspecified or address.is_reserved):
        raise ValueError('数据库主机地址无效')
    port=item.get('port',ENGINES[engine]['port'])
    if type(port) is not int or not 1<=port<=65535:raise ValueError('数据库端口无效')
    result=dict(name=custom.text(item.get('name'),'连接名称',100),engine=engine,host=host,port=port,
                database=custom.text(item.get('database'),'数据库名',128),
                username=custom.text(item.get('username'),'数据库账号',128),tls=item.get('tls',False))
    if type(result['tls']) is not bool:raise ValueError('加密设置无效')
    password=item.get('password')
    if password is None:
        if previous and all(previous.get(key)==result[key] for key in ('engine','host','port','database','username','tls')):
            password=previous.get('password','')
        elif previous.get('password'):
            raise ValueError('连接目标、账号或加密设置已变化，请重新填写密码')
        else:password=''
    if not isinstance(password,str) or len(password)>2000 or '\x00' in password:raise ValueError('数据库密码格式无效')
    result['password']=password
    return result


def public_connection(config):
    result=deepcopy(config);result['hasPassword']=bool(result.pop('password',''))
    return result


def driver_status():
    result=[]
    for key,info in ENGINES.items():
        try:importlib.import_module(info['module']);available=True
        except ImportError:available=False
        result.append(dict(id=key,name=info['name'],port=info['port'],available=available))
    return result


@contextmanager
def connect(config):
    connection=None
    try:
        try:driver=importlib.import_module(ENGINES[config['engine']]['module'])
        except ImportError:raise ValueError('项目缺少'+ENGINES[config['engine']]['name']+'驱动，请安装数据库采集依赖') from None
        engine=config['engine']
        if engine=='mysql':
            connection=driver.connect(host=config['host'],port=config['port'],user=config['username'],
                password=config['password'],database=config['database'],charset='utf8mb4',
                connect_timeout=8,read_timeout=15,write_timeout=15,autocommit=False,
                ssl=ssl.create_default_context() if config['tls'] else None)
        elif engine=='postgresql':
            connection=driver.connect(host=config['host'],port=config['port'],user=config['username'],
                password=config['password'],database=config['database'],timeout=15,
                ssl_context=ssl.create_default_context() if config['tls'] else False)
        else:
            connection=driver.connect(server=config['host'],port=str(config['port']),user=config['username'],
                password=config['password'],database=config['database'],login_timeout=8,timeout=15,
                charset='UTF-8',encryption='require' if config['tls'] else 'request',read_only=True)
        cursor=connection.cursor()
        try:
            if engine=='mysql':cursor.execute('SET SESSION TRANSACTION READ ONLY')
            elif engine=='postgresql':
                cursor.execute('SET TRANSACTION READ ONLY')
                cursor.execute('SET LOCAL statement_timeout = 15000')
            else:cursor.execute('SET LOCK_TIMEOUT 15000')
            yield cursor
        finally:cursor.close()
    except ValueError:raise
    except Exception:
        raise OSError('数据库连接或读取失败，请检查地址、端口、账号权限、表字段和网络；密码及查询参数不会回显') from None
    finally:
        if connection is not None:
            try:connection.rollback()
            except Exception:pass
            try:connection.close()
            except Exception:pass


def test_connection(config):
    with connect(config) as cursor:
        cursor.execute('SELECT 1')
        if not cursor.fetchone():raise ValueError('数据库未返回连接测试结果')
    return dict(success=True,engine=ENGINES[config['engine']]['name'])


def table_parts(table,config):
    identifier(table,True)
    if '.' in table:return table.split('.',1)
    return ('public' if config['engine']=='postgresql' else 'dbo' if config['engine']=='sqlserver' else config['database']),table


def tables(config):
    if config['engine']=='mysql':
        sql='SELECT TABLE_SCHEMA,TABLE_NAME,TABLE_TYPE FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME LIMIT 1001'
        params=(config['database'],)
    elif config['engine']=='postgresql':
        sql="SELECT table_schema,table_name,table_type FROM information_schema.tables WHERE table_catalog=%s AND table_schema NOT IN ('pg_catalog','information_schema') ORDER BY table_schema,table_name LIMIT 1001"
        params=(config['database'],)
    else:
        sql='SELECT TOP (1001) TABLE_SCHEMA,TABLE_NAME,TABLE_TYPE FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_CATALOG=%s ORDER BY TABLE_SCHEMA,TABLE_NAME'
        params=(config['database'],)
    with connect(config) as cursor:
        cursor.execute(sql,params);rows=cursor.fetchmany(1001)
    return dict(tables=[dict(value=f'{row[0]}.{row[1]}',schema=row[0],name=row[1],type=row[2]) for row in rows[:1000]],truncated=len(rows)>1000)


def columns(config,table):
    schema,name=table_parts(table,config)
    sql='SELECT COLUMN_NAME,DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s ORDER BY ORDINAL_POSITION'
    with connect(config) as cursor:
        cursor.execute(sql,(schema,name));rows=cursor.fetchmany(501)
    if not rows:raise ValueError('没有可读取的字段，请检查表、视图及账号权限')
    if len(rows)>500:raise ValueError('表字段超过500个，请建立只包含所需字段的视图')
    return dict(columns=[dict(name=row[0],type=row[1]) for row in rows])


def validate_source(config,commodity):
    fields=custom.validate_fields({**config,'dataPath':'','datePath':config.get('dateColumn','')},commodity)
    connection_id=config.get('connectionId')
    if not isinstance(connection_id,str) or not re.fullmatch('DB_[a-f0-9]{32}',connection_id):raise ValueError('请选择已保存的数据库连接')
    table=identifier(config.get('table'),True)
    date_column=identifier(config.get('dateColumn'))
    for rule in fields['mapping'].values():identifier(rule['path'])
    mode=config.get('mode','range')
    if mode not in ('range','incremental'):raise ValueError('请选择日期范围或增量读取')
    updated=config.get('updatedColumn','')
    if updated:identifier(updated)
    if mode=='incremental' and not updated:raise ValueError('增量采集必须选择更新时间字段')
    lookback=config.get('lookbackDays',7)
    if type(lookback) is not int or not 1<=lookback<=30:raise ValueError('回查天数须为1到30天')
    bounds={}
    for name in ('startDate','endDate'):
        value=config.get(name,'')
        if not isinstance(value,str):raise ValueError('查询日期须为日期字符串或留空')
        if value:
            try:dt.date.fromisoformat(value)
            except (ValueError,TypeError):raise ValueError('查询日期格式无效') from None
        bounds[name]=value
    if bounds['startDate'] and bounds['endDate'] and bounds['startDate']>bounds['endDate']:raise ValueError('开始日期不能晚于结束日期')
    filter_column=config.get('filterColumn','')
    if filter_column:identifier(filter_column)
    filter_value=custom.text(config.get('filterValue',''),'商品筛选值',200,empty=True)
    if bool(filter_column)!=bool(filter_value):raise ValueError('商品筛选字段和值须同时填写或同时留空')
    return dict(kind='database',name=custom.text(config.get('name'),'采集名称',100),connectionId=connection_id,
                table=table,dateColumn=date_column,mode=mode,updatedColumn=updated,lookbackDays=lookback,
                filterColumn=filter_column,filterValue=filter_value,**bounds,**fields)


def query_plan(config,connection,checkpoint=None):
    engine=connection['engine']
    fields=list(dict.fromkeys([config['dateColumn'],*(rule['path'] for rule in config['mapping'].values()),
                              *([config['updatedColumn']] if config['updatedColumn'] else [])]))
    quoted=', '.join(quote(field,engine) for field in fields)
    limit=custom.MAX_ROWS+1
    sql=f'SELECT {"TOP ("+str(limit)+") " if engine=="sqlserver" else ""}{quoted} FROM {quote(config["table"],engine,True)}'
    conditions=[];params=[]
    date_format=custom.FORMATS[config['dateFormat']]
    if config['startDate']:
        conditions.append(quote(config['dateColumn'],engine)+'>=%s')
        params.append(dt.date.fromisoformat(config['startDate']).strftime(date_format))
    end=dt.date.fromisoformat(config['endDate']) if config['endDate'] else dt.datetime.now(custom.BEIJING).date()
    conditions.append(quote(config['dateColumn'],engine)+'<%s')
    params.append((end+dt.timedelta(days=1)).strftime(date_format))
    if config['filterColumn']:
        conditions.append(quote(config['filterColumn'],engine)+'=%s');params.append(config['filterValue'])
    if config['mode']=='incremental' and checkpoint:
        try:since=dt.datetime.fromisoformat(checkpoint)-dt.timedelta(days=config['lookbackDays'])
        except (ValueError,TypeError):raise ValueError('增量水位无效，请编辑采集任务重置') from None
        conditions.append(quote(config['updatedColumn'],engine)+'>=%s');params.append(since)
    sql+=' WHERE '+' AND '.join(conditions)
    order=[config['updatedColumn']] if config['mode']=='incremental' else []
    if config['dateColumn'] not in order:order.append(config['dateColumn'])
    sql+=' ORDER BY '+', '.join(quote(field,engine) for field in order)
    if engine!='sqlserver':sql+=f' LIMIT {limit}'
    return sql,tuple(params)


class DatabaseRows(list):
    checkpoint=None


def collect(config,connection,task=None):
    plan,params=query_plan(config,connection,(task or {}).get('databaseCheckpoint'))
    with connect(connection) as cursor:
        cursor.execute(plan,params)
        names=[column[0] for column in cursor.description]
        values=cursor.fetchmany(custom.MAX_ROWS+1)
    if len(values)>custom.MAX_ROWS:raise ValueError('数据库查询超过10000条，请缩小日期范围；本次未入库且不会推进水位')
    payload=[]
    for row in values:
        result={}
        for key,value in zip(names,row):
            if isinstance(value,dt.datetime):value=value.isoformat(sep=' ')
            elif isinstance(value,dt.date):value=value.isoformat()
            elif isinstance(value,Decimal):value=str(value)
            elif isinstance(value,bytes):value=value.decode('utf-8')
            result[key]=value
        original=row[names.index(config['dateColumn'])]
        if isinstance(original,(dt.date,dt.datetime)):result[config['dateColumn']]=original.strftime(custom.FORMATS[config['dateFormat']])
        payload.append(result)
    try:size=len(json.dumps(payload,ensure_ascii=False,allow_nan=False).encode('utf-8'))
    except (TypeError,ValueError):raise ValueError('查询结果含不支持的类型，请在数据库视图中转换') from None
    if size>custom.MAX_BODY:raise ValueError('数据库查询结果超过3MB，请缩小日期范围')
    records=DatabaseRows(custom.normalize(payload,config))
    if config['mode']=='incremental':
        now=dt.datetime.now(custom.BEIJING)
        cutoff=now.date() if now.strftime('%H:%M')>=config['availableAfter'] else now.date()-dt.timedelta(days=1)
        known_dates=None if config['primary'] else set((task or {}).get('_knownDates',[]))
        candidates=[]
        for row in payload:
            day=dt.datetime.strptime(str(row[config['dateColumn']]),custom.FORMATS[config['dateFormat']]).date().isoformat()
            if day>cutoff.isoformat() or (known_dates is not None and day not in known_dates):continue
            stamp=row.get(config['updatedColumn'])
            if stamp is None:raise ValueError('更新时间字段不能为空')
            try:parsed=dt.datetime.fromisoformat(str(stamp))
            except ValueError:raise ValueError('更新时间须为日期时间类型或ISO日期时间字符串') from None
            if parsed.tzinfo is not None:raise ValueError('首版增量更新时间使用数据库本地时间，请通过视图转换为无时区日期时间')
            if parsed>now.replace(tzinfo=None):raise ValueError('源更新时间晚于当前北京时间，请检查数据库时区')
            candidates.append(parsed)
        previous=(task or {}).get('databaseCheckpoint')
        if previous:candidates.append(dt.datetime.fromisoformat(previous))
        if candidates:records.checkpoint=max(candidates).isoformat(sep=' ')
    return records
