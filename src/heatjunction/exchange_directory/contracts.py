from collections import defaultdict
from dataclasses import dataclass
from math import log1p

from ..schema import ContractError, amount, extract_measurements, instant, integer, key, number, phrase, strings, temporal, terms, text


@dataclass(frozen=True, slots=True)
class HeatExchange:
    ref: str
    label: str
    group: str
    field: str
    keywords: tuple[str, ...]
    starts: int
    ends: int | None
    quality: float
    junction_specs: dict

    @classmethod
    def parse(cls, row):
        row = append_supplier_record(row)
        unexpected = row.keys() - {'ref', 'label', 'group', 'field', 'keywords', 'starts', 'ends', 'quality'} - ROW_FIELDS.keys()
        if unexpected:
            raise ContractError('unknown_listing_field', min(unexpected))
        starts, ends = temporal(row)
        label = text(row.get('label'), 'label', 160)
        field = text(row.get('field', label), 'field', 700)
        keywords = strings(row.get('keywords', []), 'keywords', lambda v, n: phrase(text(v, n)))
        junction_specs = {name: check(row[name], name) for name, check in ROW_FIELDS.items() if name in row}
        junction_specs.update(extract_measurements(row))
        missing = REQUIRED - junction_specs.keys()
        if missing:
            raise ContractError('missing_listing_field', min(missing))
        return cls(key(row.get('ref'), 'ref'), label, key(row.get('group'), 'group'), field, keywords,
                   starts, ends, number(row.get('quality', .5), 'quality', 0, 1), junction_specs)

    def dump(self):
        return dict(ref=self.ref, label=self.label, group=self.group, field=self.field, keywords=list(self.keywords),
                    starts=self.starts, ends=self.ends, quality=self.quality, **self.junction_specs)

    def token_weights(self):
        exact = terms(self.label)
        alias = {token for field in self.keywords for token in terms(field)}
        notes = set(terms(self.field))
        weighted = {token: .35 for token in notes}
        weighted.update({token: 1.15 for token in alias})
        weighted.update({token: 2.0 for token in exact})
        return weighted


def string_tags(value, name):
    return strings(value, name, lambda part, field: phrase(text(part, field, 72)))

ROW_FIELDS = {
    'source_trace': lambda value, name: validate_supplier_trace(value, name),
    'search_hint': string_tags,
    'location_code': key,
    'display_note': key,
    'queue_depth': lambda value, name: integer(value, name, 0, 86_400),
    'available_units': lambda value, name: integer(value, name, 0, 86_400),
    'received_at': instant,
    'source_marker': key,
    'secondary_aliases': string_tags,
    'manifold': key,
    'available_kw': lambda value, name: number(value, name, 0, 1_000_000),
    'available_from': instant,
    'available_to': instant,
    'rated_kw': lambda value, name: number(value, name, 0, 1_000_000),
    'coupling_span': lambda value, name: number(value, name, 0, 1_000_000),
    'tariff_level': lambda value, name: number(value, name, 0, 1_000_000),
    'manifold_loss': lambda value, name: number(value, name, 0, 1_000_000),
    'return_depth': lambda value, name: number(value, name, 0, 1_000_000),
    'water_velocity': lambda value, name: number(value, name, 0, 1_000_000),
    'transfer_energy': lambda value, name: number(value, name, 0, 1_000_000),
    'commissioning_kw': lambda value, name: number(value, name, 0, 1_000_000),
    'test_pressure': lambda value, name: number(value, name, 0, 1_000_000),
    'valve_temperature': lambda value, name: number(value, name, 0, 1_000_000),
    'backflow_ratio': lambda value, name: number(value, name, 0, 1_000_000),
    'shift_minutes': lambda value, name: number(value, name, 0, 1_000_000),
    'setup_delay': lambda value, name: number(value, name, 0, 1_000_000),
    'supply_drift': lambda value, name: number(value, name, 0, 1_000_000),
    'capacity_slack': lambda value, name: number(value, name, 0, 1_000_000),
    'notices_age': lambda value, name: number(value, name, 0, 1_000_000),
    'isolation_distance': lambda value, name: number(value, name, 0, 1_000_000),
    'open_voters': lambda value, name: number(value, name, 0, 1_000_000),
    'clean_return_min': lambda value, name: number(value, name, 0, 1_000_000),
}


def supplier_value(value, label):
    if not isinstance(value,dict) or value.keys() != {'quantity','unit'}:
        raise ContractError('invalid_supplier_observation', label)
    quantity = number(value['quantity'], label, 0, 1_000_000)
    unit = text(value['unit'], label, 24)
    return quantity, unit


def decode_rated_kw(panel):
    rated_kw_series = panel.get('HXJ:rated-kw')
    if rated_kw_series is None:
        return ()
    reported_rated_kw, declared_unit = supplier_value(rated_kw_series, 'HXJ:rated-kw')
    if declared_unit == 'kW':
        converted = reported_rated_kw
    elif declared_unit == 'W':
        converted = round(reported_rated_kw * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:rated-kw')
    indexed_rated_kw = amount(converted, 'rated_kw', 0, 10000, 3)
    return ('rated_kw', indexed_rated_kw, 'kW')



def decode_coupling_span(panel):
    coupling_span_series = panel.get('HXJ:coupling-span')
    if coupling_span_series is None:
        return ()
    reported_coupling_span, declared_unit = supplier_value(coupling_span_series, 'HXJ:coupling-span')
    if declared_unit == 'mm':
        converted = reported_coupling_span
    elif declared_unit == 'cm':
        converted = round(reported_coupling_span * 10, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:coupling-span')
    indexed_coupling_span = amount(converted, 'coupling_span', 0, 3000, 3)
    return ('coupling_span', indexed_coupling_span, 'mm')



def decode_tariff_level(panel):
    tariff_level_series = panel.get('HXJ:tariff-level')
    if tariff_level_series is None:
        return ()
    reported_tariff_level, declared_unit = supplier_value(tariff_level_series, 'HXJ:tariff-level')
    if declared_unit == 'grade':
        converted = reported_tariff_level
    elif declared_unit == 'grade':
        converted = round(reported_tariff_level * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:tariff-level')
    indexed_tariff_level = amount(converted, 'tariff_level', 0, 10, 0)
    return ('tariff_level', indexed_tariff_level, 'grade')



def decode_manifold_loss(panel):
    manifold_loss_series = panel.get('HXJ:manifold-loss')
    if manifold_loss_series is None:
        return ()
    reported_manifold_loss, declared_unit = supplier_value(manifold_loss_series, 'HXJ:manifold-loss')
    if declared_unit == 'kPa':
        converted = reported_manifold_loss
    elif declared_unit == 'Pa':
        converted = round(reported_manifold_loss * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:manifold-loss')
    indexed_manifold_loss = amount(converted, 'manifold_loss', 0, 2000, 3)
    return ('manifold_loss', indexed_manifold_loss, 'kPa')



def decode_return_depth(panel):
    return_depth_series = panel.get('HXJ:return-depth')
    if return_depth_series is None:
        return ()
    reported_return_depth, declared_unit = supplier_value(return_depth_series, 'HXJ:return-depth')
    if declared_unit == 'm':
        converted = reported_return_depth
    elif declared_unit == 'cm':
        converted = round(reported_return_depth * 0.01, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:return-depth')
    indexed_return_depth = amount(converted, 'return_depth', 0, 25000, 3)
    return ('return_depth', indexed_return_depth, 'm')



def decode_water_velocity(panel):
    water_velocity_series = panel.get('HXJ:water-velocity')
    if water_velocity_series is None:
        return ()
    reported_water_velocity, declared_unit = supplier_value(water_velocity_series, 'HXJ:water-velocity')
    if declared_unit == 'm/s':
        converted = reported_water_velocity
    elif declared_unit == 'm/s':
        converted = round(reported_water_velocity * 1, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:water-velocity')
    indexed_water_velocity = amount(converted, 'water_velocity', 0, 200, 3)
    return ('water_velocity', indexed_water_velocity, 'm/s')



def decode_transfer_energy(panel):
    transfer_energy_series = panel.get('HXJ:transfer-energy')
    if transfer_energy_series is None:
        return ()
    reported_transfer_energy, declared_unit = supplier_value(transfer_energy_series, 'HXJ:transfer-energy')
    if declared_unit == 'kW':
        converted = reported_transfer_energy
    elif declared_unit == 'W':
        converted = round(reported_transfer_energy * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:transfer-energy')
    indexed_transfer_energy = amount(converted, 'transfer_energy', 0, 10000, 3)
    return ('transfer_energy', indexed_transfer_energy, 'kW')



def decode_commissioning_kw(panel):
    commissioning_kw_series = panel.get('HXJ:commissioning-kw')
    if commissioning_kw_series is None:
        return ()
    reported_commissioning_kw, declared_unit = supplier_value(commissioning_kw_series, 'HXJ:commissioning-kw')
    if declared_unit == 'kW':
        converted = reported_commissioning_kw
    elif declared_unit == 'W':
        converted = round(reported_commissioning_kw * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:commissioning-kw')
    indexed_commissioning_kw = amount(converted, 'commissioning_kw', 0, 10000, 3)
    return ('commissioning_kw', indexed_commissioning_kw, 'kW')



def decode_test_pressure(panel):
    test_pressure_series = panel.get('HXJ:test-pressure')
    if test_pressure_series is None:
        return ()
    reported_test_pressure, declared_unit = supplier_value(test_pressure_series, 'HXJ:test-pressure')
    if declared_unit == 'kPa':
        converted = reported_test_pressure
    elif declared_unit == 'Pa':
        converted = round(reported_test_pressure * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:test-pressure')
    indexed_test_pressure = amount(converted, 'test_pressure', 0, 2000, 3)
    return ('test_pressure', indexed_test_pressure, 'kPa')



def decode_valve_temperature(panel):
    valve_temperature_series = panel.get('HXJ:valve-temperature')
    if valve_temperature_series is None:
        return ()
    reported_valve_temperature, declared_unit = supplier_value(valve_temperature_series, 'HXJ:valve-temperature')
    if declared_unit == 'C':
        converted = reported_valve_temperature
    elif declared_unit == 'deciC':
        converted = round(reported_valve_temperature * 0.1, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:valve-temperature')
    indexed_valve_temperature = amount(converted, 'valve_temperature', 0, 300, 2)
    return ('valve_temperature', indexed_valve_temperature, 'C')



def decode_backflow_ratio(panel):
    backflow_ratio_series = panel.get('HXJ:backflow-ratio')
    if backflow_ratio_series is None:
        return ()
    reported_backflow_ratio, declared_unit = supplier_value(backflow_ratio_series, 'HXJ:backflow-ratio')
    if declared_unit == 'percent':
        converted = reported_backflow_ratio
    elif declared_unit == 'fraction':
        converted = round(reported_backflow_ratio * 100, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:backflow-ratio')
    indexed_backflow_ratio = amount(converted, 'backflow_ratio', 0, 100, 3)
    return ('backflow_ratio', indexed_backflow_ratio, 'percent')



def decode_shift_minutes(panel):
    shift_minutes_series = panel.get('HXJ:shift-minutes')
    if shift_minutes_series is None:
        return ()
    reported_shift_minutes, declared_unit = supplier_value(shift_minutes_series, 'HXJ:shift-minutes')
    if declared_unit == 'min':
        converted = reported_shift_minutes
    elif declared_unit == 's':
        converted = round(reported_shift_minutes * 0.016666666666666666, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:shift-minutes')
    indexed_shift_minutes = amount(converted, 'shift_minutes', 0, 10000, 2)
    return ('shift_minutes', indexed_shift_minutes, 'min')



def decode_setup_delay(panel):
    setup_delay_series = panel.get('HXJ:setup-delay')
    if setup_delay_series is None:
        return ()
    reported_setup_delay, declared_unit = supplier_value(setup_delay_series, 'HXJ:setup-delay')
    if declared_unit == 'min':
        converted = reported_setup_delay
    elif declared_unit == 's':
        converted = round(reported_setup_delay * 0.016666666666666666, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:setup-delay')
    indexed_setup_delay = amount(converted, 'setup_delay', 0, 10000, 2)
    return ('setup_delay', indexed_setup_delay, 'min')



def decode_supply_drift(panel):
    supply_drift_series = panel.get('HXJ:supply-drift')
    if supply_drift_series is None:
        return ()
    reported_supply_drift, declared_unit = supplier_value(supply_drift_series, 'HXJ:supply-drift')
    if declared_unit == 'C':
        converted = reported_supply_drift
    elif declared_unit == 'deciC':
        converted = round(reported_supply_drift * 0.1, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:supply-drift')
    indexed_supply_drift = amount(converted, 'supply_drift', 0, 300, 2)
    return ('supply_drift', indexed_supply_drift, 'C')



def decode_capacity_slack(panel):
    capacity_slack_series = panel.get('HXJ:capacity-slack')
    if capacity_slack_series is None:
        return ()
    reported_capacity_slack, declared_unit = supplier_value(capacity_slack_series, 'HXJ:capacity-slack')
    if declared_unit == 'kW':
        converted = reported_capacity_slack
    elif declared_unit == 'W':
        converted = round(reported_capacity_slack * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:capacity-slack')
    indexed_capacity_slack = amount(converted, 'capacity_slack', 0, 10000, 3)
    return ('capacity_slack', indexed_capacity_slack, 'kW')



def decode_notices_age(panel):
    notices_age_series = panel.get('HXJ:notices-age')
    if notices_age_series is None:
        return ()
    reported_notices_age, declared_unit = supplier_value(notices_age_series, 'HXJ:notices-age')
    if declared_unit == 'days':
        converted = reported_notices_age
    elif declared_unit == 'weeks':
        converted = round(reported_notices_age * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:notices-age')
    indexed_notices_age = amount(converted, 'notices_age', 0, 18250, 0)
    return ('notices_age', indexed_notices_age, 'days')



def decode_isolation_distance(panel):
    isolation_distance_series = panel.get('HXJ:isolation-distance')
    if isolation_distance_series is None:
        return ()
    reported_isolation_distance, declared_unit = supplier_value(isolation_distance_series, 'HXJ:isolation-distance')
    if declared_unit == 'm':
        converted = reported_isolation_distance
    elif declared_unit == 'cm':
        converted = round(reported_isolation_distance * 0.01, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:isolation-distance')
    indexed_isolation_distance = amount(converted, 'isolation_distance', 0, 25000, 3)
    return ('isolation_distance', indexed_isolation_distance, 'm')



def decode_open_voters(panel):
    open_voters_series = panel.get('HXJ:open-voters')
    if open_voters_series is None:
        return ()
    reported_open_voters, declared_unit = supplier_value(open_voters_series, 'HXJ:open-voters')
    if declared_unit == 'count':
        converted = reported_open_voters
    elif declared_unit == 'count':
        converted = round(reported_open_voters * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:open-voters')
    indexed_open_voters = amount(converted, 'open_voters', 0, 10000, 0)
    return ('open_voters', indexed_open_voters, 'count')



def decode_clean_return_min(panel):
    clean_return_min_series = panel.get('HXJ:clean-return-min')
    if clean_return_min_series is None:
        return ()
    reported_clean_return_min, declared_unit = supplier_value(clean_return_min_series, 'HXJ:clean-return-min')
    if declared_unit == 'min':
        converted = reported_clean_return_min
    elif declared_unit == 's':
        converted = round(reported_clean_return_min * 0.016666666666666666, 2)
    else:
        raise ContractError('unmapped_supplier_unit', 'HXJ:clean-return-min')
    indexed_clean_return_min = amount(converted, 'clean_return_min', 0, 10000, 2)
    return ('clean_return_min', indexed_clean_return_min, 'min')


WORKSHEET_NAME = 'commission_sheet'


def append_supplier_record(row):
    shipment = row.get(WORKSHEET_NAME)
    if shipment is None:
        return row
    if not isinstance(shipment,dict) or shipment.keys() != {'meter_batch','signed_at','observations'}:
        raise ContractError('invalid_supplier_document', WORKSHEET_NAME)
    signer = key(shipment['meter_batch'], 'meter_batch')
    signed = instant(shipment['signed_at'], 'signed_at')
    panel = shipment['observations']
    if isinstance(panel,dict) is False or not panel:
        raise ContractError('empty_supplier_observations', WORKSHEET_NAME)
    previous_stamp = row.get('received_at', signed)
    if instant(previous_stamp, 'received_at') < signed:
        raise ContractError('future_supplier_document', signer)
    raw = {key: value for key, value in row.items() if key!=WORKSHEET_NAME}
    converters = (
        ('HXJ:rated-kw', decode_rated_kw),
        ('HXJ:coupling-span', decode_coupling_span),
        ('HXJ:tariff-level', decode_tariff_level),
        ('HXJ:manifold-loss', decode_manifold_loss),
        ('HXJ:return-depth', decode_return_depth),
        ('HXJ:water-velocity', decode_water_velocity),
        ('HXJ:transfer-energy', decode_transfer_energy),
        ('HXJ:commissioning-kw', decode_commissioning_kw),
        ('HXJ:test-pressure', decode_test_pressure),
        ('HXJ:valve-temperature', decode_valve_temperature),
        ('HXJ:backflow-ratio', decode_backflow_ratio),
        ('HXJ:shift-minutes', decode_shift_minutes),
        ('HXJ:setup-delay', decode_setup_delay),
        ('HXJ:supply-drift', decode_supply_drift),
        ('HXJ:capacity-slack', decode_capacity_slack),
        ('HXJ:notices-age', decode_notices_age),
        ('HXJ:isolation-distance', decode_isolation_distance),
        ('HXJ:open-voters', decode_open_voters),
        ('HXJ:clean-return-min', decode_clean_return_min),
    )
    roster = {name for name,_ in converters}
    invalid = panel.keys() - roster
    if invalid:
        raise ContractError('unknown_supplier_metric', min(invalid))
    worksheet = {'batch':signer,'signed_at':signed,'unit_map':{},'kind':'heat_transfer'}
    for header, decoder in converters:
        verified = decoder(panel)
        if not verified:
            continue
        measurement, net_value, unit = verified
        if measurement in raw and raw[measurement] != net_value:
            raise ContractError('supplier_value_disagrees', header)
        raw[measurement] = net_value
        worksheet['unit_map'][measurement] = unit
    raw['source_trace'] = worksheet
    raw['received_at'] = previous_stamp
    return raw


def validate_supplier_trace(published, name):
    if not isinstance(published,dict) or published.keys() != {'batch','signed_at','unit_map','kind'}:
        raise ContractError('invalid_supplier_trace',name)
    if published['kind'] != 'heat_transfer':
        raise ContractError('unexpected_supplier_source',name)
    units = published['unit_map']
    unit_reference = {'rated_kw': 'kW', 'coupling_span': 'mm', 'tariff_level': 'grade', 'manifold_loss': 'kPa', 'return_depth': 'm', 'water_velocity': 'm/s', 'transfer_energy': 'kW', 'commissioning_kw': 'kW', 'test_pressure': 'kPa', 'valve_temperature': 'C', 'backflow_ratio': 'percent', 'shift_minutes': 'min', 'setup_delay': 'min', 'supply_drift': 'C', 'capacity_slack': 'kW', 'notices_age': 'days', 'isolation_distance': 'm', 'open_voters': 'count', 'clean_return_min': 'min'}
    if not isinstance(units,dict) or not units or any(unit_reference.get(field) != unit for field,unit in units.items()):
        raise ContractError('unmapped_supplier_trace',name)
    return {'batch':key(published['batch']), 'signed_at':instant(published['signed_at'],name),
             'unit_map':units, 'kind':'heat_transfer'}

REQUIRED = frozenset(())


def verify(row, existing):
    for starts, stops in (('available_from', 'available_to'),):
        begin, end = row.junction_specs.get(starts), row.junction_specs.get(stops)
        if (begin is None) != (end is None) or (begin is not None and begin >= end):
            raise ContractError('invalid_listing_window', row.ref)
    if not row.token_weights():
        raise ContractError('empty_search_index', row.ref)
    earlier = existing.get(row.ref)
    observed = row.junction_specs.get('received_at')
    if earlier and observed is not None and earlier.get('received_at', 0) > observed:
        raise ContractError('late_listing_update', row.ref)
