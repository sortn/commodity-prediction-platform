"""Declarative JSON collection, field normalization and non-destructive merging."""
from copy import deepcopy
import datetime as dt
import http.client
from ipaddress import ip_address
import json
import math
import re
import socket
import urllib.error
import urllib.request
from urllib.parse import urlsplit

PREFIX='CUSTOM_'
MAX_BODY=3_000_000
MAX_ROWS=10000
FORMATS={'iso':'%Y-%m-%d','compact':'%Y%m%d','slash':'%Y/%m/%d'}
BEIJING=dt.timezone(dt.timedelta(hours=8))


def is_custom(identifier):
    return isinstance(identifier,str) and re.fullmatch(r'CUSTOM_[a-f0-9]{32}',identifier) is not None


def text(value,name,limit,empty=False):
    if not isinstance(value,str) or len(value)>limit or any(ord(char)<32 for char in value):
        raise ValueError(f'{name}格式无效')
    value=value.strip()
    if not empty and not value:raise ValueError(f'请填写{name}')
    return value


def path_parts(path):
    path=text(path,'字段路径',200,empty=True)
    if not path:return []
    if not re.fullmatch(r'[^.\[\]\s]+(?:\[\d+\])*(?:\.[^.\[\]\s]+(?:\[\d+\])*)*',path):
        raise ValueError('字段路径仅支持点分隔和数组下标，例如 data.items 或 prices[0].close')
    return re.findall(r'([^.\[\]]+)|\[(\d+)\]',path)


def extract(value,path):
    try:
        for key,index in path_parts(path):
            value=value[int(index)] if index else value[key]
        return value
    except (KeyError,IndexError,TypeError):
        raise ValueError(f'返回数据缺少映射路径：{path}') from None


def numeric(value):
    if value is None or isinstance(value,(bool,list,dict)):
        raise ValueError('映射后的数值不能为空或为布尔值')
    try:result=float(value)
    except (TypeError,ValueError):raise ValueError('映射后的字段不是有效数值') from None
    if not math.isfinite(result) or abs(result)>1e20:raise ValueError('映射后的数值超出范围')
    return result


def validate_url(value):
    value=text(value,'接口地址',2000)
    parts=urlsplit(value)
    try:port=parts.port
    except ValueError:raise ValueError('接口端口无效') from None
    if parts.scheme not in ('http','https') or not parts.hostname or parts.username is not None or parts.password is not None or parts.fragment:
        raise ValueError('接口地址须为 HTTP/HTTPS，不支持用户名、密码或片段')
    if port is not None and not 1<=port<=65535:raise ValueError('接口端口无效')
    try:address=ip_address(parts.hostname)
    except ValueError:address=None
    if parts.hostname.lower() in ('localhost','metadata.google.internal') or (address and blocked_address(address)):
        raise ValueError('接口地址不能指向本机、链路本地或元数据服务')
    return value


def blocked_address(address):
    mapped=getattr(address,'ipv4_mapped',None)
    if mapped:return blocked_address(mapped)
    return address.is_loopback or address.is_link_local or address.is_multicast or address.is_unspecified or address.is_reserved


def validate(config,commodity,previous=None):
    if not isinstance(config,dict):raise ValueError('接口配置须为对象')
    if config.get('kind')=='database':
        import database_collection
        return database_collection.validate_source(config,commodity)
    if config.get('kind') not in (None,'http'):raise ValueError('采集来源类型无效')
    previous=previous or {}
    name=text(config.get('name'),'接口名称',100)
    url=validate_url(config.get('url'))
    method=config.get('method','GET')
    if method not in ('GET','POST'):raise ValueError('首版仅支持 GET 和 POST JSON 接口')
    headers=config.get('headers')
    if headers is None:
        if url!=previous.get('url') or method!=previous.get('method'):headers={}
        else:headers=previous.get('headers',{})
    if not isinstance(headers,dict) or len(headers)>20:raise ValueError('请求头须为不超过20项的 JSON 对象')
    forbidden={'host','content-length','transfer-encoding','connection','proxy-authorization','proxy-connection'}
    cleaned={}
    for key,value in headers.items():
        if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9!#$%&\x27*+.^_`|~-]{1,100}',key) or key.lower() in forbidden:
            raise ValueError('请求头名称无效或不能手动配置')
        if not isinstance(value,str) or len(value)>2000 or any(ord(char)<32 or ord(char)==127 for char in value):
            raise ValueError('请求头值无效')
        cleaned[key]=value
    body=config.get('body',None)
    if body is None and config.get('keepBody') is True and url==previous.get('url') and method==previous.get('method'):
        body=previous.get('body')
    if method=='GET' and body is not None:raise ValueError('GET 接口不能设置请求体')
    try:encoded=json.dumps(body,ensure_ascii=False,allow_nan=False)
    except (TypeError,ValueError):raise ValueError('请求体须为有效 JSON') from None
    if len(encoded)>50000:raise ValueError('请求体不能超过50KB')
    return dict(name=name,url=url,method=method,headers=cleaned,body=body,**validate_fields(config,commodity))


def validate_fields(config,commodity):
    data_path=text(config.get('dataPath',''),'列表路径',200,empty=True)
    date_path=text(config.get('datePath',''),'日期字段路径',200)
    path_parts(data_path);path_parts(date_path)
    date_format=config.get('dateFormat','iso')
    if date_format not in FORMATS:raise ValueError('请选择支持的日期格式')
    primary=config.get('primary')
    if type(primary) is not bool:raise ValueError('请选择行情采集或因子补齐')
    available_after=config.get('availableAfter','18:00')
    if not isinstance(available_after,str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',available_after):
        raise ValueError('当日数据可用时间格式须为 HH:MM')
    mapping=config.get('mapping')
    if not isinstance(mapping,dict) or not 1<=len(mapping)<=100:raise ValueError('请配置1到100个字段映射')
    definitions={field['code']:field for field in commodity['factors']}
    allowed=set(definitions)|{'close'}
    normalized={}
    for target,rule in mapping.items():
        if target not in allowed or target in ('date','d'):raise ValueError(f'未定义的商品字段：{target}，请先新增影响因子')
        if not isinstance(rule,dict):raise ValueError('字段映射格式无效')
        source_path=text(rule.get('path'),'来源字段路径',200)
        path_parts(source_path)
        scale=numeric(rule.get('scale',1));offset=numeric(rule.get('offset',0))
        field_type='数值' if target=='close' else definitions[target]['type']
        if field_type!='数值' and (scale!=1 or offset!=0):raise ValueError('文本字段不能配置倍率和偏移')
        normalized[target]=dict(path=source_path,scale=scale,offset=offset,type=field_type)
    if primary and 'close' not in normalized:raise ValueError('行情采集必须映射收盘价 close')
    if not primary and 'close' in normalized:raise ValueError('因子补齐不能映射收盘价，请选择行情采集')
    return dict(dataPath=data_path,
                datePath=date_path,dateFormat=date_format,primary=primary,availableAfter=available_after,mapping=normalized)


def public_config(config):
    result=deepcopy(config)
    result['hasHeaders']=bool(result.pop('headers',{}))
    result['hasBody']=result.pop('body',None) is not None
    return result


def source(identifier,config,commodity):
    labels={field['code']:field['name'] for field in commodity['factors']}
    labels['close']='收盘价'
    return dict(code=commodity['code'],name=config['name'],primary=config['primary'],custom=True,
                interface=identifier,symbol='',fields={key:labels.get(key,key) for key in config['mapping']},
                mapping={key:key for key in config['mapping']},config=config)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        raise OSError('接口发生重定向，请直接配置最终接口地址')


def remote_socket(host,port,timeout):
    try:
        addresses=socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
    except OSError:raise OSError('无法解析接口主机名') from None
    local_addresses=set()
    try:
        local_addresses.update(entry[4][0] for entry in socket.getaddrinfo(socket.gethostname(),None))
    except OSError:pass
    if not addresses or any(blocked_address(ip_address(entry[4][0])) or entry[4][0] in local_addresses for entry in addresses):
        raise OSError('接口不能指向本机、链路本地或元数据服务')
    failure=None
    for family,socket_type,protocol,_,address in addresses:
        connection=socket.socket(family,socket_type,protocol)
        try:
            connection.settimeout(timeout)
            connection.connect(address)
            return connection
        except OSError as error:
            failure=error;connection.close()
    raise OSError('无法连接采集接口') from failure


class PinnedHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock=remote_socket(self.host,self.port,self.timeout)


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        self.sock=remote_socket(self.host,self.port,self.timeout)
        try:self.sock=self._context.wrap_socket(self.sock,server_hostname=self.host)
        except Exception:
            self.sock.close();raise


class PinnedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self,request):
        return self.do_open(PinnedHTTPConnection,request)


class PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self,request):
        options={'check_hostname':self._check_hostname} if hasattr(self,'_check_hostname') else {}
        return self.do_open(PinnedHTTPSConnection,request,context=self._context,**options)


def download(config):
    body=None if config['body'] is None else json.dumps(config['body'],ensure_ascii=False,allow_nan=False).encode('utf-8')
    request=urllib.request.Request(config['url'],data=body,method=config['method'],
        headers={'Accept':'application/json','Content-Type':'application/json',**config['headers']})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect(),PinnedHTTPHandler(),PinnedHTTPSHandler()).open(request,timeout=15) as response:
            raw=response.read(MAX_BODY+1)
    except urllib.error.HTTPError as error:
        raise OSError(f'采集接口返回 HTTP {error.code}') from None
    except OSError:
        raise OSError('无法取得接口数据，请检查地址、网络、请求头及接口权限') from None
    if len(raw)>MAX_BODY:raise ValueError('接口返回超过3MB，请在接口参数中限制数据量')
    try:return json.loads(raw)
    except (ValueError,UnicodeError):raise ValueError('接口返回不是有效 JSON，首版不支持 HTML、CSV 或 JSONP') from None


def normalize(payload,config):
    records=extract(payload,config['dataPath'])
    if not isinstance(records,list):raise ValueError('列表路径未指向 JSON 数组')
    if len(records)>MAX_ROWS:raise ValueError('单次最多采集10000条，请在接口参数中限制范围')
    result=[];seen=set()
    for index,row in enumerate(records,1):
        try:
            raw_date=extract(row,config['datePath'])
            if isinstance(raw_date,bool) or not isinstance(raw_date,(str,int)):raise ValueError('日期字段格式无效')
            value=str(raw_date)
            parsed=dt.datetime.strptime(value,FORMATS[config['dateFormat']]).date()
            if parsed.strftime(FORMATS[config['dateFormat']])!=value:raise ValueError('日期格式与配置不一致')
            day=parsed.isoformat()
            if day in seen:raise ValueError(f'返回数据日期重复：{day}')
            seen.add(day)
            entry={'d':day}
            for target,rule in config['mapping'].items():
                value=extract(row,rule['path'])
                if value in (None,''):
                    if target=='close' and config['primary']:raise ValueError('行情收盘价不能为空')
                    continue
                if rule['type']=='数值':
                    value=numeric(numeric(value)*rule['scale']+rule['offset'])
                else:
                    if not isinstance(value,(str,int,float)) or isinstance(value,bool):raise ValueError('文本字段须为字符串或数值')
                    value=str(value)
                    if len(value)>500:raise ValueError('文本字段超过500字符')
                if target=='close' and value<0:raise ValueError('收盘价不能为负')
                entry[target]=value
            result.append(entry)
        except (ValueError,TypeError,OverflowError) as error:
            raise ValueError(f'第{index}条数据校验失败：{error}') from None
    return sorted(result,key=lambda row:row['d'])


def collect(config):
    return normalize(download(config),config)


def merge(commodity,task,source,records,number,validate_record,fill_indicators,now=None):
    local=(now or dt.datetime.now(BEIJING)).astimezone(BEIJING)
    cutoff=local.date() if local.strftime('%H:%M')>=source['config']['availableAfter'] else local.date()-dt.timedelta(days=1)
    fields=task['fields']
    staged=deepcopy(commodity)
    existing={row['date']:row for row in staged['rows']}
    added=updated=conflicts=matched=0
    details=[];days=set();skipped=0
    for raw in records:
        if raw['d']>cutoff.isoformat():skipped+=1;continue
        values={key:raw[key] for key in fields if key in raw}
        row=existing.get(raw['d'])
        if row is None:
            if not source['primary']:skipped+=1;continue
            row=validate_record(dict(date=raw['d'],**values),staged)
            staged['rows'].append(row);existing[raw['d']]=row;added+=1
            updated+=sum(key not in ('date','close') for key in row)
        else:
            if source['primary']:validate_record(dict(date=raw['d'],**values),staged)
            elif staged['code']=='AG0' and 'X_白银收盘价' in values and values['X_白银收盘价']!=row['close']:
                raise ValueError('白银收盘价字段与已有 close 不一致')
            for key,value in values.items():
                if row.get(key) in (None,''):
                    row[key]=value;updated+=1
                elif row[key]!=value and not (isinstance(value,(int,float)) and math.isclose(number(row[key]),value,rel_tol=1e-9,abs_tol=1e-8)):
                    conflicts+=1
                    if len(details)<30:details.append(dict(date=raw['d'],field=key,stored=row[key],received=value))
        matched+=1;days.add(raw['d'])
    staged['rows'].sort(key=lambda row:row['date'])
    if staged['code'] in ('AG0','SR'):updated+=fill_indicators(staged,days)
    result=dict(fetched=len(records),matched=matched,added=added,updated=updated,conflicts=conflicts,
                conflictDetails=details,skipped=skipped,sourceLatest=records[-1]['d'] if records else None)
    task['lastRun']=local.astimezone(dt.timezone.utc).isoformat();task['lastResult']=result
    saved=next((entry for entry in staged.get('collections',[]) if entry['source']==task['source']),None)
    if saved is not None:saved.update(lastRun=task['lastRun'],lastResult=result)
    checkpoint=getattr(records,'checkpoint',None)
    if checkpoint:
        task['databaseCheckpoint']=checkpoint
        if saved is not None:saved['databaseCheckpoint']=checkpoint
    commodity.update(staged)
    return result
