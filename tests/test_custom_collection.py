import copy
import datetime as dt
import json
import socket
import sys
import unittest
from unittest.mock import patch,MagicMock
import urllib.error

import test_commodity_management as harness
import app
import custom_collection as custom


def commodity():
    return dict(code='TEST',name='测试商品',unit='元/吨',rows=[],factors=[
        dict(code='stock',name='库存',unit='吨',type='数值'),
        dict(code='note',name='备注',unit='',type='文本')],collections=[])


def config(**changes):
    value=dict(name='自定义行情',url='https://api.example.com/prices',method='GET',headers={},body=None,
        dataPath='data.items',datePath='day',dateFormat='compact',primary=True,availableAfter='18:00',
        mapping=dict(close=dict(path='quote.close',scale=1000,offset=1),
                     stock=dict(path='inventory[0].amount',scale=0.001,offset=0)))
    value.update(changes)
    return value


def payload(day='20261214',price='10',stock='5000'):
    return dict(data=dict(items=[dict(day=day,quote=dict(close=price),inventory=[dict(amount=stock)])]))


class MappingTests(unittest.TestCase):
    def test_paths_conversion_types_and_date_formats(self):
        validated=custom.validate(config(),commodity())
        self.assertEqual(custom.normalize(payload(),validated),[dict(d='2026-12-14',close=10001,stock=5)])
        for format_name,date_value in [('iso','2026-12-14'),('slash','2026/12/14')]:
            validated=custom.validate(config(dateFormat=format_name),commodity())
            self.assertEqual(custom.normalize(payload(day=date_value),validated)[0]['d'],'2026-12-14')
        validated=custom.validate(config(dataPath='',mapping=dict(close=dict(path='close'),note=dict(path='note'))),commodity())
        self.assertEqual(custom.normalize([dict(day='20261214',close=0,note='正常')],validated)[0]['note'],'正常')

    def test_invalid_rows_and_schema_changes_fail_before_merge(self):
        validated=custom.validate(config(),commodity())
        for value in [payload(day='20260230'),payload(price=True),payload(price='nan'),payload(price='-10'),
                      dict(data=dict(items=[dict(day='20261214')])),dict(data=dict(items={})),
                      dict(data=dict(items=payload()['data']['items']*2))]:
            with self.subTest(value=value),self.assertRaises(ValueError):custom.normalize(value,validated)
        with self.assertRaises(ValueError):custom.normalize(dict(data=dict(items=payload()['data']['items']*(custom.MAX_ROWS+1))),validated)

    def test_bad_configuration_and_secret_redaction(self):
        for change in [dict(url='file:///etc/passwd'),dict(url='http://127.0.0.1:8780'),
                       dict(url='http://169.254.169.254'),dict(url='http://[::ffff:127.0.0.1]'),
                       dict(headers={'Host':'other'}),dict(headers={'Authorization':'a\nb'}),
                       dict(mapping={'unknown':dict(path='x')}),dict(mapping={'stock':dict(path='stock')}),
                       dict(primary=False),dict(method='DELETE'),dict(dateFormat='unix'),dict(dataPath='data..items')]:
            with self.subTest(change=change),self.assertRaises(ValueError):custom.validate(config(**change),commodity())
        original=custom.validate(config(method='POST',headers={'Authorization':'Bearer SECRET'},body={'key':'BODY_SECRET'}),commodity())
        public=custom.public_config(original)
        self.assertNotIn('SECRET',json.dumps(public))
        self.assertTrue(public['hasHeaders']);self.assertTrue(public['hasBody'])
        draft=config(method='POST',headers=None,body=None,keepBody=True)
        updated=custom.validate(draft,commodity(),original)
        self.assertEqual(updated['headers'],original['headers']);self.assertEqual(updated['body'],original['body'])
        changed=custom.validate({**draft,'url':'https://different.example.com'},commodity(),original)
        self.assertEqual(changed['headers'],{});self.assertIsNone(changed['body'])

    def test_atomic_merge_conflicts_missing_dates_and_today_guard(self):
        product=commodity()
        product['rows']=[dict(date='2026-12-14',close=10001,stock=4)]
        validated=custom.validate(config(),product)
        source=custom.source('CUSTOM_'+'a'*32,validated,product)
        task=dict(source='CUSTOM_'+'a'*32,fields=['close','stock'])
        product['collections']=[task]
        rows=[dict(d='2026-12-12',close=9000,stock=2),dict(d='2026-12-14',close=10001,stock=5),
              dict(d='2026-12-15',close=10002,stock=6),dict(d='2026-12-16',close=10003,stock=7)]
        now=dt.datetime(2026,12,15,14,tzinfo=app.BEIJING)
        result=app.apply_collected(product,task,source,rows,now)
        self.assertEqual(result['added'],1);self.assertEqual(result['skipped'],2)
        self.assertEqual(result['conflicts'],1)
        self.assertEqual(product['rows'][-1]['stock'],4)
        self.assertEqual(product['collections'][0]['lastResult'],result)
        factor=custom.validate(config(primary=False,mapping={'stock':{'path':'x'}}),product)
        source=custom.source(task['source'],factor,product)
        result=app.apply_collected(product,dict(source=task['source'],fields=['stock']),source,
            [dict(d='2026-12-13',stock=3)],now)
        self.assertEqual(result['matched'],0);self.assertEqual(result['skipped'],1)
        before=copy.deepcopy(product)
        source=custom.source(task['source'],validated,product)
        with self.assertRaises(ValueError):
            app.apply_collected(product,task,source,[dict(d='2026-12-10',close=100),dict(d='2026-12-11',close=-1)],now)
        self.assertEqual(before,product)

    def test_transport_blocks_loopback_dns_and_pins_allowed_address(self):
        resolved=[(socket.AF_INET,socket.SOCK_STREAM,6,'',('127.0.0.1',80))]
        with patch.object(socket,'getaddrinfo',return_value=resolved),patch.object(socket,'socket') as create:
            with self.assertRaises(OSError):custom.remote_socket('rebinding.example.com',80,1)
            create.assert_not_called()
        def resolve(host,port,**kwargs):
            address='192.168.2.10' if host=='source.internal' else '192.168.2.11'
            return [(socket.AF_INET,socket.SOCK_STREAM,6,'',(address,port or 80))]
        with patch.object(socket,'getaddrinfo',side_effect=resolve),patch.object(socket,'socket') as create:
            custom.remote_socket('source.internal',80,1)
            create.return_value.connect.assert_called_once_with(('192.168.2.10',80))
        with self.assertRaises(OSError):custom.NoRedirect().redirect_request(None,None,302,'',{},'http://169.254.169.254')

    def test_post_transport_encoding_limits_and_safe_errors(self):
        validated=custom.validate(config(method='POST',headers={'Authorization':'Bearer SECRET'},body={'symbol':'白银'}),commodity())
        response=MagicMock()
        response.__enter__.return_value=response
        response.read.return_value=json.dumps(payload()).encode('utf-8')
        opener=MagicMock();opener.open.return_value=response
        with patch.object(custom.urllib.request,'build_opener',return_value=opener):
            self.assertEqual(custom.download(validated),payload())
        request=opener.open.call_args.args[0]
        self.assertEqual(request.method,'POST')
        self.assertEqual(json.loads(request.data),{'symbol':'白银'})
        self.assertEqual(request.get_header('Authorization'),'Bearer SECRET')
        response.read.return_value=b'x'*(custom.MAX_BODY+1)
        with patch.object(custom.urllib.request,'build_opener',return_value=opener),self.assertRaisesRegex(ValueError,'超过3MB'):
            custom.download(validated)
        opener.open.side_effect=custom.urllib.error.HTTPError(validated['url'],401,'SECRET',{},None)
        with patch.object(custom.urllib.request,'build_opener',return_value=opener):
            with self.assertRaises(OSError) as error:custom.download(validated)
        self.assertEqual(str(error.exception),'采集接口返回 HTTP 401')


class CustomAPITests(unittest.TestCase):
    setUp=harness.LanManagementTests.setUp
    tearDown=harness.LanManagementTests.tearDown
    call=harness.LanManagementTests.call
    action=harness.LanManagementTests.action

    def prepare(self):
        with app.connect() as db:
            _,state=app.read(db)
            state['commodities'].append(commodity())
            db.execute('UPDATE workspace SET content=? WHERE id=1',(json.dumps(state),))

    def save_custom(self,value=None):
        self.prepare()
        status,result=self.action('custom_interface',dict(config=value or config()),code='TEST')
        self.assertEqual(status,200,result)
        product=next(c for c in result['commodities'] if c['code']=='TEST')
        return next(iter(product['customInterfaces']))

    def test_preview_has_no_persistence_and_save_redacts_secrets(self):
        self.prepare()
        before=self.call('/api/state')[1]
        with patch.object(custom,'download',return_value=payload()):
            status,result=self.call('/api/custom-collection-test',dict(code='TEST',version=before['version'],config=config()))
        self.assertEqual(status,200,result);self.assertEqual(result['preview'][0]['close'],10001)
        self.assertEqual(result['result']['added'],1)
        self.assertEqual(self.call('/api/state')[1],before)
        status,result=self.action('custom_interface',dict(config=config(headers={'Authorization':'Bearer SECRET'})),code='TEST')
        self.assertEqual(status,200,result)
        self.assertNotIn('SECRET',json.dumps(result))
        source=next(s for s in result['collectionSources'] if s.get('custom'))
        self.assertTrue(source['config']['hasHeaders'])
        with app.connect() as db:
            _,state=app.read(db)
            self.assertIn('SECRET',json.dumps(state))

    def test_manual_and_scheduled_ingestion_logs_and_edit_pause(self):
        identifier=self.save_custom()
        with patch.object(custom,'download',return_value=payload()):
            status,result=self.action('collect',dict(source=identifier),code='TEST')
        self.assertEqual(status,200,result)
        product=next(c for c in result['commodities'] if c['code']=='TEST')
        self.assertEqual(product['rows'],[dict(date='2026-12-14',close=10001,stock=5)])
        self.assertIn('lastRun',product['collections'][0])
        self.assertEqual(self.action('collection_schedule',dict(interface=identifier,enabled=True,at='18:30',frequency='weekdays'),code='TEST')[0],200)
        with app.connect() as db:_,state=app.read(db)
        product=next(c for c in state['commodities'] if c['code']=='TEST')
        with patch.object(custom,'download',return_value=payload()):
            app.run_scheduled_collection(product,identifier,copy.deepcopy(product['collectionSchedules'][identifier]))
        status,logs=self.call(f'/api/collection-logs?code=TEST&interface={identifier}')
        self.assertEqual(status,200);self.assertEqual(len(logs['records']),2)
        self.assertEqual(logs['records'][0]['trigger'],'scheduled')
        status,result=self.action('custom_interface',dict(id=identifier,config=config()),code='TEST')
        self.assertEqual(status,200,result)
        product=next(c for c in result['commodities'] if c['code']=='TEST')
        self.assertFalse(product['collectionSchedules'][identifier]['enabled'])
        self.assertEqual(self.action('custom_interface_delete',dict(id=identifier),code='TEST')[0],200)
        product=next(c for c in self.call('/api/state')[1]['commodities'] if c['code']=='TEST')
        self.assertEqual(len(product['rows']),1);self.assertEqual(product['customInterfaces'],{})
        self.assertEqual(self.call(f'/api/collection-logs?code=TEST&interface={identifier}')[1]['records'],logs['records'])

    def test_invalid_payload_rollback_and_failure_log(self):
        identifier=self.save_custom()
        before=self.call('/api/state')[1]
        bad=payload();bad['data']['items'].append(dict(day='20261213',quote=dict(close='oops'),inventory=[dict(amount=2)]))
        with patch.object(custom,'download',return_value=bad):
            self.assertEqual(self.action('collect',dict(source=identifier),code='TEST')[0],400)
        self.assertEqual(self.call('/api/state')[1],before)
        logs=self.call(f'/api/collection-logs?code=TEST&interface={identifier}')[1]['records']
        self.assertEqual(logs[0]['status'],'failed')
        self.assertEqual(logs[0]['added'],0)
        self.assertIn('校验失败',logs[0]['error'])

    def test_fields_validation_and_cross_commodity_isolation(self):
        identifier=self.save_custom()
        self.assertEqual(self.action('collect',dict(source=identifier),code='AG0')[0],400)
        self.assertEqual(self.action('custom_interface',dict(id=identifier,config=config()),code='AG0')[0],400)
        self.assertEqual(self.action('collection_interface',dict(interface=identifier,sources={identifier:['stock']}),code='TEST')[0],400)
        self.assertEqual(self.action('custom_interface',dict(id=identifier,config=config(mapping={'unknown':{'path':'x'}})),code='TEST')[0],400)


if __name__=='__main__':
    unittest.main(verbosity=2)
