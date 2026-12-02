"""现场试接回执模块（M8）：回执契约、工况/管段纪元绑定与历史排位票。"""

from .contracts import (
    ReceiptEntry,
    ReceiptSheet,
    VOTE_NAME,
    condition_key,
    normalize_outcome,
    parse_feedback,
    segment_epoch,
)
from .ranking import apply_frame, history_adjustment, history_view, rank_order, reputation_rate
from .service import build_response, submit

__all__ = (
    'ReceiptEntry',
    'ReceiptSheet',
    'VOTE_NAME',
    'condition_key',
    'normalize_outcome',
    'parse_feedback',
    'segment_epoch',
    'apply_frame',
    'history_adjustment',
    'history_view',
    'rank_order',
    'reputation_rate',
    'submit',
    'build_response',
    # 便于按动作命名导入的别名
    'parse_receipt',
    'parse_feedback_document',
    'evaluate_receipts',
    'apply_receipts',
    'receipt_adjustment',
)

parse_receipt = parse_feedback
parse_feedback_document = parse_feedback
evaluate_receipts = apply_frame
apply_receipts = apply_frame
receipt_adjustment = history_adjustment
