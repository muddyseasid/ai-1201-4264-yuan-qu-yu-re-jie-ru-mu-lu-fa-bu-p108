from .journal import TransferRegister
from .schema import ContractError, HeatDispatch, JunctionReview, boolean, checksum, encode, instant, integer, key, text

from .junction_terms import service as junction_terms
from .exchange_directory import service as exchange_directory
from .pipe_transfers import service as pipe_transfers
from .commission_checks import service as commission_checks
from .supply_window import service as supply_window
from .closure_notices import service as closure_notices
from .junction_dispatch import service as junction_dispatch
from .field_receipts import contracts as receipt_contracts
from .field_receipts import ranking as receipt_ranking
from .field_receipts import service as receipt_service

ORDER = (junction_terms, exchange_directory, pipe_transfers, commission_checks, supply_window, closure_notices, junction_dispatch)
OPERATORS = {module.STAGE: module for module in ORDER}
LEXICON, INVENTORY, *RULES, DELIVERY = ORDER
PROTECTED = ('closure_notices',)


def parse_operations(raw):
    commands = raw.get('operations', {})
    if not isinstance(commands, dict) or set(commands) - OPERATORS.keys():
        raise ContractError('unknown_stage', 'operation keys must identify known stages')
    for stage, items in commands.items():
        if not isinstance(items, list) or len(items) > 1000:
            raise ContractError('invalid_patch', stage)
    return commands


def parse_blocks(raw):
    items = raw.get('withdrawals', {})
    if not isinstance(items, dict) or len(items) > 1000:
        raise ContractError('invalid_withdrawals', 'withdrawals must be keyed by reference')
    return {key(ref, 'reference'): boolean(block, ref) for ref, block in items.items()}


def parse_release(raw):
    unexpected = raw.keys() - {'command', 'expected', 'reason', 'operations', 'withdrawals', 'restore'}
    if unexpected:
        raise ContractError('unknown_release_field', min(unexpected))
    identifier = key(raw.get('command'), 'command')
    expected = integer(raw.get('expected'), 'expected', 0, 2**63 - 1)
    restore = raw.get('restore')
    if restore is not None:
        restore = integer(restore, 'restore', 0, 2**63 - 1)
    return identifier, expected, text(raw.get('reason'), 'reason'), restore


class ExchangeDesk:
    def __init__(self, filename):
        self.journal = TransferRegister(filename)

    def publish(self, raw):
        identifier, expected, reason, restore = parse_release(raw)
        commands = parse_operations(raw)
        withdrawals = parse_blocks(raw)
        if restore is not None and (commands or withdrawals):
            raise ContractError('mixed_restore', 'restore must be submitted independently')
        digest = checksum(raw)
        with self.journal.transaction(change=True) as db:
            replay = self.journal.load_replay(db, identifier, digest)
            if replay is not None:
                return replay | {'replayed': True}
            previous = self.journal.head(db)
            if previous != expected:
                raise ContractError('revision_conflict', f'expected {expected}, current {previous}')
            if restore is not None and not db.execute('SELECT 1 FROM releases WHERE revision=?', (restore,)).fetchone():
                raise ContractError('unknown_release', str(restore))
            current = self.journal.read_profiles(db, previous)
            if restore is None:
                source = current
            else:
                source = self.journal.read_profiles(db, restore)
                for stage in PROTECTED:
                    if stage in current:
                        source[stage] = current[stage]
            revision = previous + 1
            bindings = {stage: profile for stage, (profile, _, _) in source.items()}
            rejected = {}
            changes = {}
            for stage, operations in commands.items():
                module = OPERATORS[stage]
                profile, old_sum, original = current.get(stage, (0, '', []))
                rows, failures = module.apply_patch(original, operations, revision)
                if failures:
                    rejected[stage] = failures
                if checksum(rows) != old_sum and (rows or original):
                    index = module.index_rows if module is INVENTORY else None
                    self.journal.build_profile(db, stage, revision, (profile, original), rows, index)
                    bindings[stage] = revision
                    changes[stage] = {'before': len(original), 'after': len(rows)}
            if not changes and not withdrawals and restore is None:
                revision = previous
            else:
                self.journal.commit_release(db, revision, previous, restore, reason, bindings, withdrawals)
            receipt = dict(revision=revision, parent=previous, restored_from=restore,
                           profiles=bindings, changes=changes, rejected=rejected,
                           withdrawal_changes=len(withdrawals), replayed=False)
            db.execute('INSERT INTO commands VALUES (?,?,?)', (identifier, digest, encode(receipt)))
            return receipt

    def lookup(self, raw, actor=None):
        demand = HeatDispatch.parse(raw, actor)
        with self.journal.transaction(change=True) as db:
            revision = self.journal.head(db)
            source = self.journal.read_profiles(db, revision)
            frame = JunctionReview(demand, previous_dispatch=self.journal.remembered(db, demand),
                          withdrawn=self.journal.withdrawal_refs(db))

            # 现场回执只在“同工况 + 同接入管段纪元”下影响排位；管段改版后旧回执被隔离。
            condition_key = receipt_contracts.condition_key(demand)
            pipe_version = source.get(pipe_transfers.STAGE, (0, '', []))[0]
            segment_epoch = receipt_contracts.segment_epoch(pipe_version)
            receipt_history = self.journal.receipt_history(db, condition_key, segment_epoch)
            frame.feedback = receipt_history
            frame.internal['condition_key'] = condition_key
            frame.internal['segment_epoch'] = segment_epoch

            for module in ORDER:
                profile, digest, rows = source.get(module.STAGE, (0, '', []))
                frame.plant_profiles[module.STAGE] = {'version': profile, 'digest': digest[:16]}
                if module is INVENTORY:
                    pipe_transfers.prepare(frame, source.get(pipe_transfers.STAGE, (0, '', []))[2])
                    frame.indexed = self.journal.find_refs(db, module.STAGE, profile, frame.coupling_terms)
                if module is DELIVERY:
                    # 回执票必须在交付门槛排序之前进入总分与名次键。
                    receipt_ranking.apply_frame(frame, receipt_history,
                                                condition_key=condition_key, segment_epoch=segment_epoch)
                module.evaluate(frame, rows)
            exposure = self.journal.record_lookup(db, demand, revision, frame.energy_trace.get('remember'),
                                                  len(frame.junction_offers), frame.energy_trace.pop('allocation', None))
            self.journal.save_recommendation_snapshot(
                db, exposure, condition_key, segment_epoch, revision,
                [item['ref'] for item in frame.junction_offers])
        for private_field in ('remember',):
            frame.energy_trace.pop(private_field, None)
        return {'revision': revision, 'request': exposure, 'profiles': frame.plant_profiles, 'result': frame.junction_offers,
                'context': frame.energy_trace, 'reasons': dict(sorted(frame.closure_reasons.items()))}

    def feedback(self, raw, actor=None):
        with self.journal.transaction(change=True) as db:
            return receipt_service.submit(db, raw, actor)

    def status(self):
        with self.journal.transaction() as db:
            parent = self.journal.head(db)
            current = self.journal.read_profiles(db, parent)
            history = [dict(row) for row in db.execute('SELECT * FROM releases ORDER BY revision DESC LIMIT 15')]
            return {'revision': parent, 'history': history,
                    'withdrawn': sorted(self.journal.withdrawal_refs(db)),
                    'receipts': self.journal.receipt_count(db),
                    'profiles': {stage: {'version': ver, 'rows': len(rows), 'digest': digest[:16]}
                                 for stage, (ver, digest, rows) in current.items()}}
