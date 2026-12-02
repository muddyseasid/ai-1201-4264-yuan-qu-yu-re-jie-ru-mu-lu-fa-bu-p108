"""现场试接回执（field outcomes）的契约与纯规则。

班组通过原检索入口拿到推荐曝光（``lookups`` 行，即响应里的 ``request``），
试接后按曝光提交回执。回执只允许填报原推荐列出的交接口；同一张回执按
``command`` 幂等：同命令同内容重试返回原回执且只计一次，同命令不同内容返回
``feedback_conflict``。排序使用按工况聚合的累计接通历史，用贝叶斯平滑把
单次失手的影响压成有界调整，既不会把刚失败的站重新顶到第一，也不会让多次
接通的站被一次失败压到末尾。
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import time

from ..schema import ContractError, encode, instant, key, phrase


VOTE_NAME = 'field_receipts'
DETAIL_FIELD = 'field_receipt'

# 平滑先验：Beta(PRIOR_SUCCESS, PRIOR_FAILURE)，零历史时声望为中性。
PRIOR_SUCCESS = 1.0
PRIOR_FAILURE = 1.0
# 回执票的最大权重（绝对值）。与既有业务票同量级，只作排序软信号，不淘汰候选。
VOTE_WEIGHT = 1.0
MAX_ENTRIES = 200


COMMAND_FIELDS = ('command', 'receipt_id', 'feedback_id', 'receipt_no', 'receipt', 'id', 'ticket')
EXPOSURE_FIELDS = ('exposure', 'exposure_id', 'lookup_id', 'lookup', 'request_id', 'request', 'exposure_ref')
TIME_FIELDS = ('at', 'submitted_at', 'receipt_at', 'timestamp', 'time')
ACTOR_FIELDS = ('actor', 'submitter', 'operator', 'crew_actor')
ITEMS_FIELDS = (
    'items', 'entries', 'results', 'trials', 'trial_results', 'junctions',
    'reports', 'outcomes', 'lines', 'receipt_items', 'details',
)
REF_FIELDS = (
    'ref', 'junction_ref', 'junction_id', 'junction', 'interface_ref', 'interface',
    'coupling_ref', 'coupling', 'target', 'station_ref', 'station',
)
OUTCOME_FIELDS = (
    'outcome', 'result', 'status', 'state', 'verdict', 'trial_result', 'conclusion', 'connection_result',
)
BOOL_FIELDS = (
    'connected', 'is_connected', 'success', 'succeeded', 'ok', 'passed', 'reachable',
    'good', 'completed', 'linked', 'established', 'trial_ok',
)
NOTE_FIELDS = ('note', 'detail', 'reason', 'why', 'comment', 'message', 'remark')

SUCCESS_WORDS = frozenset({
    'success', 'succeeded', 'successful', 'connected', 'connect', 'ok', 'okay', 'pass', 'passed',
    'good', 'reachable', 'linked', 'established', 'completed', 'trial_success', 'trial-ok',
    'true', '1', '接通', '已接通', '接通成功', '成功', '试接成功', '通畅', '合格', '通过',
})
FAILURE_WORDS = frozenset({
    'failed', 'failure', 'fail', 'error', 'errored', 'rejected', 'denied', 'disconnected',
    'unreachable', 'no_connection', 'not_connected', 'not-connected', 'trial_failed',
    'trial-failed', 'miss', 'missed', 'false', '0', '失败', '未接通', '接通失败', '试接失败',
    '不通', '不合格', '拒收', '拒绝',
})


@dataclass(frozen=True, slots=True)
class ReceiptEntry:
    ref: str
    outcome: str  # 'success' | 'failure'
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class ReceiptSheet:
    command: str
    exposure: int
    at: int
    actor: str
    entries: tuple[ReceiptEntry, ...]
    digest: str
    fingerprint: str


def normalize_outcome(value) -> str:
    """把各种现场写法归一为 ``success`` / ``failure``。"""
    if isinstance(value, bool):
        return 'success' if value else 'failure'
    if isinstance(value, int):
        if value == 1:
            return 'success'
        if value == 0:
            return 'failure'
        raise ContractError('invalid_outcome', f'unsupported outcome code {value}')
    if not isinstance(value, str) or not value.strip():
        raise ContractError('invalid_outcome', 'outcome must be a non-empty result')
    word = phrase(value)
    if word in SUCCESS_WORDS:
        return 'success'
    if word in FAILURE_WORDS:
        return 'failure'
    # 容忍带修饰的写法，例如 “trial-success”、“连接:成功”。
    tokens = set(re.findall(r'[^\W_]+', word))
    if tokens & SUCCESS_WORDS and not (tokens & FAILURE_WORDS):
        return 'success'
    if tokens & FAILURE_WORDS and not (tokens & SUCCESS_WORDS):
        return 'failure'
    raise ContractError('invalid_outcome', value.strip()[:80])


def _first_present(raw: dict, names: tuple[str, ...]):
    for name in names:
        if name in raw and raw[name] is not None:
            return name, raw[name]
    return None, None


def _parse_entry(item, position: int) -> ReceiptEntry:
    if isinstance(item, str):
        raise ContractError('invalid_receipt_entry', f'entry {position} needs an outcome')
    if not isinstance(item, dict):
        raise ContractError('invalid_receipt_entry', f'entry {position} must be an object')
    _, ref_value = _first_present(item, REF_FIELDS)
    if ref_value is None:
        raise ContractError('missing_receipt_ref', f'entry {position} has no junction reference')
    reference = key(ref_value, 'receipt_ref')
    outcome = None
    _, outcome_value = _first_present(item, OUTCOME_FIELDS)
    if outcome_value is not None:
        outcome = normalize_outcome(outcome_value)
    else:
        bool_name, bool_value = _first_present(item, BOOL_FIELDS)
        if bool_name is not None and isinstance(bool_value, bool):
            outcome = 'success' if bool_value else 'failure'
        elif bool_name is not None:
            outcome = normalize_outcome(bool_value)
    if outcome is None:
        raise ContractError('missing_outcome', reference)
    _, note_value = _first_present(item, NOTE_FIELDS)
    detail = None
    if note_value is not None:
        if not isinstance(note_value, str) or not note_value.strip():
            raise ContractError('invalid_receipt_note', reference)
        detail = note_value.strip()[:200]
    return ReceiptEntry(reference, outcome, detail)


def _entry_container(raw: dict):
    name, container = _first_present(raw, ITEMS_FIELDS)
    if container is not None:
        return name, container
    if any(name in raw and raw[name] is not None for name in REF_FIELDS):
        return None, [raw]
    return None, None


def condition_key(demand) -> str:
    """工况指纹：规范化查询文本 + 作用域 + 全部业务事实；与回放时钟 ``at`` 无关。"""
    facts = demand.junction_specs
    payload = {
        'query': phrase(demand.query),
        'scope': demand.scope,
        'facts': {name: facts[name] for name in sorted(facts)},
    }
    return hashlib.sha256(encode(payload).encode('utf-8')).hexdigest()[:20]


def segment_epoch(pipe_profile_version) -> str:
    """接入管段版本纪元：pipe_transfers 配置每次内容变更都会生成新的 profile 版本。"""
    return f'pipe-segment:{int(pipe_profile_version or 0)}'


def parse_feedback(raw, actor=None) -> ReceiptSheet:
    if not isinstance(raw, dict):
        raise ContractError('invalid_receipt', 'receipt document must be an object')

    _, command_value = _first_present(raw, COMMAND_FIELDS)
    command = key(command_value, 'receipt_command') if command_value is not None else None

    _, exposure_value = _first_present(raw, EXPOSURE_FIELDS)
    if exposure_value is None:
        raise ContractError('missing_exposure', 'receipt must reference the find-junction exposure id')
    if type(exposure_value) is not int:
        raise ContractError('invalid_exposure', 'exposure must be the integer request id returned by find-junction')
    exposure = exposure_value
    if not 1 <= exposure <= 2**63 - 1:
        raise ContractError('invalid_exposure', 'exposure is out of range')

    _, at_value = _first_present(raw, TIME_FIELDS)
    submitted_at = instant(at_value, 'receipt_at') if at_value is not None else int(time.time())

    claimed_actor = None
    for name in ACTOR_FIELDS:
        if name in raw and raw[name] is not None:
            claimed_actor = key(raw[name], 'receipt_actor')
            break
    if actor is not None and claimed_actor is not None and claimed_actor != actor:
        raise ContractError('actor_mismatch', 'the receipt actor is determined by the gateway')
    sheet_actor = actor or claimed_actor or 'operator'
    sheet_actor = key(sheet_actor, 'receipt_actor')

    _, container = _entry_container(raw)
    if container is None:
        raise ContractError('missing_receipt_entries', 'receipt must list at least one trialed junction')
    if isinstance(container, dict):
        entries_raw = [dict({'ref': ref}, **(value if isinstance(value, dict) else {'outcome': value}))
                       for ref, value in container.items()]
    elif isinstance(container, (list, tuple)):
        entries_raw = list(container)
    else:
        raise ContractError('invalid_receipt_entries', 'receipt entries must be a list or object')
    if not 1 <= len(entries_raw) <= MAX_ENTRIES:
        raise ContractError('invalid_receipt_entries', f'receipt must contain 1..{MAX_ENTRIES} entries')

    entries = tuple(_parse_entry(item, position) for position, item in enumerate(entries_raw, 1))
    seen = set()
    for entry in entries:
        if entry.ref in seen:
            raise ContractError('duplicate_receipt_junction', entry.ref)
        seen.add(entry.ref)

    digest = hashlib.sha256(encode(raw).encode('utf-8')).hexdigest()
    semantic = {'exposure': exposure,
                'entries': sorted((entry.ref, entry.outcome) for entry in entries)}
    fingerprint = hashlib.sha256(encode(semantic).encode('utf-8')).hexdigest()
    if command is None:
        # 未显式给幂等键时，以规范化报文摘要派生稳定键：原样重试仍命中同一张回执。
        command = 'receipt-' + digest[:16]
    return ReceiptSheet(command=command, exposure=exposure, at=submitted_at, actor=sheet_actor,
                        entries=entries, digest=digest, fingerprint=fingerprint)
