from collections import Counter, defaultdict
from math import log1p
import re

from ..schema import CouplingOffer, active, instant, number, phrase, terms

class Shelf:
    def __init__(self, rows):
        self.listings = tuple(rows)

    def lexical(self, frame, eligible):
        valid = list(eligible.values())
        if not valid:
            return
        query = tuple(dict.fromkeys(frame.coupling_terms))
        vocabulary = {row.ref: Counter(re.findall(r'[^\W_]+',phrase(row.label+' '+row.field))) for row in valid}
        df = Counter(symbol for tokens in vocabulary.values() for symbol in query if tokens[symbol])
        document_mean = sum(sum(count.values()) for count in vocabulary.values())/len(valid)
        for record in valid:
            if frame.indexed is not None and record.ref not in frame.indexed:
                continue
            counts = vocabulary[record.ref]
            title = set(terms(record.label))
            aliases = {word for text in record.keywords for word in terms(text)}
            length = sum(counts.values())
            hits = {}
            for token in query:
                occurrences = counts[token] + int(token in aliases)
                if not occurrences:
                    continue
                importance = log1p((len(valid) - df[token] + .5)/(df[token] + .5))
                saturation = occurrences*2.1/(occurrences + 1.1*(.65 + .35*length/max(1,document_mean)))
                hits[token] = importance*saturation*(1.3 if token in title else 1)
            if hits:
                yield record, sum(hits.values()) / max(1,len(query)) + .12*record.quality, hits


def lexical_candidates(frame, rows):
    shelf = Shelf(rows)
    visible = {}
    for row in shelf.listings:
        if row.ref in frame.withdrawn or not active(row, frame.demand.at):
            continue
        if permitted(frame, row):
            visible[row.ref] = row
    scores = list(shelf.lexical(frame, visible))
    for row, weight, hits in scores:
        junction_specs = row.junction_specs | {'starts': row.starts, 'ends': row.ends, 'field': row.field,
                             'keywords': row.keywords, 'matched': sorted(hits)}
        frame.usable_couplings[row.ref] = CouplingOffer(row.ref, row.label, row.group, junction_specs).vote('lexical', weight)
    augment(frame, visible)
    operational_constraints(frame)


def permitted(frame, row):
    return True
RRF_OFFSET = 18
LEXICAL_WEIGHT = 1.0
DOMAIN_WEIGHT = 0.8
DOMAIN_LABEL = 'pipe_transfers'

def domain_lane(frame, inventory):
    found = frame.demand.junction_specs.get('return_from')
    if not found:
        return ()
    maps = frame.internal.get('route_distance', {})
    return ordered((1 / (1 + maps[entry.junction_specs['manifold']][0]), ref)
                   for ref, entry in inventory.items() if entry.junction_specs.get('manifold') in maps)


def ordered(scored):
    above_zero = (pair for pair in scored if pair[0] > 0)
    return tuple(ref for _, ref in sorted(above_zero, key=lambda pair: (-pair[0], pair[1]))[:120])


def reciprocal(lanes):
    sums = defaultdict(float)
    for weight, ranking in lanes:
        for position, ref in enumerate(dict.fromkeys(ranking), 1):
            sums[ref] += weight / (RRF_OFFSET + position)
    return dict(sums)


def augment(frame, visible):
    rank_based = tuple(item.ref for item in frame.ordered())
    policy_based = domain_lane(frame, visible)
    fused = reciprocal(((LEXICAL_WEIGHT, rank_based), (DOMAIN_WEIGHT, policy_based)))
    for ref, normal in fused.items():
        previous = frame.usable_couplings.get(ref)
        listing = visible[ref]
        if previous is None:
            junction_specs = listing.junction_specs | {'starts': listing.starts, 'ends': listing.ends, 'field': listing.field,
                                     'keywords': listing.keywords, 'matched': []}
        else:
            junction_specs = previous.junction_specs
        methods = tuple(method for method, ordering in (('term', rank_based), (DOMAIN_LABEL, policy_based)) if ref in ordering)
        frame.usable_couplings[ref] = CouplingOffer(ref, listing.label, listing.group, junction_specs | {'recall': methods}).vote('rank_fusion', normal * RRF_OFFSET)
    frame.energy_trace['recall'] = {'terms': len(rank_based), DOMAIN_LABEL: len(policy_based)}


def check_rated_kw(record, minimum):
    measured = record.junction_specs.get('rated_kw')
    if measured is None:
        return None
    minimum = number(minimum, 'minimum_rated_kw', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (28.0 + clearance)
    return 0.38 * ratio, {'units': 'kW', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_coupling_span(record, target):
    measured = record.junction_specs.get('coupling_span')
    if measured is None:
        return None
    target = number(target, 'requested_coupling_span', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 10.0:
        return None
    ratio = 1 - gap / 10.0
    return 0.32 * ratio, {'units': 'mm', 'observed': measured,
                               'request': target, 'constraint': 'near'}



def check_tariff_level(record, maximum):
    measured = record.junction_specs.get('tariff_level')
    if measured is None:
        return None
    maximum = number(maximum, 'tariff_ceiling', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (3.0 + clearance)
    return 0.34 * ratio, {'units': 'grade', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('minimum_rated_kw', check_rated_kw, 'rated_kw'),
        ('requested_coupling_span', check_coupling_span, 'coupling_span'),
        ('tariff_ceiling', check_tariff_level, 'tariff_level'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'exchange_directory'}
            credibility.append(weight)
        else:
            frame.usable_couplings[ref] = entry.vote('exchange_directory_measurements', sum(credibility), criteria=explanations)
