"""No project code is run on this host. Exercise the isolated driver with synthetic data only."""
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import socket
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from core.v4.journey_service import simulator, CHANNELS, database
from core.v4.journey import verify_journey, _service_spec, _check_api, _live_routes, _forward


class JourneyTests(TestCase):
    def test_all_channels_local_idempotency(self):
        server, counts = simulator({k:'success' for k in CHANNELS})
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        def send(channel,body=b'{}',key='synthetic'):
            conn=HTTPConnection('127.0.0.1',server.server_port,timeout=2)
            try:
                conn.request('POST','/'+channel,body,{'Idempotency-Key':key})
                resp=conn.getresponse();data=resp.read()
                return resp.status,json.loads(data) if resp.status in (200,409) else None
            finally:
                conn.close()
        for channel in CHANNELS:
            first=send(channel);second=send(channel)
            self.assertEqual(first[0],200);self.assertTrue(first[1]['simulation'])
            self.assertFalse(first[1]['duplicate']);self.assertTrue(second[1]['duplicate'])
            self.assertEqual(first[1]['reference'],second[1]['reference'])
            self.assertEqual(send(channel,b'{"new":true}')[0],409)
        self.assertEqual(set(counts),set(CHANNELS));self.assertEqual(send('external')[0],404)
        self.assertEqual(send('payment',key='')[0],400)

    def test_failure_timeout_and_duplicate_event(self):
        server, _=simulator({'payment':'failure','refund':'timeout','message':'replay'})
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        for channel,expected in [('payment',422),('refund',504),('message',200)]:
            conn=HTTPConnection('127.0.0.1',server.server_port,timeout=3)
            try:
                conn.request('POST','/'+channel,b'{}',{'Idempotency-Key':'synthetic'})
                response=conn.getresponse();self.assertEqual(response.status,expected)
                data=json.loads(response.read());self.assertEqual(data['ok'],expected==200)
                if channel=='message':self.assertEqual(data['events'],[data['events'][0]]*2)
            finally:conn.close()

    def test_no_command_or_remote_address(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'backend').mkdir();(root/'backend/server.py').touch()
            base=dict(driver='module',entry='backend.server',tables={'orders':1})
            self.assertEqual(_service_spec(base,root)['entry'],'backend.server')
            for change in [dict(entry='backend.server; echo X'),dict(entry='../../other'),dict(tables={}),
                           dict(tables={'orders;DROP':1}),dict(health='//other/private'),dict(simulate={'secret':'ok'})]:
                with self.assertRaises(ValueError):_service_spec({**base,**change},root)

    def test_no_mock_or_missing_assertion_success(self):
        with self.assertRaises(ValueError):_check_api(lambda _:None,[],{})
        with self.assertRaises(ValueError):_check_api(lambda _:dict(status=200,body={'x':True}),[dict(key='GET /api/x',expected={'x':1})],{})
        with patch('core.v4.journey._play') as p:
            result=verify_journey(Path('/dev/null'),{'browsers':[{'module':'web','scenarios':[{'id':'x'}],'live':['GET /api/booking']}]},{},None)
            self.assertEqual(result['status'],'failed');p.assert_not_called()


    def test_real_api_body_must_match_synthetic_fixture(self):
        route='POST /api/book'
        allowed=_live_routes({'live':[route], 'bodies':{route:[{'count':1}]}})
        for payload in [{'count':True},{'count':2},None]:
            server,client=socket.socketpair()
            with server, client:
                client.sendall(json.dumps({'key':route,'body':payload}).encode()+b'\n')
                client.shutdown(socket.SHUT_WR)
                with self.assertRaises(ValueError):
                    _forward(server,allowed,lambda _:self.fail('unexpected live request'),[])
        for key in ['GET //remote','POST /private','DELETE /api/book']:
            with self.assertRaises(ValueError): _live_routes({'live':[key]})

    def test_database_requires_real_table_not_view(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'test.db'
            db=sqlite3.connect(path)
            try:
                db.executescript('CREATE TABLE orders(id INTEGER); CREATE VIEW fake AS SELECT 1 AS id;')
            finally:
                db.close()
            self.assertEqual(database(path,['orders']),{'orders':0})
            with self.assertRaises(ValueError): database(path,['fake'])
