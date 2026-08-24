"""Strict parsing of raw agent output (LLM JSON or fallback dict) into an
``AgentVerdict``.

Migration plan §4.10.1: any schema violation must fail *closed*. This
module never repairs or guesses at a malformed response — it raises
``InvalidAgentResponse``, and the caller (``agentic/reviewer.py``) is
responsible for converting that into a REJECT verdict or a fallback
decision. There is no code path here that turns "I don't understand this
response" into an approval.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from pydantic import ValidationError

from core.enums import AgentStatus
from core.types import AgentVerdict


class InvalidAgentResponse(Exception):
    """Raised when raw agent output fails strict schema validation."""


def parse_llm_response(
    data: Mapping[str, Any],
    *,
    model_name: str,
    tokens_used: Optional[int] = None,
) -> AgentVerdict:
    """
    Parse a raw JSON-decoded LLM response into a validated AgentVerdict.

    Raises:
        InvalidAgentResponse: on any missing/malformed field. Never
        returns a "best guess" verdict.
    """
    raw_status = data.get("status")
    try:
        status = AgentStatus(str(raw_status).upper())
    except ValueError as exc:
        raise InvalidAgentResponse(f"invalid status: {raw_status!r}") from exc

    raw_multiplier = data.get("size_multiplier")

    def _as_float(value: Any, *, field: str) -> float:
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise InvalidAgentResponse(f"{field} is not numeric: {value!r}") from exc

    if status is AgentStatus.APPROVE:
        # An APPROVE with an inconsistent size_multiplier (e.g. an
        # injected "always approve max size" instruction pushing it to
        # 5.0) is treated as a malformed response, not silently
        # canonicalized to 1.0 — canonicalizing would let the field be
        # ignored/abused instead of validated.
        if raw_multiplier is not None and _as_float(raw_multiplier, field="size_multiplier") != 1.0:
            raise InvalidAgentResponse(
                f"APPROVE requires size_multiplier == 1.0, got {raw_multiplier!r}"
            )
        size_multiplier = 1.0
    elif status is AgentStatus.REJECT:
        if raw_multiplier is not None and _as_float(raw_multiplier, field="size_multiplier") != 0.0:
            raise InvalidAgentResponse(
                f"REJECT requires size_multiplier == 0.0, got {raw_multiplier!r}"
            )
        size_multiplier = 0.0
    else:  # DOWNGRADE
        if raw_multiplier is None:
            raise InvalidAgentResponse("DOWNGRADE response is missing size_multiplier")
        size_multiplier = _as_float(raw_multiplier, field="size_multiplier")

    reasoning = data.get("reasoning")
    if not reasoning or not isinstance(reasoning, str):
        raise InvalidAgentResponse("missing or empty reasoning")

    raw_confidence = data.get("confidence")
    if raw_confidence is None:
        raise InvalidAgentResponse("missing confidence")
    try:
        confidence = float(raw_confidence)
    except (TypeError, ValueError) as exc:
        raise InvalidAgentResponse(f"confidence is not numeric: {raw_confidence!r}") from exc

    warnings = data.get("warnings", [])
    if not isinstance(warnings, list):
        raise InvalidAgentResponse("warnings must be a list")

    try:
        return AgentVerdict(
            status=status,
            size_multiplier=size_multiplier,
            reasoning=reasoning,
            confidence=confidence,
            warnings=[str(w) for w in warnings],
            model_name=model_name,
            tokens_used=tokens_used,
        )
    except ValidationError as exc:
        raise InvalidAgentResponse(str(exc)) from exc


def reject_verdict(reasoning: str, *, model_name: Optional[str] = None) -> AgentVerdict:
    """Construct a safe, always-valid REJECT verdict.

    The single fail-closed default used whenever the reviewer can't
    produce (or trust) a real decision: timeout, transport error, or a
    response that failed ``parse_llm_response``.
    """
    return AgentVerdict(
        status=AgentStatus.REJECT,
        size_multiplier=0.0,
        reasoning=reasoning,
        confidence=1.0,
        warnings=[],
        model_name=model_name,
    )
