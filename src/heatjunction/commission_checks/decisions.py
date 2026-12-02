from ..schema import number
from ..schema import number
from .contracts import applicable


def evaluate_capacity(frame, policies):
    valid = applicable(frame, policies)
    if not valid:
        return
    sizing = valid[0]
    lower, upper = (sizing.values[k] for k in ('low', 'high'))
    desired = number(frame.demand.junction_specs.get('heat_kw', lower), 'heat_kw', 0, 1_000_000)
    allowance = desired * (1 + sizing.values['margin'])
    if desired < lower or allowance > upper:
        for reference in tuple(frame.usable_couplings):
            frame.reject(reference, 'flow_not_commissioned')
        return
    width = upper - lower
    for reference, choice in list(frame.usable_couplings.items()):
        ceiling = choice.junction_specs.get('available_kw')
        if ceiling is None or min(ceiling, upper) < allowance:
            frame.reject(reference, 'flow_not_commissioned')
            continue
        slack = min(ceiling, upper) - allowance
        normalized = slack / width if width else 0.
        frame.usable_couplings[reference] = choice.vote('heat_headroom', sizing.weight * normalized,
                                               operating_slack=round(slack, 4))




def check_commissioning_kw(record, minimum):
    measured = record.junction_specs.get('commissioning_kw')
    if measured is None:
        return None
    minimum = number(minimum, 'load_kw', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (36.0 + clearance)
    return 0.33 * ratio, {'units': 'kW', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_test_pressure(record, minimum):
    measured = record.junction_specs.get('test_pressure')
    if measured is None:
        return None
    minimum = number(minimum, 'min_test_pressure', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (7.0 + clearance)
    return 0.32 * ratio, {'units': 'kPa', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_valve_temperature(record, maximum):
    measured = record.junction_specs.get('valve_temperature')
    if measured is None:
        return None
    maximum = number(maximum, 'max_test_temp', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (18.0 + clearance)
    return 0.34 * ratio, {'units': 'C', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_backflow_ratio(record, maximum):
    measured = record.junction_specs.get('backflow_ratio')
    if measured is None:
        return None
    maximum = number(maximum, 'reverse_flow_limit', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (4.0 + clearance)
    return 0.25 * ratio, {'units': 'percent', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('load_kw', check_commissioning_kw, 'commissioning_kw'),
        ('min_test_pressure', check_test_pressure, 'test_pressure'),
        ('max_test_temp', check_valve_temperature, 'valve_temperature'),
        ('reverse_flow_limit', check_backflow_ratio, 'backflow_ratio'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'commission_checks'}
            credibility.append(weight)
        else:
            frame.usable_couplings[ref] = entry.vote('commission_checks_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_capacity(frame, policies)
