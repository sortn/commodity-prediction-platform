from contextlib import closing
import copy
import datetime as dt
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


def fixture():
    return dict(commodities=[dict(code='AG0',name='白银',unit='元/千克',factors=[],
        rows=[dict(date='2026-12-14',close=10227)],collections=[],collectionSchedules={})],
        models=[dict(id='silver',name='Model',commodity='白银',commodityCode='AG0',enabled=True,
        artifact=dict(features=['close'],weights=[1],intercept=0))])


class CommodityTests(unittest.TestCase):
    def setUp(self):
        self.state=fixture()

    def test_create_edit_toggle_delete_empty_commodity(self):
        app.apply(self.state,dict(action='commodity',item=dict(code='CU0',name='铜',unit='元/吨')))
        app.apply(self.state,dict(action='commodity_edit',code='CU0',item=dict(code='CU0',name='铜期货',unit='元/吨')))
        self.assertEqual(self.state['commodities'][-1]['name'],'铜期货')
        app.apply(self.state,dict(action='commodity_toggle',code='CU0',item=dict(enabled=False)))
        self.assertFalse(self.state['commodities'][-1]['enabled'])
        app.apply(self.state,dict(action='commodity_delete',code='CU0'))
        self.assertEqual(len(self.state['commodities']),1)

    def test_input_validation_and_model_name_consistency(self):
        for item in [dict(code='ag0',name='重复',unit='元'),dict(code='',name='空',unit='元'),
                     dict(code='X',name='空单位',unit=''),dict(code='X',name='a'*101,unit='元')]:
            with self.assertRaises(ValueError):app.apply(self.state,dict(action='commodity',item=item))
        before=copy.deepcopy(self.state)
        for item in [dict(code='NEW',name='白银',unit='元/千克'),dict(name='白银',unit='元/吨')]:
            with self.assertRaises(ValueError):app.apply(self.state,dict(action='commodity_edit',code='AG0',item=item))
        self.assertEqual(before,self.state)
        app.apply(self.state,dict(action='commodity_edit',code='AG0',item=dict(name='白银期货',unit='元/千克')))
        self.assertEqual(self.state['models'][0]['commodity'],'白银期货')

    def test_disable_blocks_prediction_without_losing_data(self):
        original=copy.deepcopy(self.state['commodities'][0]['rows'])
        app.apply(self.state,dict(action='commodity_toggle',code='AG0',item=dict(enabled=False)))
        with self.assertRaisesRegex(ValueError,'已停用'):app.predict(self.state,dict(model=['silver']))
        self.assertEqual(original,self.state['commodities'][0]['rows'])
        app.apply(self.state,dict(action='commodity_toggle',code='AG0',item=dict(enabled=True)))
        self.assertEqual(app.predict(self.state,dict(model=['silver']))['value'],10227)

    def test_delete_rejects_rows_models_and_archived_models(self):
        with self.assertRaises(ValueError):app.apply(self.state,dict(action='commodity_delete',code='AG0'))
        self.state['commodities'][0]['rows']=[]
        with self.assertRaises(ValueError):app.apply(self.state,dict(action='commodity_delete',code='AG0'))
        self.state['archivedCandidates']=self.state.pop('models')
        self.state['models']=[]
        with self.assertRaises(ValueError):app.apply(self.state,dict(action='commodity_delete',code='AG0'))


class LanManagementTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.old_db=app.DB
        app.DB=Path(self.folder.name)/'test.sqlite3'
        app.initialize()
        with app.connect() as db:
            db.execute('UPDATE workspace SET content=? WHERE id=1',(json.dumps(fixture()),))
        self.server=app.LanHTTPServer(('127.0.0.1',0),app.Handler,app.IPv4Network('127.0.0.0/8'))
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.base=f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        app.DB=self.old_db
        self.folder.cleanup()

    def call(self,path,body=None,headers=None):
        request=urllib.request.Request(self.base+path,
            json.dumps(body).encode() if body is not None else None,
            {'Content-Type':'application/json',**(headers or {})})
        try:
            with urllib.request.urlopen(request) as response:return response.status,json.load(response)
        except urllib.error.HTTPError as error:return error.code,json.load(error)

    def action(self,name,item=None,code='AG0',version=None,headers=None):
        if version is None:version=self.call('/api/state')[1]['version']
        return self.call('/api/actions',dict(action=name,item=item or {},code=code,version=version),headers)

    def test_lan_crud_persistence_and_conflict(self):
        status,state=self.action('commodity',dict(code='CU0',name='铜',unit='元/吨'))
        self.assertEqual(status,200)
        revision=state['version']
        self.assertEqual(self.action('commodity_edit',dict(name='铜期货',unit='元/吨'),code='CU0')[0],200)
        self.assertEqual(self.action('commodity_toggle',dict(enabled=False),code='CU0',version=revision)[0],409)
        self.assertEqual(self.call('/api/state')[1]['commodities'][-1]['name'],'铜期货')
        self.assertEqual(self.action('rows',dict(rows=[dict(date='2026-12-14',close=70000)]),code='CU0')[0],200)
        self.assertEqual(self.action('commodity_delete',code='CU0')[0],400)
        self.assertEqual(self.action('commodity_toggle',dict(enabled=False),code='CU0')[0],200)
        self.assertFalse(self.call('/api/state')[1]['commodities'][-1]['enabled'])
        self.assertEqual(self.action('commodity',dict(code='EMPTY',name='空商品',unit='元/吨'))[0],200)
        self.assertEqual(self.action('commodity_delete',code='EMPTY')[0],200)

    def test_lan_permissions_origin_and_forecast_record_delete_guard(self):
        self.assertEqual(self.action('toggle',dict(id='silver'))[0],403)
        self.assertEqual(self.action('register')[0],403)
        self.assertEqual(self.action('commodity',dict(code='X',name='X',unit='元'),headers={'Origin':'http://other.example'})[0],403)
        self.assertEqual(self.action('commodity',dict(code='X',name='X',unit='元'))[0],200)
        with app.connect() as db:
            db.execute('''INSERT INTO forecast_records (commodity_code,unit,model_id,model_name,
                model_version,issued_at,sample_date,period,target_date,estimated_date,forecast,historical)
                VALUES ('X','元','old','Old','v1','2026-12-15','2026-12-14','day','2026-12-16',1,1,0)''')
        self.assertEqual(self.action('commodity_delete',code='X')[0],400)
        self.assertEqual(self.action('commodity_edit',dict(name='X',unit='美元'),code='X')[0],400)


if __name__=='__main__':
    unittest.main(verbosity=2)
