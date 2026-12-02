from ..schema import number
from .contracts import applicable


def evaluate_restrictions(frame, policies):
    effective = applicable(frame, policies)
    by_target = {}
    for notice in effective:
        by_target.setdefault(notice.values['target'], []).append(notice)
    for reference, candidate in list(frame.usable_couplings.items()):
        matches = [*by_target.get(reference, ()), *by_target.get('group:' + candidate.group, ())]
        if not matches:
            continue
        decision = min(matches, key=lambda p: (p.values['mode'] != 'deny', p.lane != frame.demand.scope,
                                                 -p.starts, p.ref))
        if decision.values['mode'] == 'deny':
            frame.reject(reference, 'junction_closed')
            frame.energy_trace.setdefault('operational_reasons', []).append(decision.values['why'])
        else:
            frame.usable_couplings[reference] = candidate.vote('isolation_state', decision.weight, release_notice=decision.ref)
    if 'operational_reasons' in frame.energy_trace:
        frame.energy_trace['operational_reasons'] = sorted(set(frame.energy_trace['operational_reasons']))




def check_notices_age(record, maximum):
    measured = record.junction_specs.get('notices_age')
    if measured is None:
        return None
    maximum = number(maximum, 'review_within', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (3.0 + clearance)
    return 0.24 * ratio, {'units': 'days', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_isolation_distance(record, minimum):
    measured = record.junction_specs.get('isolation_distance')
    if measured is None:
        return None
    minimum = number(minimum, 'minimum_isolation', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (6.0 + clearance)
    return 0.39 * ratio, {'units': 'm', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_open_voters(record, minimum):
    measured = record.junction_specs.get('open_voters')
    if measured is None:
        return None
    minimum = number(minimum, 'min_open_voters', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (2.0 + clearance)
    return 0.32 * ratio, {'units': 'count', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_clean_return_min(record, minimum):
    measured = record.junction_specs.get('clean_return_min')
    if measured is None:
        return None
    minimum = number(minimum, 'minimum_flush', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (4.0 + clearance)
    return 0.25 * ratio, {'units': 'min', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}


def operational_constraints(frame):
    checks = (
        ('review_within', check_notices_age, 'notices_age'),
        ('minimum_isolation', check_isolation_distance, 'isolation_distance'),
        ('min_open_voters', check_open_voters, 'open_voters'),
        ('minimum_flush', check_clean_return_min, 'clean_return_min'),
    )
    filtered = [(field, evaluator, metric, frame.demand.junction_specs[field]) for field, evaluator, metric in checks
                if field in frame.demand.junction_specs]
    if not filtered:
        return
    for ref, entry in list(frame.usable_couplings.items()):
        explanations = dict(entry.junction_specs.get('criteria', {}))
        credibility = []
        for field, verify, metric, value in filtered:
            admissible = verify(entry, value)
            if admissible is None:
                frame.reject(ref, metric + '_constraint')
                break
            weight, proof = admissible
            explanations[field] = proof | {'field': metric, 'stage': 'closure_notices'}
            credibility.append(weight)
        else:
            frame.usable_couplings[ref] = entry.vote('closure_notices_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_restrictions(frame, policies)
