"""回执历史到排位票的映射。

规则刻意做成**累计、平滑、有界**：

* 只统计同工况、同接入管段纪元下已入账的回执（去重由写入层保证）；
* 用 Beta(1,1) 先验把接通率收缩到 ``(0, 1)``，零历史为中性；
* 票值 = ``VOTE_WEIGHT * (2*rate - 1)``，范围 ``[-VOTE_WEIGHT, +VOTE_WEIGHT]``。

于是：

* 刚试接失败、此前没有接通记录的站只得到温和负票，不会被重新顶到第一；
* 此前多次接通、仅最近一次失手的站，只要累计接通数多于失败数，票值仍为正，
  不会被一次失败压到末尾而漏掉；
* 回执只作为排序软信号（与其它业务票一起进入总分与名次键），不淘汰候选。
"""

from .contracts import DETAIL_FIELD, PRIOR_FAILURE, PRIOR_SUCCESS, VOTE_NAME, VOTE_WEIGHT


def reputation_rate(successes: int, failures: int) -> float:
    total = successes + failures
    return (successes + PRIOR_SUCCESS) / (total + PRIOR_SUCCESS + PRIOR_FAILURE)


def history_adjustment(successes: int, failures: int) -> float:
    return VOTE_WEIGHT * (2.0 * reputation_rate(successes, failures) - 1.0)


def history_view(history: dict) -> dict:
    successes = int(history.get('success', 0))
    failures = int(history.get('failure', 0))
    return {
        'success': successes,
        'failure': failures,
        'trials': int(history.get('trials', successes + failures)),
        'rate': round(reputation_rate(successes, failures), 8),
        'vote': round(history_adjustment(successes, failures), 8),
    }


def apply_frame(frame, history: dict | None = None, *, condition_key: str | None = None,
                segment_epoch: str | None = None) -> dict:
    """把回执累计历史作为一张票投给仍在候选集合里的交接口。"""
    history = history or {}
    applied = {}
    for ref, entry in tuple(frame.usable_couplings.items()):
        stats = history.get(ref)
        if not stats:
            continue
        view = history_view(stats)
        amount = history_adjustment(view['success'], view['failure'])
        info = dict(view)
        frame.usable_couplings[ref] = entry.vote(VOTE_NAME, amount, **{DETAIL_FIELD: info})
        applied[ref] = info
    frame.energy_trace['field_receipts'] = {
        'condition_key': condition_key or frame.internal.get('condition_key'),
        'segment_epoch': segment_epoch or frame.internal.get('segment_epoch'),
        'tracked_refs': len(history),
        'applied_refs': len(applied),
        'history': {ref: history_view(stats) for ref, stats in sorted(history.items())},
        'applied': applied,
    }
    return frame.energy_trace['field_receipts']


def rank_order(frame, history: dict | None = None):
    """供单元/回查使用：按与发布阶段一致的名次键返回排位（含回执票后的总分）。"""
    apply_frame(frame, history)
    return tuple(ref for _, ref in frame.ordered())
