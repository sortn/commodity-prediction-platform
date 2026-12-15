import copy
import datetime as dt
import json
import sys
import unittest
from unittest.mock import patch
import zipfile

from test_commodity_management import LanManagementTests
import app


class CollectionLogTests(unittest.TestCase):
    setUp=LanManagementTests.setUp
    tearDown=LanManagementTests.tearDown
    call=LanManagementTests.call
    action=LanManagementTests.action

    def configure(self,scheduled=False):
        with app.connect() as db:
            version,state=app.read(db)
            commodity=state['commodities'][0]
            commodity['rows']=[dict(date='2026-12-11',close=10199)]
            commodity['collections']=[dict(source='AG0_PRICE',fields=['close'])]
            if scheduled:
                app.apply(state,dict(action='collection_schedule',code='AG0',item=dict(
                    interface='SINA_FUTURES_DAILY',enabled=True,at='18:30',frequency='weekdays')))
            db.execute('UPDATE workspace SET content=? WHERE id=1',(json.dumps(state),))
        return commodity

    def logs(self,status='',before=0,interface='SINA_FUTURES_DAILY',code='AG0'):
        status_code,result=self.call(f'/api/collection-logs?code={code}&interface={interface}&status={status}&before={before}')
        self.assertEqual(status_code,200)
        return result

    def test_manual_success_repeated_collection_and_difference(self):
        self.configure()
        rows=[dict(d='2026-12-14',c='10227')]
        with patch.object(app,'collect',return_value=rows):
            status,result=self.action('collect',dict(source='AG0_PRICE'))
            self.assertEqual(status,200,result)
            self.assertEqual(self.action('collect',dict(source='AG0_PRICE'))[0],200)
        logs=self.logs()['records']
        self.assertEqual(len(logs),2)
        self.assertEqual(logs[0]['status'],'success')
        self.assertEqual(logs[0]['added'],0)
        self.assertEqual(logs[1]['added'],1)
        self.assertEqual(logs[1]['fetched'],1)
        self.assertEqual(logs[1]['matched'],1)
        self.assertEqual(logs[1]['trigger'],'manual')
        self.assertEqual(logs[1]['source'],'AG0_PRICE')
        self.assertGreaterEqual(logs[1]['duration_seconds'],0)
        with patch.object(app,'collect',return_value=[dict(d='2026-12-14',c='9999')]):
            self.assertEqual(self.action('collect',dict(source='AG0_PRICE'))[0],200)
        log=self.logs('warning')['records'][0]
        self.assertEqual(log['conflicts'],1)
        self.assertEqual(self.call('/api/state')[1]['commodities'][0]['rows'][-1]['close'],10227)

    def test_network_and_import_failures_are_persisted_without_rows(self):
        self.configure()
        version=self.call('/api/state')[1]['version']
        for failure,expected in [(OSError('网络超时'),502),(zipfile.BadZipFile('无效压缩包'),502)]:
            with patch.object(app,'collect',side_effect=failure):
                self.assertEqual(self.action('collect',dict(source='AG0_PRICE'))[0],expected)
        with patch.object(app,'collect',return_value=[dict(d='2026-12-14',c='invalid')]):
            self.assertEqual(self.action('collect',dict(source='AG0_PRICE'))[0],400)
        logs=self.logs('failed')['records']
        self.assertEqual(len(logs),3)
        self.assertIn('网络超时',logs[-1]['error'])
        self.assertTrue(all(row['added']==0 and row['updated']==0 for row in logs))
        state=self.call('/api/state')[1]
        self.assertEqual(state['version'],version)
        self.assertEqual(len(state['commodities'][0]['rows']),1)

    def test_version_conflict_after_download_is_logged(self):
        self.configure()
        def fetch(*args):
            with app.connect() as db:db.execute('UPDATE workspace SET version=version+1 WHERE id=1')
            return [dict(d='2026-12-14',c='10227')]
        with patch.object(app,'collect',side_effect=fetch):
            self.assertEqual(self.action('collect',dict(source='AG0_PRICE'))[0],409)
        logs=self.logs('failed')['records']
        self.assertEqual(len(logs),1)
        self.assertIn('采集期间',logs[0]['error'])
        self.assertEqual(logs[0]['added'],0)
        self.assertEqual(len(self.call('/api/state')[1]['commodities'][0]['rows']),1)

    def test_scheduled_success_and_failure_are_logged(self):
        commodity=self.configure(scheduled=True)
        interface='SINA_FUTURES_DAILY'
        schedule=copy.deepcopy(commodity['collectionSchedules'][interface])
        with patch.object(app,'collect',return_value=[dict(d='2026-12-14',c='10227')]):
            app.run_scheduled_collection(commodity,interface,schedule)
        log=self.logs()['records'][0]
        self.assertEqual(log['trigger'],'scheduled')
        self.assertEqual(log['source'],'')
        self.assertEqual(log['added'],1)
        self.assertEqual(log['status'],'success')
        current=self.call('/api/state')[1]['commodities'][0]
        with patch.object(app,'collect',side_effect=OSError('定时下载失败')):
            app.run_scheduled_collection(current,interface,copy.deepcopy(current['collectionSchedules'][interface]))
        log=self.logs()['records'][0]
        self.assertEqual(log['status'],'failed')
        self.assertIn('定时下载失败',log['error'])
        self.assertEqual(log['added'],0)
        self.assertEqual(len(self.call('/api/state')[1]['commodities'][0]['rows']),2)

    def test_pagination_filtering_and_interface_isolation(self):
        run=dict(code='AG0',interface='SINA_FUTURES_DAILY',trigger='manual',source='AG0_PRICE',started=dt.datetime.now(app.BEIJING))
        with app.connect() as db:
            for index in range(45):app.record_collection_log(db,run,dict(fetched=index))
            app.record_collection_log(db,{**run,'interface':'FRED_MACRO'})
            app.record_collection_log(db,{**run,'code':'SR'})
        seen=[]
        before=0
        while True:
            page=self.logs(before=before)
            seen.extend(row['id'] for row in page['records'])
            if page['nextBefore'] is None:break
            before=page['nextBefore']
        self.assertEqual(len(seen),45)
        self.assertEqual(len(set(seen)),45)
        self.assertEqual(seen,sorted(seen,reverse=True))
        self.assertEqual(self.logs('failed')['records'],[])
        self.assertEqual(self.call('/api/collection-logs?code=AG0&interface=invalid')[0],400)


if __name__=='__main__':
    unittest.main(verbosity=2)
