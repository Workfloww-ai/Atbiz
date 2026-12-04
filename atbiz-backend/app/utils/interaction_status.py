"""
Authoritative Sarvam Call Interaction Status Normalization & Lifecycle Guards.
"""

from typing import Optional

STATUS_MAP = {
    "initiated": "INITIATED",
    "ringing": "RINGING",
    "connected": "IN_PROGRESS",
    "in_progress": "IN_PROGRESS",
    "completed": "COMPLETED",
    "busy": "BUSY",
    "no_answer": "NO_ANSWER",
    "failed": "FAILED",
}

TERMINAL_INTERACTION_STATUSES = frozenset({"COMPLETED", "FAILED"})


def normalize_interaction_status(value: Optional[str]) -> str:
    """Normalizes Sarvam interaction status to the uppercase DB constraint set."""
    normalized = (value or "").strip().lower()
    if normalized not in STATUS_MAP:
        raise ValueError(f"Unsupported interaction status: {value!r}")
    return STATUS_MAP[normalized]


def resolve_next_interaction_status(
    existing_status: Optional[str],
    incoming_status: str,
) -> str:
    """
    Preserves an existing terminal status (COMPLETED or FAILED) against delayed,
    out-of-order, or conflicting updates.
    """
    if existing_status and existing_status.strip().upper() in TERMINAL_INTERACTION_STATUSES:
        return existing_status.strip().upper()
    return incoming_status
