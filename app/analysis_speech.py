"""Shared spoken presentation of canonical executed results."""
from app.result_contract import notification_text


def summarize_result(result):
    return notification_text(result)
