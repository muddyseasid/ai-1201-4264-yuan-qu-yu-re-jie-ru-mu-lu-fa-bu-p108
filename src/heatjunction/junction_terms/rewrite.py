from heapq import heappop, heappush
import re

from ..schema import ContractError, active, number, phrase, terms, validate_request_filters

def resolve_glossary(rows, scope, at):
    applicable = [row for row in rows if active(row, at) and row.scope in ('global', scope)]
    applicable.sort(key=lambda row: (-(row.scope == scope), -row.priority, -row.starts, row.ref))
    references = {}
    for row in applicable:
        references.setdefault(row.form, row)
    return references


def resolve_terms(query, glossary, matches, expansion_limit=18):
    # Apply longest spans first and expand descendant terms breadth-first per original text.
    roots = sorted((term for term in glossary if matches(query,term)), key=lambda term:(-len(term),term))
    candidates = [(term,(term,)) for term in roots]
    attached, applied, looped = {}, set(), set()
    visited = set()
    for generation in range(6):
        next_wave = []
        for name, origin in candidates:
            if name in visited:
                continue
            tag = glossary[name]
            visited.add(name)
            applied.add(tag.ref)
            for fragment in tag.expansions:
                if fragment in origin:
                    looped.add(fragment)
                    continue
                if fragment not in attached and len(attached)<expansion_limit:
                    attached[fragment] = generation
                if fragment in glossary and fragment in attached:
                    next_wave.append((fragment,(*origin,fragment)))
        if not next_wave or len(attached)>=expansion_limit:
            break
        candidates = next_wave
    return list(attached), sorted(applied), looped


def bounded_phrase(query, form):
    return re.search(r'(?<!\w)' + re.escape(form) + r'(?!\w)', query) is not None


def rewrite(frame, rows):
    normalized = normalize(frame.demand)
    cleaned = normalized
    cleaned = strip_facets(frame, cleaned)
    dictionary = resolve_glossary(rows, frame.demand.scope, frame.demand.at)
    expansions, triggered, cycles = resolve_terms(cleaned, dictionary, matcher)
    clue_tokens = (token for form in (cleaned, *expansions) for token in terms(form))
    frame.coupling_terms = tuple(dict.fromkeys(clue_tokens))[:40]
    frame.energy_trace['rewritten'] = cleaned
    frame.energy_trace['glossary_rules'] = triggered
    if cycles:
        frame.closure_reasons['alias_cycle_stopped'] += len(cycles)
    annotate(frame, normalized, expansions)


def normalize(demand):
    return re.sub(r'(?<=\d)\s*(?:kw|千瓦)\b', ' 千瓦', phrase(demand.query))


def matcher(query, form):
    return bounded_phrase(query, form)


def annotate(frame, cleaned, expansions):
    if triggered := frame.energy_trace.get('glossary_rules'):
        frame.energy_trace['expansion_count'] = len(expansions)


UNIT_TOKENS = {'件': ('件','units'), 'count': ('count','pcs'), 'h': ('h','小时'), 'mm': ('mm','毫米'),
               'Nm3/h': ('nm3/h','标方每小时'), 'kPa': ('kpa','千帕'), 'percent': ('%','％'),
               'Nm': ('nm','牛米'), 'grade': ('grade','级'), 'legs': ('legs','段'), 'days': ('d','天'),
               'records': ('records','条'), 'm': ('m','米'), 'deg': ('°','度'), 'Hz': ('hz','赫兹'),
               'parts': ('parts','份'), 'ratio': ('ratio','倍'), '册': ('册',), 'km': ('km','千米'),
               '张': ('张',), 'kW': ('kw','千瓦'), 'm/s': ('m/s','米每秒'), 'min': ('min','分钟'),
               'C': ('c','℃','摄氏度'), 'cm': ('cm','厘米'), 'kg': ('kg','千克'), 'kg/m3': ('kg/m3','千克每立方米'),
               '元': ('元',), '千元': ('千元',), '百人': ('百人',), '行': ('行',), '个': ('个',),
               '人': ('人',), '处': ('处',), 's': ('s','秒'), 'lph': ('l/h','升每小时'), 'years': ('y','年'),
               'months': ('months','月'), 'N': ('n','牛'), 'ms': ('ms','毫秒'), 'minutes': ('min','分钟'),
               'dB': ('db','分贝'), 'chars': ('chars','字符'), '晚': ('晚','夜')}


def decode_quantity(raw, unit):
    source = phrase(raw)
    accepted = sorted(UNIT_TOKENS[unit], key=len, reverse=True)
    for suffix in accepted:
        if source.endswith(suffix):
            source = source[:-len(suffix)].strip()
            break
    if not re.fullmatch(r'(?:[0-9]{1,7})(?:\.[0-9]{1,4})?', source):
        raise ContractError('invalid_query_measurement', raw)
    return number(float(source), unit, 0, 1_000_000)


MEASUREMENT_FIELDS = {
    'minimum_rated_kw': 'kW',
    'requested_coupling_span': 'mm',
    'tariff_ceiling': 'grade',
    'transfer_loss_limit': 'kPa',
    'min_return_depth': 'm',
    'target_velocity': 'm/s',
    'min_transfer_energy': 'kW',
    'load_kw': 'kW',
    'min_test_pressure': 'kPa',
    'max_test_temp': 'C',
    'reverse_flow_limit': 'percent',
    'minimum_shift_minutes': 'min',
    'max_staging_delay': 'min',
    'max_supply_drift': 'C',
    'capacity_request': 'kW',
    'review_within': 'days',
    'minimum_isolation': 'm',
    'min_open_voters': 'count',
    'minimum_flush': 'min',
}


def strip_facets(frame, normalized):
    markers = re.compile(r'(?<!\w)([a-z][a-z0-9_]{2,63})\s*[=:]\s*([^ \t,;，；]+)')
    configured = {}
    parts = []
    previous = 0
    for marker in markers.finditer(normalized):
        name, raw = marker.group(1, 2)
        if name not in MEASUREMENT_FIELDS:
            continue
        if name in configured:
            raise ContractError('duplicate_query_measurement', name)
        configured[name] = decode_quantity(raw, MEASUREMENT_FIELDS[name])
        parts.append(normalized[previous:marker.start()])
        previous = marker.end()
    parts.append(normalized[previous:])
    for name, inferred in configured.items():
        if name in frame.demand.junction_specs and frame.demand.junction_specs[name] != inferred:
            raise ContractError('conflicting_query_measurement', name)
    if configured:
        from dataclasses import replace
        effective = validate_request_filters(configured | frame.demand.junction_specs)
        frame.demand = replace(frame.demand, junction_specs=effective)
        frame.energy_trace['quantities'] = configured
    return phrase(' '.join(parts))
