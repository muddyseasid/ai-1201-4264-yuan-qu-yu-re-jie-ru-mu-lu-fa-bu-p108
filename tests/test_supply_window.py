import json
from pathlib import Path
from unittest import TestCase

from heatjunction.schema import HeatDispatch, CouplingOffer, JunctionReview
from heatjunction.supply_window import service
from heatjunction.supply_window import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'heat_interchange_register.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['supply_window']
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


    def test_exclusive_end(self):
        # TRAP-23: a request at an ending boundary cannot create an overlapping assignment.
        rule = ROWS[0]
        state = ready({rule['start_field']: CLOCK-4, rule['end_field']: CLOCK}, **{'dispatch_at':CLOCK})
        service.evaluate(state, ROWS)
        self.assertEqual(state.closure_reasons['turnaround_too_short'], 1)

    def test_retains_extreme_legal_slot(self):
        rule = ROWS[0]
        finish = CLOCK + rule['span'] + rule['cutoff']
        trial = ready({rule['start_field']: CLOCK-4, rule['end_field']: finish}, **{'dispatch_at':CLOCK})
        service.evaluate(trial, ROWS)
        self.assertEqual(trial.usable_couplings['option'].junction_specs['itinerary']['finish'], finish - rule['cutoff'])

    def test_absent_slot_is_explicit(self):
        draft = ready({})
        service.evaluate(draft, ROWS)
        self.assertEqual(draft.closure_reasons['missing_window'], 1)
