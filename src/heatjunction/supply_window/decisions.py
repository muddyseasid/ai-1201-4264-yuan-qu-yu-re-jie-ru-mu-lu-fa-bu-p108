from ..schema import instant
from ..schema import number
from .contracts import applicable


def evaluate_window(frame, policies):
    windows = applicable(frame, policies)
    if not windows:
        return
    calendar = windows[0]
    contract = calendar.values
    wanted = instant(frame.demand.junction_specs.get('dispatch_at', frame.demand.at), 'dispatch_at')
    # A request may reserve a future window, but the calendar cannot supply a past reservation.
    first = max(frame.demand.at, wanted)
    for reference, action in list(frame.usable_couplings.items()):
        opens = action.junction_specs.get(contract['start_field'])
        stops = action.junction_specs.get(contract['end_field'])
        if opens is None or stops is None:
            frame.reject(reference, 'missing_window')
            continue
        begins = max(opens, first)
        latest = stops - contract['cutoff']
        ends = begins + contract['span']
        if not opens < stops or begins >= latest or ends > latest:
            frame.reject(reference, 'turnaround_too_short')
            continue
        slack = latest - ends
        weight = window_value(begins, first, slack, calendar.weight)
        frame.usable_couplings[reference] = action.vote('heat_slot_slack', weight,
                                                itinerary={'opens': opens, 'start': begins, 'finish': ends, 'deadline': latest})


def window_value(begins, first, slack, weight):
    return weight / (1 + (begins - first) / 15) + min(.35, slack / 100)

def check_shift_minutes(record, minimum):
    measured = record.junction_specs.get('shift_minutes')
    if measured is None:
        return None
    minimum = number(minimum, 'minimum_shift_minutes', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (19.0 + clearance)
    return 0.34 * ratio, {'units': 'min', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_setup_delay(record, maximum):
    measured = record.junction_specs.get('setup_delay')
    if measured is None:
        return None
    maximum = number(maximum, 'max_staging_delay', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (9.0 + clearance)
    return 0.27 * ratio, {'units': 'min', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_supply_drift(record, maximum):
    measured = record.junction_specs.get('supply_drift')
    if measured is None:
        return None
    maximum = number(maximum, 'max_supply_drift', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (5.0 + clearance)
    return 0.32 * ratio, {'units': 'C', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_capacity_slack(record, minimum):
    measured = record.junction_specs.get('capacity_slack')
    if measured is None:
        return None
    minimum = number(minimum, 'capacity_request', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (9.0 + clearance)
    return 0.28 * ratio, {'units': 'kW', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}


def operational_constraints(frame):
    checks = (
        ('minimum_shift_minutes', check_shift_minutes, 'shift_minutes'),
        ('max_staging_delay', check_setup_delay, 'setup_delay'),
        ('max_supply_drift', check_supply_drift, 'supply_drift'),
        ('capacity_request', check_capacity_slack, 'capacity_slack'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'supply_window'}
            credibility.append(weight)
        else:
            frame.usable_couplings[ref] = entry.vote('supply_window_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_window(frame, policies)
