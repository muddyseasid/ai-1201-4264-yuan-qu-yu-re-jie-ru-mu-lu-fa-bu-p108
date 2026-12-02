import json
from pathlib import Path
from unittest import TestCase

from heatjunction.schema import HeatDispatch, CouplingOffer, JunctionReview
from heatjunction.pipe_transfers import service
from heatjunction.pipe_transfers import transitions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'heat_interchange_register.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['pipe_transfers']
BASE_FACTS = ('heat_kw', 'return_from', 'dispatch_at')
CLOCK = DATA['demand']['at']


def incoming(at=CLOCK, **junction_specs):
    request = DATA['demand'] | {'at': at, 'facts': {name: value for name, value in DATA['demand']['facts'].items()
                                                    if name in BASE_FACTS} | junction_specs}
    return JunctionReview(HeatDispatch.parse(request))



def ready(values, **request):
    frame = incoming(**request)
    frame.usable_couplings['option'] = CouplingOffer('option','candidate','north',values)
    return frame


class TestBusinessRules(TestCase):
    def test_reject_duplicate_references(self):
        # TRAP-14: same sheet has two competing updates for a single business key.
        updates = [ROWS[0], ROWS[0]]
        stored, denied = service.apply_patch([], updates, 1)
        self.assertEqual(stored, [])
        self.assertEqual([row['code'] for row in denied], ['duplicate_patch_key'] * 2)

    def test_all_supplied_rows_round_trip(self):
        stored, denied = service.apply_patch([], ROWS, 1)
        self.assertEqual(denied, [])
        self.assertEqual(len(stored), len(ROWS))
        actual = [type(row['ref']) for row in stored]
        self.assertEqual(actual, [str] * len(ROWS))

    def test_tombstone_writes_one_record(self):
        stored, _ = service.apply_patch([], ROWS, 1)
        after, denied = service.apply_patch(stored, [{'ref': ROWS[0]['ref'], 'delete': True}], 2)
        self.assertEqual(denied, [])
        self.assertEqual(len(after), len(stored) - 1)
        self.assertNotIn(ROWS[0]['ref'], {row['ref'] for row in after})


    def test_prefers_shorter_pipeline(self):
        row = ROWS[0]
        current = ready({'manifold': row['target']}, **{'return_from': row['origin']})
        service.evaluate(current, ROWS)
        self.assertEqual(current.usable_couplings['option'].junction_specs['transfer_cost'], row['cost'])
        self.assertEqual(current.usable_couplings['option'].junction_specs['transfer_path'], [row['ref']])

    def test_rejects_disconnected_destination(self):
        other = ready({'manifold': 'some-other-node'})
        service.evaluate(other, ROWS)
        self.assertEqual(other.closure_reasons['pipe_disconnected'], 1)

    def test_transfer_cycle(self):
        # TRAP-20: a reachable back edge cannot endlessly expand the route.
        from heatjunction.pipe_transfers.contracts import PipeConnection
        row = ROWS[0]
        back = dict(row, ref='reverse-corridor', origin=row['target'], target=row['origin'])
        known = engine.shortest(row['origin'], [PipeConnection.parse(row), PipeConnection.parse(back)], row['cap'])
        self.assertEqual(known[row['origin']], (0, ()))
        self.assertEqual(known[row['target']][0], row['cost'])
