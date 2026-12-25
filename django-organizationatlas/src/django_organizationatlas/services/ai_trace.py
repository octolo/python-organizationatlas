"""Record optional AI calls in django-aiproviders Handle traces."""

from __future__ import annotations

from typing import Any


class AICallTrace:
    """Collect Handle traces for one extraction run."""

    def __init__(self) -> None:
        self.handle_ids: list[int] = []
        self.usage = {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "total_cost": 0.0,
        }
        self.available = django_aiproviders_ready()

    def __call__(self, event: dict[str, Any]) -> None:
        handle = record_ai_call(event)
        raw_usage = event.get("usage")
        usage = raw_usage if isinstance(raw_usage, dict) else {}
        input_tokens = _as_int(usage.get("input_tokens") or usage.get("prompt_tokens"))
        output_tokens = _as_int(usage.get("output_tokens") or usage.get("completion_tokens"))
        self.usage["input_tokens"] += input_tokens
        self.usage["output_tokens"] += output_tokens
        self.usage["total_tokens"] += _as_int(usage.get("total_tokens")) or (input_tokens + output_tokens)
        self.usage["total_cost"] += _as_float(usage.get("total_cost"))
        if handle is not None and getattr(handle, "pk", None):
            self.handle_ids.append(handle.pk)

    def attach(self, result: dict[str, Any]) -> dict[str, Any]:
        ai_info = dict(result.get("ai") or {})
        ai_info["usage"] = dict(self.usage)
        ai_info["handle_ids"] = list(self.handle_ids)
        if not self.available:
            ai_info["trace"] = "django_aiproviders is not installed or not in INSTALLED_APPS."
        result = dict(result)
        result["ai"] = ai_info
        return result


def django_aiproviders_ready() -> bool:
    """Return whether Handle traces can be persisted."""
    try:
        from django.apps import apps
    except Exception:
        return False
    return apps.is_installed("django_aiproviders")


def record_ai_call(event: dict[str, Any]):
    """Persist one AI call through django-aiproviders when available."""
    if not django_aiproviders_ready():
        return None
    try:
        from django_aiproviders.traces import record_handle
    except ImportError:
        return None
    return record_handle(
        instruction=str(event.get("instruction") or ""),
        context=event.get("context") if isinstance(event.get("context"), dict) else {},
        provider_name=str(event.get("provider_name") or ""),
        model_name=str(event.get("model_name") or event.get("provider_name") or "unknown"),
        usage=event.get("usage") if isinstance(event.get("usage"), dict) else {},
        response=event.get("response"),
    )


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _as_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
