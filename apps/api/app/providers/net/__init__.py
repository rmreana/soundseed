"""Single egress module (Gate A F-008). All outbound HTTP must use ``EgressClient``."""
from .safe_http import (
    EGRESS_HOSTS,
    OUTCOME_HTTP_STATUS,
    OUTCOME_INCOMPLETE,
    OUTCOME_NOT_SENT,
    OUTCOME_OK,
    PESSIMISTIC_ERROR_STATUSES,
    AttemptOutcome,
    EgressClient,
    HttpResult,
    http_status_of,
    ip_is_public,
    is_reportable_hostname,
    reportable_hostname,
    settles_at_zero,
    validate_url,
)

__all__ = ["EGRESS_HOSTS", "OUTCOME_HTTP_STATUS", "OUTCOME_INCOMPLETE", "OUTCOME_NOT_SENT", "OUTCOME_OK",
           "PESSIMISTIC_ERROR_STATUSES", "AttemptOutcome", "EgressClient", "HttpResult", "http_status_of", "ip_is_public", "is_reportable_hostname",
           "reportable_hostname", "settles_at_zero",
           "validate_url"]
