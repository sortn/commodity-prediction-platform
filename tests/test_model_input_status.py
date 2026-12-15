import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class ModelInputStatusTests(unittest.TestCase):
    def setUp(self):
        self.commodity=dict(code='TEST',unit='元/吨',rows=[dict(date='2026-12-11',close=100,stock=2),
            dict(date='2026-12-14',close=101)],collectionSchedules={})
        self.artifact=dict(features=['close','stock'],weights=[1,1],intercept=0)
        self.model=dict(id='test',name='Test',enabled=True,commodityCode='TEST',artifact=self.artifact)
        self.state=dict(commodities=[self.commodity],models=[self.model])

    def test_stale_sample_is_explained_in_prediction_and_public_state(self):
        before=copy.deepcopy(self.state)
        status=app.model_input_status(self.commodity,self.artifact)
        self.assertEqual(status['latestPriceDate'],'2026-12-14')
        self.assertEqual(status['sampleDate'],'2026-12-11')
        self.assertEqual(status['missingFields'],['stock'])
        self.assertFalse(status['automaticCollection'])
        self.assertEqual(app.predict(self.state,dict(model=['test']))['inputStatus'],status)
        public=app.public_state(1,self.state)
        self.assertEqual(public['models'][0]['inputStatus'],status)
        self.assertNotIn('artifact',public['models'][0])
        self.assertEqual(self.state,before)

    def test_new_sample_automatically_selected_once_inputs_complete(self):
        self.commodity['rows'][-1]['stock']=0
        result=app.predict(self.state,dict(model=['test']))
        self.assertEqual(result['date'],'2026-12-14')
        self.assertEqual(result['inputStatus']['missingFields'],[])
        self.assertEqual(result['inputStatus']['sampleDate'],'2026-12-14')

    def test_empty_and_disabled_schedules(self):
        self.commodity['rows']=[]
        status=app.model_input_status(self.commodity,self.artifact)
        self.assertIsNone(status['sampleDate'])
        self.assertIsNone(status['latestPriceDate'])
        self.commodity['collectionSchedules']={'PRICE':{'enabled':False}}
        self.assertFalse(app.model_input_status(self.commodity,self.artifact)['automaticCollection'])
        self.commodity['collectionSchedules']['PRICE']['enabled']=True
        self.assertTrue(app.model_input_status(self.commodity,self.artifact)['automaticCollection'])


if __name__=='__main__':
    unittest.main(verbosity=2)
