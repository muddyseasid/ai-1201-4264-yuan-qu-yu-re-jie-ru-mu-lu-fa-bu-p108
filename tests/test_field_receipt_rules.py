"""现场试接回执（/api/outcomes）影响下一次接入推荐的回归测试。

覆盖业务叙事里的七条边界：

1. 回执经原检索入口（find-junction）回查后改变排位与信号；
2. 同工况下刚试接失败的站不会被重新顶到第一（避免班组白跑）；
3. 多次接通的站仅一次失手，仍靠累计历史留在前列（不被一次失败压到末尾）；
4. 回执填报原推荐未列出的交接口时，整张回执拒收且不入账；
5. 同一张回执重试（同命令或同内容）不重复计入排序；
6. 目录改版更换接入管段后，旧管段回执失效，新推荐按新管段出单；
7. 回执只在同一工况下生效，回放时钟不同不算换工况。

另有 HTTP 路由/鉴权/状态码与 CLI ``feedback`` 入口的端到端测试。
"""

import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from heatjunction.desk import ExchangeDesk
from heatjunction.field_receipts import history_adjustment
from heatjunction.gateway import Gateway, RequestHandler
from heatjunction.schema import ContractError

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
SAMPLE = json.loads((ROOT / 'sample_data' / 'heat_interchange_register.json').read_text(encoding='utf-8'))
TOKEN = 'heatjunction-replay-local'

CLOCK = 5000
QUERY = '试接 排位'
ORIGIN = 'source-rise'


def station(ref, token):
    return {
        'ref': ref, 'label': f'试接 排位 {token} 站', 'group': 'north',
        'field': f'试接 排位 {token} 工况交接口', 'keywords': ['试接', '排位'],
        'starts': 0, 'ends': None, 'quality': 0.5, 'manifold': f'manifold-{ref}',
    }


def fixture_release(command='receipt-fixture', expected=0, pipe_rows=None):
    return {
        'command': command, 'expected': expected, 'reason': '回执排位夹具',
        'operations': {
            'exchange_directory': [station('rep-a', '甲'), station('rep-b', '乙')],
            'pipe_transfers': pipe_rows or [
                {'ref': 'edge-a', 'starts': 0, 'origin': ORIGIN, 'target': 'manifold-rep-a', 'cost': 1, 'cap': 6},
                {'ref': 'edge-b', 'starts': 0, 'origin': ORIGIN, 'target': 'manifold-rep-b', 'cost': 1, 'cap': 6},
            ],
            'junction_dispatch': [
                {'ref': 'delivery', 'group_cap': 10, 'min_score': -10, 'starts': 0},
            ],
        },
    }


def demand(query=QUERY, facts=None, at=CLOCK, scope='desk', actor='operator', limit=5):
    return {'query': query, 'at': at, 'actor': actor, 'scope': scope, 'limit': limit,
            'facts': {**{'return_from': ORIGIN}, **(facts or {})}}


def trial(ref, outcome):
    return {'ref': ref, 'outcome': outcome}


def receipt(exposure, entries, command, at=CLOCK + 1):
    return {'command': command, 'exposure': exposure, 'at': at, 'actor': 'operator', 'items': entries}


def order_of(lookup):
    return [item['ref'] for item in lookup['result']]


def detail_of(lookup, ref):
    return next(item.get('field_receipt') for item in lookup['result'] if item['ref'] == ref)


class ReceiptRankingRules(TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.db = Path(self.root.name) / 'receipts.sqlite3'
        self.desk = ExchangeDesk(self.db)
        self.desk.publish(fixture_release())
        self.first = self.desk.lookup(demand())
        self.assertEqual(order_of(self.first), ['rep-a', 'rep-b'])

    def _lookup(self, **overrides):
        return self.desk.lookup(demand(**overrides))

    def test_smoothed_history_never_lets_one_miss_dominate(self):
        # 纯规则：累计接通多于失败时票值仍为正；单次失败只是温和负票。
        self.assertGreater(history_adjustment(5, 1), 0)
        self.assertLess(history_adjustment(0, 1), 0)
        self.assertAlmostEqual(history_adjustment(3, 3), 0.0, places=9)
        self.assertGreater(history_adjustment(10, 0), history_adjustment(1, 0))
        # 票值有界，不会出现把候选直接顶飞或压死的大调整。
        for success, failure in ((0, 0), (1, 0), (0, 1), (100, 1), (1, 100)):
            self.assertLessEqual(abs(history_adjustment(success, failure)), 1.0 + 1e-9)

    def test_receipt_influences_next_ranking_through_original_entry(self):
        # 规则 1：rep-b 一次接通回执后，原检索入口的下一次出单把 b 排到 a 前。
        accepted = self.desk.feedback(receipt(self.first['request'], [trial('rep-b', 'success')], 'r-b-ok-1'))
        self.assertFalse(accepted['replayed'])
        self.assertEqual(accepted['accepted'], 1)
        again = self._lookup()
        self.assertEqual(order_of(again), ['rep-b', 'rep-a'])
        self.assertEqual(detail_of(again, 'rep-b')['success'], 1)
        self.assertGreater(detail_of(again, 'rep-b')['vote'], 0)
        self.assertIn('field_receipts', next(i['signals'] for i in again['result'] if i['ref'] == 'rep-b'))

    def test_just_failed_station_is_not_promoted_back_to_first(self):
        # 规则 2：基线第一的 rep-a 刚试接失败，回执后不得再排第一。
        self.desk.feedback(receipt(self.first['request'], [trial('rep-a', 'failure')], 'r-a-fail-1'))
        again = self._lookup()
        self.assertEqual(order_of(again), ['rep-b', 'rep-a'])
        self.assertLess(detail_of(again, 'rep-a')['vote'], 0)
        self.assertEqual(detail_of(again, 'rep-a')['failure'], 1)

    def test_many_prior_successes_survive_one_later_failure(self):
        # 规则 3：rep-a 此前 5 次接通，最近 1 次失败；累计历史仍把它留在第一且票值为正。
        for n in range(5):
            exposure = self._lookup()['request']
            self.desk.feedback(receipt(exposure, [trial('rep-a', 'success')], f'r-a-ok-{n}'))
        failed_exposure = self._lookup()['request']
        self.desk.feedback(receipt(failed_exposure, [trial('rep-a', 'failure')], 'r-a-fail-late'))
        final = self._lookup()
        self.assertEqual(order_of(final), ['rep-a', 'rep-b'])
        info = detail_of(final, 'rep-a')
        self.assertEqual((info['success'], info['failure']), (5, 1))
        self.assertGreater(info['vote'], 0)

    def test_receipt_with_unlisted_junction_rejects_whole_sheet(self):
        # 规则 4：夹带原推荐未列出的交接口 -> 整张拒收且零落账。
        bad = receipt(self.first['request'],
                      [trial('rep-a', 'success'), trial('ghost-station', 'success')], 'r-bad-ghost')
        with self.assertRaises(ContractError) as seen:
            self.desk.feedback(bad)
        self.assertEqual(seen.exception.code, 'receipt_junction_not_listed')
        self.assertEqual(self.desk.status()['receipts'], 0)
        again = self._lookup()
        self.assertEqual(order_of(again), ['rep-a', 'rep-b'])
        self.assertEqual(again['context']['field_receipts']['tracked_refs'], 0)
        self.assertTrue(all('field_receipt' not in item for item in again['result']))

        with self.assertRaises(ContractError) as seen2:
            self.desk.feedback(receipt(self.first['request'], [trial('only-ghost', 'failed')], 'r-bad-only'))
        self.assertEqual(seen2.exception.code, 'receipt_junction_not_listed')
        self.assertEqual(self.desk.status()['receipts'], 0)

    def test_retrying_same_receipt_counts_once(self):
        # 规则 5：同命令同内容重试返回原回执且不重复计入；同命令不同内容冲突。
        payload = receipt(self.first['request'], [trial('rep-b', 'success')], 'r-dup-1')
        first = self.desk.feedback(payload)
        self.assertFalse(first['replayed'])
        retry = self.desk.feedback(dict(payload))
        self.assertTrue(retry['replayed'])
        retry_again = self.desk.feedback(json.loads(json.dumps(payload)))
        self.assertTrue(retry_again['replayed'])
        self.assertEqual(self.desk.status()['receipts'], 1)

        again = self._lookup()
        self.assertEqual(again['context']['field_receipts']['history']['rep-b'],
                         {'success': 1, 'failure': 0, 'trials': 1,
                          'rate': 0.66666667, 'vote': 0.33333333})

        # 同一命令提交不同内容属于命令冲突（HTTP 409），且不写入新计数。
        with self.assertRaises(ContractError) as conflict:
            self.desk.feedback(receipt(self.first['request'], [trial('rep-a', 'failure')], 'r-dup-1'))
        self.assertEqual(conflict.exception.code, 'feedback_conflict')
        self.assertEqual(self.desk.status()['receipts'], 1)

        # 不同命令是两张独立回执：即使曝光与条目相同也分别累计（多次接通历史）。
        second = receipt(self.first['request'], [trial('rep-b', 'success')], 'r-dup-2')
        self.assertFalse(self.desk.feedback(second)['replayed'])
        final = self._lookup()
        self.assertEqual(final['context']['field_receipts']['history']['rep-b']['success'], 2)
        self.assertEqual(self.desk.status()['receipts'], 2)

    def test_receipts_are_scoped_to_same_working_conditions(self):
        # 规则 7（工况部分）：换业务事实即换工况，旧回执不参与新推荐。
        self.desk.feedback(receipt(self.first['request'], [trial('rep-b', 'success')], 'r-cond-b'))
        changed = self._lookup(facts={'priority_feed': True})
        self.assertEqual(order_of(changed), ['rep-a', 'rep-b'])
        self.assertEqual(changed['context']['field_receipts']['tracked_refs'], 0)

        # 回放时钟不同但查询/事实相同，仍是同一工况，回执继续生效。
        same_clock = self._lookup(at=CLOCK + 4000)
        self.assertEqual(order_of(same_clock), ['rep-b', 'rep-a'])

    def test_pipe_segment_revision_invalidates_old_receipts(self):
        # 规则 6：删除旧管段、发布新管段后，旧管段回执失效，排位回到无回执基线，
        # 且下一次推荐的路径使用新管段。
        self.desk.feedback(receipt(self.first['request'], [trial('rep-b', 'success')], 'r-seg-b'))
        self.assertEqual(order_of(self._lookup()), ['rep-b', 'rep-a'])

        swap = fixture_release(
            command='swap-access-segment', expected=1,
            pipe_rows=[
                {'ref': 'edge-a', 'delete': True},
                {'ref': 'edge-b', 'delete': True},
                {'ref': 'segment-a2', 'starts': 0, 'origin': ORIGIN,
                 'target': 'manifold-rep-a', 'cost': 1, 'cap': 6},
                {'ref': 'segment-b2', 'starts': 0, 'origin': ORIGIN,
                 'target': 'manifold-rep-b', 'cost': 1, 'cap': 6},
            ])
        published = self.desk.publish(swap)
        self.assertEqual(published['revision'], 2)
        self.assertEqual(published['rejected'], {})
        self.assertEqual(published['profiles']['pipe_transfers'], 2)

        after = self._lookup()
        self.assertEqual(after['context']['field_receipts']['segment_epoch'], 'pipe-segment:2')
        self.assertEqual(after['context']['field_receipts']['tracked_refs'], 0)
        self.assertEqual(order_of(after), ['rep-a', 'rep-b'])
        paths = {item['ref']: item.get('transfer_path') for item in after['result']}
        self.assertEqual(paths['rep-a'], ['segment-a2'])
        self.assertEqual(paths['rep-b'], ['segment-b2'])
        # 旧回执保留在台账中供审计，只是不再计入新管段排序。
        self.assertEqual(self.desk.status()['receipts'], 1)

    def test_shipped_sample_feedback_contract_round_trips(self):
        # 随附样本的 feedback 事件与 trace_case 的合并方式（注入 exposure）兼容。
        seeded = ExchangeDesk(Path(self.root.name) / 'sample.sqlite3')
        seeded.publish(SAMPLE['seed'])
        found = seeded.lookup(SAMPLE['demand'])
        self.assertTrue(found['result'])
        document = dict(SAMPLE['feedback'])
        document['exposure'] = found['request']
        accepted = seeded.feedback(document)
        self.assertEqual(accepted['command'], SAMPLE['feedback']['command'])
        self.assertEqual(accepted['accepted'], 1)
        rechecked = seeded.lookup(SAMPLE['demand'])
        b = next(item for item in rechecked['result'] if item['ref'] == 'replacement-b')
        self.assertIn('field_receipts', b['signals'])
        self.assertEqual(b['field_receipt']['success'], 1)


class QuietHandler(RequestHandler):
    def log_message(self, fmt, *values):  # 测试中保持输出干净
        return None


class TestOutcomesHttpEntry(TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.db = Path(self.root.name) / 'http.sqlite3'
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), QuietHandler)
        self.server.daemon_threads = True
        self.server.desk = ExchangeDesk(self.db)
        self.server.gateway = Gateway(str(ROOT / 'configs' / 'demo-access.json'))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.base = f'http://127.0.0.1:{self.port}'
        self.server.desk.publish(fixture_release(command='http-fixture'))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _post(self, path, payload, token=TOKEN):
        data = json.dumps(payload).encode('utf-8')
        headers = {'Content-Type': 'application/json'}
        if token is not None:
            headers['Authorization'] = f'Bearer {token}'
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method='POST')
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode('utf-8'))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode('utf-8'))

    def _get_routes(self):
        request = urllib.request.Request(self.base + '/routes')
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode('utf-8'))

    def test_route_is_listed_and_requires_identity(self):
        routes = self._get_routes()['routes']
        self.assertIn({'method': 'POST', 'path': '/api/outcomes', 'permission': 'reader'}, routes)
        status, body = self._post('/api/outcomes', receipt(1, [trial('rep-a', 'success')], 'x'), token=None)
        self.assertEqual(status, 401)
        self.assertEqual(body['error']['code'], 'identity_required')

    def test_http_receipt_flows_through_find_junction_and_maps_errors(self):
        query = demand()
        status, found = self._post('/api/find-junction', query)
        self.assertEqual(status, 200)
        exposure = found['request']
        self.assertEqual([i['ref'] for i in found['result']], ['rep-a', 'rep-b'])

        status, accepted = self._post('/api/outcomes', receipt(exposure, [trial('rep-b', 'success')], 'http-r1'))
        self.assertEqual(status, 200, accepted)
        self.assertTrue(accepted['accepted'] == 1)

        status, again = self._post('/api/find-junction', query)
        self.assertEqual(status, 200)
        self.assertEqual([i['ref'] for i in again['result']], ['rep-b', 'rep-a'])

        # 未列出的交接口 -> 400 业务拒收。
        status, rejected = self._post('/api/outcomes',
                                      receipt(exposure, [trial('ghost', 'success')], 'http-bad'))
        self.assertEqual(status, 400)
        self.assertEqual(rejected['error']['code'], 'receipt_junction_not_listed')

        # 同一张回执重试 -> 200 且 replayed。
        status, retry = self._post('/api/outcomes', receipt(exposure, [trial('rep-b', 'success')], 'http-r1'))
        self.assertEqual(status, 200)
        self.assertTrue(retry['replayed'])

        # 同命令不同内容 -> 409 feedback_conflict。
        status, conflict = self._post('/api/outcomes',
                                      receipt(exposure, [trial('rep-a', 'failure')], 'http-r1'))
        self.assertEqual(status, 409)
        self.assertEqual(conflict['error']['code'], 'feedback_conflict')


class TestFeedbackCliEntry(TestCase):
    def test_feedback_subcommand_records_and_replays(self):
        with TemporaryDirectory() as temp:
            temp = Path(temp)
            db = temp / 'cli.sqlite3'
            env = dict(os.environ, PYTHONPATH=str(SRC))
            seed = subprocess.run([sys.executable, '-m', 'heatjunction', '--db', str(db), 'seed'],
                                 cwd=SRC, env=env, check=True, capture_output=True, text=True, timeout=20)
            self.assertEqual(json.loads(seed.stdout)['revision'], 1)

            demand_path = temp / 'demand.json'
            demand_path.write_text(json.dumps(SAMPLE['demand']), encoding='utf-8')
            query = subprocess.run([sys.executable, '-m', 'heatjunction', '--db', str(db),
                                   'find-junction', str(demand_path)],
                                  cwd=SRC, env=env, check=True, capture_output=True, text=True, timeout=20)
            found = json.loads(query.stdout)

            feedback_doc = dict(SAMPLE['feedback'])
            feedback_doc['exposure'] = found['request']
            feedback_path = temp / 'receipt.json'
            feedback_path.write_text(json.dumps(feedback_doc), encoding='utf-8')

            first = subprocess.run([sys.executable, '-m', 'heatjunction', '--db', str(db),
                                    'feedback', str(feedback_path)],
                                   cwd=SRC, env=env, check=True, capture_output=True, text=True, timeout=20)
            accepted = json.loads(first.stdout)
            self.assertEqual(accepted['accepted'], 1)
            self.assertFalse(accepted['replayed'])

            retry = subprocess.run([sys.executable, '-m', 'heatjunction', '--db', str(db),
                                    'feedback', str(feedback_path)],
                                   cwd=SRC, env=env, check=True, capture_output=True, text=True, timeout=20)
            self.assertTrue(json.loads(retry.stdout)['replayed'])
