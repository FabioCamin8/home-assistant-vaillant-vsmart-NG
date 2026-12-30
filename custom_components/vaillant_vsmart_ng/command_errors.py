"""Describe a failed cloud command without its request or response.

The text and traceback of the library's exceptions can include raw response bodies and
account IDs, so neither is logged.
"""

from __future__ import annotations

from vaillant_netatmo_api_ng import ApiException, NonOkResponseException


def describe_error(ex: ApiException | NonOkResponseException) -> str:
    """Return the exception type and, when there is one, the HTTP status."""

    response = getattr(ex, "response", None)
    status = response.get("status_code") if isinstance(response, dict) else None
    name = type(ex).__name__
    return name if status is None else f"{name}, HTTP {status}"
