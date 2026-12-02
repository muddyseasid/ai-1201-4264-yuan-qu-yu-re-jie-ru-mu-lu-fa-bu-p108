from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import re
import time
import unicodedata


class ContractError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def checksum(value):
    return hashlib.sha256(encode(value).encode('utf-8')).hexdigest()


def phrase(value):
    normalized = unicodedata.normalize('NFKC', value).casefold()
    return ' '.join(normalized.split())


def terms(value):
    return tuple(dict.fromkeys(re.findall(r'[^\W_]+', phrase(value))))


def text(value, field, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ContractError('invalid_text', field)
    if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ContractError('invalid_text', field)
    return value.strip()


def key(value, name='key'):
    value = text(value, name, 96)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,95}', value):
        raise ContractError('invalid_key', name)
    return value


def integer(value, name, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ContractError('invalid_integer', name)
    return value


def number(value, name, lower, upper):
    if type(value) not in (float, int) or not lower <= value <= upper:
        raise ContractError('invalid_number', name)
    return float(value)


def choices(value, name, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ContractError('invalid_choice', name)
    return value


def boolean(value, name):
    if type(value) is not bool:
        raise ContractError('invalid_boolean', name)
    return value


def strings(value, name, normalizer=text):
    if not isinstance(value, (list, tuple)) or len(value) > 32:
        raise ContractError('invalid_list', name)
    return tuple(dict.fromkeys(normalizer(item, name) for item in value))


def instant(value, name):
    return integer(value, name, 0, 32_503_680_000)


def temporal(row):
    begin = instant(row.get('starts', 0), 'starts')
    end = row.get('ends')
    if end is not None and instant(end, 'ends') <= begin:
        raise ContractError('invalid_window', 'ends must be strictly later than starts')
    return begin, end


@dataclass(frozen=True, slots=True)
class HeatDispatch:
    query: str
    at: int
    actor: str
    scope: str
    limit: int
    junction_specs: dict
    thread: str | None

    @classmethod
    def parse(cls, raw, actor=None):
        unknown = raw.keys() - {'query', 'at', 'actor', 'scope', 'limit', 'facts', 'thread'}
        if unknown:
            raise ContractError('unknown_request_field', min(unknown))
        junction_specs = raw.get('facts', {})
        if not isinstance(junction_specs, dict) or len(junction_specs) > 24:
            raise ContractError('invalid_facts', 'facts must be an object with at most 24 fields')
        claimed_actor = raw.get('actor', actor or 'operator')
        if actor is not None and claimed_actor != actor:
            raise ContractError('actor_mismatch', 'the request actor is determined by the gateway')
        return cls(
            text(raw.get('query'), 'query', 480),
            instant(raw.get('at', int(time.time())), 'at'),
            key(claimed_actor, 'actor'),
            key(raw.get('scope', 'desk'), 'scope'),
            integer(raw.get('limit', 5), 'limit', 1, 20),
            validate_request_filters(junction_specs),
            key(raw['thread'], 'thread') if raw.get('thread') is not None else None,
        )


@dataclass(frozen=True, slots=True)
class CouplingOffer:
    ref: str
    label: str
    group: str
    junction_specs: dict
    votes: tuple[tuple[str, float], ...] = ()

    @property
    def score(self):
        return math.fsum(weight for _, weight in self.votes)

    def vote(self, name, amount, **updates):
        return replace(self, votes=(*self.votes, (name, amount)), junction_specs=self.junction_specs | updates)

    def deliver(self, fields):
        result = {'ref': self.ref, 'label': self.label, 'group': self.group, 'score': round(self.score, 8),
                  'signals': {key: round(weight, 8) for key, weight in self.votes}}
        result.update({name: self.junction_specs[name] for name in fields if name in self.junction_specs})
        return result


@dataclass(slots=True)
class JunctionReview:
    demand: HeatDispatch
    coupling_terms: tuple[str, ...] = ()
    usable_couplings: dict[str, CouplingOffer] = field(default_factory=dict)
    closure_reasons: Counter = field(default_factory=Counter)
    plant_profiles: dict = field(default_factory=dict)
    previous_dispatch: dict = field(default_factory=dict)
    feedback: dict = field(default_factory=dict)
    internal: dict = field(default_factory=dict)
    indexed: set[str] | None = None
    withdrawn: set[str] = field(default_factory=set)
    energy_trace: dict = field(default_factory=dict)
    junction_offers: list[dict] = field(default_factory=list)

    def __post_init__(self):
        self.coupling_terms = self.coupling_terms or terms(self.demand.query)

    def reject(self, reference, reason):
        if self.usable_couplings.pop(reference, None) is not None:
            self.closure_reasons[reason] += 1

    def ordered(self):
        return sorted(self.usable_couplings.values(), key=lambda entry: (-entry.score, entry.ref))


def active(row, at):
    return row.starts <= at and (row.ends is None or at < row.ends)



def amount(raw, label, minimum, maximum, precision):
    measurement = number(raw, label, minimum, maximum)
    quantized = round(measurement, precision)
    if abs(quantized - measurement) > 1e-9:
        raise ContractError('invalid_precision', label)
    return quantized


def measurements(raw, name):
    if not isinstance(raw, (list,tuple)) or len(raw) != 3:
        raise ContractError('invalid_dimensions', name)
    return tuple(amount(edge, name, .1, 2000, 2) for edge in raw)


def validate_request_filters(submitted):
    checked = {}
    if 'heat_kw' in submitted:
        heat_kw = submitted['heat_kw']
        checked['heat_kw'] = number(heat_kw, 'heat_kw', 0, 1_000_000)
    if 'return_from' in submitted:
        return_from = submitted['return_from']
        checked['return_from'] = text(return_from, 'return_from', 120)
    if 'dispatch_at' in submitted:
        dispatch_at = submitted['dispatch_at']
        checked['dispatch_at'] = instant(dispatch_at, 'dispatch_at')
    if 'priority_feed' in submitted:
        priority_feed = submitted['priority_feed']
        checked['priority_feed'] = boolean(priority_feed, 'priority_feed')
    if 'minimum_rated_kw' in submitted:
        minimum_rated_kw = submitted['minimum_rated_kw']
        checked['minimum_rated_kw'] = amount(minimum_rated_kw, 'minimum_rated_kw', 0, 10000, 3)
    if 'requested_coupling_span' in submitted:
        requested_coupling_span = submitted['requested_coupling_span']
        checked['requested_coupling_span'] = amount(requested_coupling_span, 'requested_coupling_span', 0, 3000, 3)
    if 'tariff_ceiling' in submitted:
        tariff_ceiling = submitted['tariff_ceiling']
        checked['tariff_ceiling'] = amount(tariff_ceiling, 'tariff_ceiling', 0, 10, 0)
    if 'transfer_loss_limit' in submitted:
        transfer_loss_limit = submitted['transfer_loss_limit']
        checked['transfer_loss_limit'] = amount(transfer_loss_limit, 'transfer_loss_limit', 0, 2000, 3)
    if 'min_return_depth' in submitted:
        min_return_depth = submitted['min_return_depth']
        checked['min_return_depth'] = amount(min_return_depth, 'min_return_depth', 0, 25000, 3)
    if 'target_velocity' in submitted:
        target_velocity = submitted['target_velocity']
        checked['target_velocity'] = amount(target_velocity, 'target_velocity', 0, 200, 3)
    if 'min_transfer_energy' in submitted:
        min_transfer_energy = submitted['min_transfer_energy']
        checked['min_transfer_energy'] = amount(min_transfer_energy, 'min_transfer_energy', 0, 10000, 3)
    if 'load_kw' in submitted:
        load_kw = submitted['load_kw']
        checked['load_kw'] = amount(load_kw, 'load_kw', 0, 10000, 3)
    if 'min_test_pressure' in submitted:
        min_test_pressure = submitted['min_test_pressure']
        checked['min_test_pressure'] = amount(min_test_pressure, 'min_test_pressure', 0, 2000, 3)
    if 'max_test_temp' in submitted:
        max_test_temp = submitted['max_test_temp']
        checked['max_test_temp'] = amount(max_test_temp, 'max_test_temp', 0, 300, 2)
    if 'reverse_flow_limit' in submitted:
        reverse_flow_limit = submitted['reverse_flow_limit']
        checked['reverse_flow_limit'] = amount(reverse_flow_limit, 'reverse_flow_limit', 0, 100, 3)
    if 'minimum_shift_minutes' in submitted:
        minimum_shift_minutes = submitted['minimum_shift_minutes']
        checked['minimum_shift_minutes'] = amount(minimum_shift_minutes, 'minimum_shift_minutes', 0, 10000, 2)
    if 'max_staging_delay' in submitted:
        max_staging_delay = submitted['max_staging_delay']
        checked['max_staging_delay'] = amount(max_staging_delay, 'max_staging_delay', 0, 10000, 2)
    if 'max_supply_drift' in submitted:
        max_supply_drift = submitted['max_supply_drift']
        checked['max_supply_drift'] = amount(max_supply_drift, 'max_supply_drift', 0, 300, 2)
    if 'capacity_request' in submitted:
        capacity_request = submitted['capacity_request']
        checked['capacity_request'] = amount(capacity_request, 'capacity_request', 0, 10000, 3)
    if 'review_within' in submitted:
        review_within = submitted['review_within']
        checked['review_within'] = amount(review_within, 'review_within', 0, 18250, 0)
    if 'minimum_isolation' in submitted:
        minimum_isolation = submitted['minimum_isolation']
        checked['minimum_isolation'] = amount(minimum_isolation, 'minimum_isolation', 0, 25000, 3)
    if 'min_open_voters' in submitted:
        min_open_voters = submitted['min_open_voters']
        checked['min_open_voters'] = amount(min_open_voters, 'min_open_voters', 0, 10000, 0)
    if 'minimum_flush' in submitted:
        minimum_flush = submitted['minimum_flush']
        checked['minimum_flush'] = amount(minimum_flush, 'minimum_flush', 0, 10000, 2)
    extras = submitted.keys() - checked.keys()
    if extras:
        raise ContractError('unknown_business_field', min(extras))
    return checked

def extract_measurements(row):
    resolved = {}
    if 'rated_kw' in row:
        rated_kw = row['rated_kw']
        resolved['rated_kw'] = amount(rated_kw, 'rated_kw', 0, 10000, 3)
    if 'coupling_span' in row:
        coupling_span = row['coupling_span']
        resolved['coupling_span'] = amount(coupling_span, 'coupling_span', 0, 3000, 3)
    if 'tariff_level' in row:
        tariff_level = row['tariff_level']
        resolved['tariff_level'] = amount(tariff_level, 'tariff_level', 0, 10, 0)
    if 'manifold_loss' in row:
        manifold_loss = row['manifold_loss']
        resolved['manifold_loss'] = amount(manifold_loss, 'manifold_loss', 0, 2000, 3)
    if 'return_depth' in row:
        return_depth = row['return_depth']
        resolved['return_depth'] = amount(return_depth, 'return_depth', 0, 25000, 3)
    if 'water_velocity' in row:
        water_velocity = row['water_velocity']
        resolved['water_velocity'] = amount(water_velocity, 'water_velocity', 0, 200, 3)
    if 'transfer_energy' in row:
        transfer_energy = row['transfer_energy']
        resolved['transfer_energy'] = amount(transfer_energy, 'transfer_energy', 0, 10000, 3)
    if 'commissioning_kw' in row:
        commissioning_kw = row['commissioning_kw']
        resolved['commissioning_kw'] = amount(commissioning_kw, 'commissioning_kw', 0, 10000, 3)
    if 'test_pressure' in row:
        test_pressure = row['test_pressure']
        resolved['test_pressure'] = amount(test_pressure, 'test_pressure', 0, 2000, 3)
    if 'valve_temperature' in row:
        valve_temperature = row['valve_temperature']
        resolved['valve_temperature'] = amount(valve_temperature, 'valve_temperature', 0, 300, 2)
    if 'backflow_ratio' in row:
        backflow_ratio = row['backflow_ratio']
        resolved['backflow_ratio'] = amount(backflow_ratio, 'backflow_ratio', 0, 100, 3)
    if 'shift_minutes' in row:
        shift_minutes = row['shift_minutes']
        resolved['shift_minutes'] = amount(shift_minutes, 'shift_minutes', 0, 10000, 2)
    if 'setup_delay' in row:
        setup_delay = row['setup_delay']
        resolved['setup_delay'] = amount(setup_delay, 'setup_delay', 0, 10000, 2)
    if 'supply_drift' in row:
        supply_drift = row['supply_drift']
        resolved['supply_drift'] = amount(supply_drift, 'supply_drift', 0, 300, 2)
    if 'capacity_slack' in row:
        capacity_slack = row['capacity_slack']
        resolved['capacity_slack'] = amount(capacity_slack, 'capacity_slack', 0, 10000, 3)
    if 'notices_age' in row:
        notices_age = row['notices_age']
        resolved['notices_age'] = amount(notices_age, 'notices_age', 0, 18250, 0)
    if 'isolation_distance' in row:
        isolation_distance = row['isolation_distance']
        resolved['isolation_distance'] = amount(isolation_distance, 'isolation_distance', 0, 25000, 3)
    if 'open_voters' in row:
        open_voters = row['open_voters']
        resolved['open_voters'] = amount(open_voters, 'open_voters', 0, 10000, 0)
    if 'clean_return_min' in row:
        clean_return_min = row['clean_return_min']
        resolved['clean_return_min'] = amount(clean_return_min, 'clean_return_min', 0, 10000, 2)
    return resolved
