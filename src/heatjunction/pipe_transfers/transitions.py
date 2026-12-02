from collections import defaultdict
from heapq import heappop, heappush

from ..schema import key
from ..schema import number
from .contracts import applicable


def shortest(origin, arcs, maximum):
    connections = defaultdict(list)
    for edge in arcs:
        fields = edge.values
        connections[fields['origin']].append((fields['target'], fields['cost'], edge.ref))
    settled = {}
    pending = [(0, (), origin)]
    while pending:
        distance, hops, position = heappop(pending)
        if position in settled:
            continue
        settled[position] = (distance, hops)
        for neighbor, increment, edge in connections[position]:
            cost = distance + increment
            if neighbor not in settled and cost <= maximum:
                heappush(pending, (cost, (*hops, edge), neighbor))
    return settled


def evaluate_transfers(frame, edges):
    edges = applicable(frame, edges)
    if not edges:
        for ref in tuple(frame.usable_couplings):
            frame.reject(ref, 'pipe_disconnected')
        return
    origin = key(frame.demand.junction_specs.get('return_from', edges[0].values['origin']), 'return_from')
    reachable = shortest(origin, edges, min(edge.values['cap'] for edge in edges))
    for reference, option in list(frame.usable_couplings.items()):
        path = reachable.get(option.junction_specs.get('manifold'))
        if path is None:
            frame.reject(reference, 'pipe_disconnected')
            continue
        distance, edges = path
        frame.usable_couplings[reference] = option.vote('pressure_loss', 1 / (1 + distance),
                                                transfer_cost=distance, transfer_path=list(edges))




def check_manifold_loss(record, maximum):
    measured = record.junction_specs.get('manifold_loss')
    if measured is None:
        return None
    maximum = number(maximum, 'transfer_loss_limit', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (4.0 + clearance)
    return 0.34 * ratio, {'units': 'kPa', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_return_depth(record, minimum):
    measured = record.junction_specs.get('return_depth')
    if measured is None:
        return None
    minimum = number(minimum, 'min_return_depth', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (7.0 + clearance)
    return 0.26 * ratio, {'units': 'm', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_water_velocity(record, target):
    measured = record.junction_specs.get('water_velocity')
    if measured is None:
        return None
    target = number(target, 'target_velocity', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 2.0:
        return None
    ratio = 1 - gap / 2.0
    return 0.32 * ratio, {'units': 'm/s', 'observed': measured,
                               'request': target, 'constraint': 'near'}



def check_transfer_energy(record, minimum):
    measured = record.junction_specs.get('transfer_energy')
    if measured is None:
        return None
    minimum = number(minimum, 'min_transfer_energy', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (35.0 + clearance)
    return 0.35 * ratio, {'units': 'kW', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}


def operational_constraints(frame):
    checks = (
        ('transfer_loss_limit', check_manifold_loss, 'manifold_loss'),
        ('min_return_depth', check_return_depth, 'return_depth'),
        ('target_velocity', check_water_velocity, 'water_velocity'),
        ('min_transfer_energy', check_transfer_energy, 'transfer_energy'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'pipe_transfers'}
            credibility.append(weight)
        else:
            frame.usable_couplings[ref] = entry.vote('pipe_transfers_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_transfers(frame, policies)
