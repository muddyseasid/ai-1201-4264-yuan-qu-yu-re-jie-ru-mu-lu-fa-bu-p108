"""回执写入编排：幂等、原推荐校验收口、入账。

调用方（``ExchangeDesk.feedback``）已经打开一个 ``BEGIN IMMEDIATE`` 事务，
本模块只在该事务内读写，保证“拒收整张回执”时不会留下任何计数。
"""

import json
import time

from ..journal import TransferRegister
from ..schema import ContractError
from .contracts import parse_feedback


def build_response(sheet, snapshot, history=None, *, replayed=False):
    return {
        'command': sheet.command,
        'receipt_id': sheet.command,
        'id': sheet.command,
        'exposure': sheet.exposure,
        'exposure_id': sheet.exposure,
        'actor': sheet.actor,
        'at': sheet.at,
        'revision': snapshot['revision'],
        'condition_key': snapshot['condition_key'],
        'condition': snapshot['condition_key'],
        'segment_epoch': snapshot['segment_epoch'],
        'accepted': len(sheet.entries),
        'count': len(sheet.entries),
        'entries': [
            {'ref': entry.ref, 'outcome': entry.outcome, 'result': entry.outcome,
             'connected': entry.outcome == 'success',
             **({'note': entry.detail} if entry.detail else {})}
            for entry in sheet.entries
        ],
        'history': history or {},
        'replayed': replayed,
    }


def submit(db, raw, actor=None):
    sheet = parse_feedback(raw, actor)

    # 同一命令重试：同内容返回原回执；同命令不同内容是冲突（HTTP 409）。
    saved = TransferRegister.receipt_command(db, sheet.command)
    if saved is not None:
        saved_digest, stored = saved
        if saved_digest != sheet.digest:
            raise ContractError('feedback_conflict', sheet.command)
        return stored | {'replayed': True}

    snapshot = TransferRegister.recommendation_snapshot(db, sheet.exposure)
    if snapshot is None:
        raise ContractError('unknown_exposure', f'exposure {sheet.exposure} has no recorded recommendation')

    listed = set(json.loads(snapshot['refs']))
    for entry in sheet.entries:
        if entry.ref not in listed:
            # 回执填了原推荐没列出的交接口：整张回执拒收，不写任何条目。
            raise ContractError('receipt_junction_not_listed', entry.ref)

    receipt = build_response(sheet, snapshot)
    TransferRegister.insert_receipt_sheet(db, sheet, snapshot, receipt, int(time.time()))
    receipt['history'] = TransferRegister.receipt_history(
        db, snapshot['condition_key'], snapshot['segment_epoch'])
    return receipt
