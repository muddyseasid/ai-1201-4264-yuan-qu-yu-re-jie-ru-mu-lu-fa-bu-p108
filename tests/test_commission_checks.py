import json
from pathlib import Path
from unittest import TestCase

from heatjunction.schema import HeatDispatch, CouplingOffer, JunctionReview
from heatjunction.commission_checks import service
from heatjunction.commission_checks import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'heat_interchange_register.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['commission_checks']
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


    def test_reserve_changes_admissible_limit(self):
        frame = ready({'available_kw': 600}, **{'heat_kw': ROWS[0]['low']})
        service.evaluate(frame, ROWS)
        self.assertGreaterEqual(frame.usable_couplings['option'].junction_specs['operating_slack'], 0)

    def test_weak_candidate_cannot_offer_capacity(self):
        result = ready({'available_kw': 0}, **{'heat_kw': ROWS[0]['low']})
        service.evaluate(result, ROWS)
        self.assertEqual(result.closure_reasons['flow_not_commissioned'], 1)

    def test_degenerate_capacity_range(self):
        # TRAP-36: a zero-width range should have zero contribution, rather than a divide by zero.
        only = dict(ROWS[0], low=10, high=10, margin=0)
        frame = ready({'available_kw': 10}, **{'heat_kw': 10})
        service.evaluate(frame, [only])
        self.assertEqual(frame.usable_couplings['option'].votes[-1][1], 0)
