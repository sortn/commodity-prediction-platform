import copy
import datetime as dt
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class ForecastRecordTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('''CREATE TABLE forecast_records (
            id INTEGER PRIMARY KEY,commodity_code,unit,model_name,model_version,
            issued_at,sample_date,period,target_date,estimated_date,forecast,
            historical,actual,reconciled_at)''')
        records = [
            ('AG0','2026-12-14',10457.065679260097,1,None),
            ('AG0','2026-12-14',10000,0,None),
            ('AG0','2026-12-15',10688,1,None),
            ('AG0','2027-01-08',9900,0,None),
            ('AG0','2026-12-11',10000,1,10199),
            ('SR','2026-12-14',5000,1,None),
        ]
        self.db.executemany('''INSERT INTO forecast_records
            (commodity_code,target_date,forecast,historical,actual) VALUES (?,?,?,?,?)''',records)
        self.commodity = dict(code='AG0',rows=[dict(date='2026-12-14',close=10227),
            dict(date='2026-12-11',close=10199)])

    def test_historical_and_future_reconcile_by_exact_commodity_date(self):
        original = copy.deepcopy(self.commodity)
        app.reconcile_forecasts(self.db,self.commodity)
        rows = self.db.execute('SELECT actual,reconciled_at FROM forecast_records ORDER BY id').fetchall()
        self.assertEqual([row[0] for row in rows],[10227,10227,None,None,10199,None])
        self.assertTrue(rows[0][1] and rows[1][1])
        app.reconcile_forecasts(self.db,self.commodity)
        self.assertEqual(rows,self.db.execute('SELECT actual,reconciled_at FROM forecast_records ORDER BY id').fetchall())
        self.assertEqual(original,self.commodity)

    def test_absolute_error_includes_historical_without_inventing_actual(self):
        app.reconcile_forecasts(self.db,self.commodity)
        result = app.forecast_records_page(self.db,dict(code=['AG0']))
        rows = {row['id']:row for row in result['records']}
        self.assertAlmostEqual(rows[1]['absolute_error'],230.065679260097,places=7)
        self.assertEqual(rows[2]['absolute_error'],227)
        self.assertEqual(rows[5]['absolute_error'],199)
        self.assertIsNone(rows[3]['actual'])
        self.assertIsNone(rows[3]['absolute_error'])

    def test_pending_delete_preserves_historical_and_reconciled(self):
        count = self.db.execute('DELETE FROM forecast_records WHERE historical=0 AND actual IS NULL').rowcount
        self.assertEqual(count,2)
        app.reconcile_forecasts(self.db,self.commodity)
        self.assertEqual([row[0] for row in self.db.execute('SELECT id FROM forecast_records ORDER BY id')],[1,3,5,6])


if __name__=='__main__':
    unittest.main(verbosity=2)
