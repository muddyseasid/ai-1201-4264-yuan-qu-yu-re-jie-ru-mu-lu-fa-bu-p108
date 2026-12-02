"""兼容别名包：``heatjunction.receipts`` 即 :mod:`heatjunction.field_receipts`。"""

from ..field_receipts import *  # noqa: F401,F403
from ..field_receipts import (  # noqa: F401
    ReceiptEntry, ReceiptSheet, VOTE_NAME, apply_frame, build_response,
    condition_key, history_adjustment, history_view, parse_feedback, rank_order,
    reputation_rate, segment_epoch, submit,
    parse_receipt, parse_feedback_document, evaluate_receipts, apply_receipts,
    receipt_adjustment,
)
