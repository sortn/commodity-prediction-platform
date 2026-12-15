from contextlib import contextmanager
import copy
import datetime as dt
from decimal import Decimal
import json
import re
import sqlite3
import unittest
from unittest.mock import patch,MagicMock

import test_commodity_management as harness
import test_custom_collection as fixtures
import app
import custom_collection
import database_collection as database

CONNECTION_ID='DB_'+'a'*32


def connection(engine='postgresql',**changes):
    result=dict(name='测试连接',engine=engine,host='db.example.internal',port=database.ENGINES[engine]['port'],
        database='market',username='readonly',password='SECRET',tls=False)
    result.update(changes)
    return result


def task(**changes):
    result=dict(kind='database',name='数据库行情',connectionId=CONNECTION_ID,table='quotes',
        dateColumn='trade_date',dateFormat='iso',primary=True,availableAfter='18:00',
        mode='range',updatedColumn='',lookbackDays=7,startDate='2026-12-01',endDate='2026-12-14',
        filterColumn='symbol',filterValue='AG0',mapping=dict(close=dict(path='price',scale=1,offset=0),stock=dict(path='stock')))
    result.update(changes)
    return custom_collection.validate(result,fixtures.commodity())


class SQLiteCursor:
    def __init__(self,db):self.cursor=db.cursor()
    def execute(self,sql,params=()):
        sql=re.sub(r'SELECT TOP \(10001\)','SELECT',sql)
        if 'LIMIT' not in sql:sql+=' LIMIT 10001'
        return self.cursor.execute(sql.replace('%s','?'),params)
    @property
    def description(self):return self.cursor.description
    def fetchmany(self,size):return self.cursor.fetchmany(size)


class QueryTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE quotes (trade_date,price,stock,symbol,updated_at)')
        self.db.executemany('INSERT INTO quotes VALUES (?,?,?,?,?)',[
            ('2026-12-11',100,5,'AG0','2026-12-12 08:00:00'),
            ('2026-12-14',101,6,'AG0','2026-12-14 20:00:00'),
            ('2026-12-14',200,7,'SR','2026-12-14 21:00:00')])
        self.db.execute('CREATE VIEW prices AS SELECT * FROM quotes')

    @contextmanager
    def connected(self,config):yield SQLiteCursor(self.db)

    def test_all_three_dialects_filter_date_and_symbol_from_table_or_view(self):
        for engine in database.ENGINES:
            with self.subTest(engine=engine),patch.object(database,'connect',self.connected):
                rows=database.collect(task(table='prices'),connection(engine))
            self.assertEqual(rows,[dict(d='2026-12-11',close=100,stock=5),dict(d='2026-12-14',close=101,stock=6)])
            self.assertIsNone(rows.checkpoint)
        with patch.object(database,'connect',self.connected):
            rows=database.collect(task(filterValue="AG0' OR 1=1 --"),connection())
        self.assertEqual(rows,[])

    def test_incremental_overlap_checkpoint_and_future_filter(self):
        config=task(mode='incremental',updatedColumn='updated_at',lookbackDays=1)
        with patch.object(database,'connect',self.connected):
            rows=database.collect(config,connection(),dict(databaseCheckpoint='2026-12-14 10:00:00'))
        self.assertEqual(len(rows),1)
        self.assertEqual(rows.checkpoint,'2026-12-14 20:00:00')
        factor=task(primary=False,mode='incremental',updatedColumn='updated_at',mapping={'stock':dict(path='stock')})
        with patch.object(database,'connect',self.connected):
            rows=database.collect(factor,connection(),dict(_knownDates=['2026-12-11']))
        self.assertEqual(rows.checkpoint,'2026-12-12 08:00:00')
        self.db.execute("UPDATE quotes SET updated_at='2099-01-01 00:00:00' WHERE trade_date='2026-12-14'")
        with patch.object(database,'connect',self.connected),self.assertRaisesRegex(ValueError,'晚于当前'):
            database.collect(config,connection())

    def test_limits_invalid_types_and_identifiers(self):
        for changes in [dict(table='quotes; DROP TABLE quotes'),dict(dateColumn='date--'),
                        dict(mapping={'close':dict(path='price + 1')}),dict(mode='incremental'),
                        dict(filterColumn='symbol',filterValue=''),dict(startDate='2026-12-15',endDate='2026-12-01')]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):task(**changes)
        with patch.object(database,'connect',self.connected),patch.object(custom_collection,'MAX_ROWS',1),self.assertRaisesRegex(ValueError,'超过10000'):
            database.collect(task(),connection())
        self.db.execute("UPDATE quotes SET price='bad' WHERE symbol='AG0'")
        with patch.object(database,'connect',self.connected),self.assertRaisesRegex(ValueError,'校验失败'):
            database.collect(task(),connection())

    def test_native_date_and_decimal_conversion(self):
        cursor=MagicMock();cursor.description=[('trade_date',),('price',),('stock',)]
        cursor.fetchmany.return_value=[(dt.datetime(2026,12,14,10,30),Decimal('12.5'),Decimal('10'))]
        @contextmanager
        def connected(config):yield cursor
        with patch.object(database,'connect',connected):rows=database.collect(task(),connection())
        self.assertEqual(rows,[dict(d='2026-12-14',close=12.5,stock=10)])


class ConnectionTests(unittest.TestCase):
    def test_password_redaction_target_changes_and_driver_imports(self):
        original=database.validate_connection(connection())
        self.assertNotIn('SECRET',json.dumps(database.public_connection(original)))
        self.assertEqual(database.validate_connection(connection(password=None),original)['password'],'SECRET')
        with self.assertRaises(ValueError):database.validate_connection(connection(host='other.internal',password=None),original)
        with self.assertRaises(ValueError):database.validate_connection(connection(host='http://db.internal'))
        self.assertTrue(all(engine['available'] for engine in database.driver_status()))

    def test_read_only_sessions_and_cleanup_for_all_drivers(self):
        for engine in database.ENGINES:
            driver=MagicMock();session=driver.connect.return_value;cursor=session.cursor.return_value
            with patch.object(database.importlib,'import_module',return_value=driver):
                with database.connect(connection(engine)) as active:self.assertIs(active,cursor)
            commands=[call.args[0] for call in cursor.execute.call_args_list]
            if engine=='mysql':self.assertIn('SET SESSION TRANSACTION READ ONLY',commands)
            elif engine=='postgresql':self.assertIn('SET TRANSACTION READ ONLY',commands)
            else:self.assertTrue(driver.connect.call_args.kwargs['read_only'])
            session.rollback.assert_called_once();session.close.assert_called_once();cursor.close.assert_called_once()
        driver=MagicMock();driver.connect.side_effect=RuntimeError('SECRET credential failure')
        with patch.object(database.importlib,'import_module',return_value=driver),self.assertRaises(OSError) as error:
            with database.connect(connection()):pass
        self.assertNotIn('SECRET',str(error.exception))


class DatabaseAPITests(unittest.TestCase):
    setUp=harness.LanManagementTests.setUp
    tearDown=harness.LanManagementTests.tearDown
    call=harness.LanManagementTests.call
    action=harness.LanManagementTests.action

    def prepare(self):
        with app.connect() as db:
            _,state=app.read(db);state['commodities'].append(fixtures.commodity())
            db.execute('UPDATE workspace SET content=? WHERE id=1',(json.dumps(state),))
        status,state=self.action('database_connection',dict(config=connection()))
        self.assertEqual(status,200,state)
        self.connection_id=next(iter(state['databaseConnections']))
        config=task(connectionId=self.connection_id)
        status,state=self.action('custom_interface',dict(config=config),code='TEST')
        self.assertEqual(status,200,state)
        product=next(c for c in state['commodities'] if c['code']=='TEST')
        return next(iter(product['customInterfaces'])),config

    def test_reusable_connection_and_preview_then_collect_watermark(self):
        source_id,config=self.prepare()
        state=self.call('/api/state')[1]
        self.assertNotIn('SECRET',json.dumps(state))
        self.assertEqual(self.action('database_connection_delete',dict(id=self.connection_id))[0],400)
        rows=database.DatabaseRows([dict(d='2026-12-14',close=101,stock=6)])
        rows.checkpoint='2026-12-14 20:00:00'
        with patch.object(database,'collect',return_value=rows) as collect:
            status,preview=self.call('/api/custom-collection-test',dict(code='TEST',id=source_id,config=config,version=state['version']))
        self.assertEqual(status,200,preview)
        self.assertEqual(self.call('/api/state')[1],state)
        with patch.object(database,'collect',return_value=rows) as collect:
            status,result=self.action('collect',dict(source=source_id),code='TEST')
        self.assertEqual(status,200,result)
        self.assertEqual(collect.call_args.args[1]['password'],'SECRET')
        product=next(c for c in result['commodities'] if c['code']=='TEST')
        self.assertEqual(product['collections'][0]['databaseCheckpoint'],rows.checkpoint)
        self.assertEqual(len(product['rows']),1)
        self.assertEqual(self.call(f'/api/collection-logs?code=TEST&interface={source_id}')[1]['records'][0]['status'],'success')
        self.assertEqual(self.action('collection_schedule',dict(interface=source_id,enabled=True,at='18:30',frequency='weekdays'),code='TEST')[0],200)
        with app.connect() as db:_,internal=app.read(db)
        product=next(c for c in internal['commodities'] if c['code']=='TEST')
        with patch.object(database,'collect',return_value=rows) as scheduled:
            app.run_scheduled_collection(product,source_id,copy.deepcopy(product['collectionSchedules'][source_id]))
        self.assertEqual(scheduled.call_args.args[1]['password'],'SECRET')
        self.assertEqual(self.call(f'/api/collection-logs?code=TEST&interface={source_id}')[1]['records'][0]['trigger'],'scheduled')
        self.assertEqual(self.action('database_connection',dict(id=self.connection_id,config=connection(password=None)))[0],200)
        product=next(c for c in self.call('/api/state')[1]['commodities'] if c['code']=='TEST')
        self.assertFalse(product['collectionSchedules'][source_id]['enabled'])
        self.assertNotIn('databaseCheckpoint',product['collections'][0])

    def test_metadata_and_failure_logging(self):
        source_id,config=self.prepare()
        state=self.call('/api/state')[1]
        with patch.object(database,'tables',return_value={'tables':[{'value':'public.quotes','name':'quotes'}]}) as mocked:
            status,result=self.call('/api/database-tables',dict(id=self.connection_id,version=state['version']))
        self.assertEqual(status,200,result);self.assertEqual(mocked.call_args.args[0]['password'],'SECRET')
        with patch.object(database,'test_connection',return_value={'success':True,'engine':'PostgreSQL'}):
            self.assertEqual(self.call('/api/database-test',dict(id=self.connection_id,version=state['version']))[0],200)
        with patch.object(database,'collect',side_effect=OSError('数据库不可用')):
            self.assertEqual(self.action('collect',dict(source=source_id),code='TEST')[0],502)
        self.assertEqual(self.call('/api/state')[1],state)
        logs=self.call(f'/api/collection-logs?code=TEST&interface={source_id}')[1]['records']
        self.assertEqual(logs[0]['status'],'failed')
        self.assertEqual(self.call('/api/database-tables',dict(id=self.connection_id,version=-1))[0],409)


if __name__=='__main__':unittest.main(verbosity=2)
