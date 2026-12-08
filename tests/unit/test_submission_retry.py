import pytest

from indico.errors import IndicoRequestError
from indico.queries import RetrySubmission
from indico.types.submission import SubmissionRetries

AUDIT = {
    "id": 21,
    "submissionId": 2,
    "previousStatus": "FAILED",
    "previousErrors": "the original failure",
    "retryErrors": None,
}


def retry_response(**row):
    return {"data": {"retrySubmissions": [{"id": 2, "status": "PROCESSING", **row}]}}


def test_retry_submission_preserves_default_selection():
    request = RetrySubmission([2])
    assert "retryResult" not in request.query
    result = request.process_response(retry_response(retries=[AUDIT]))[0]
    assert isinstance(result.retries[0], SubmissionRetries)


def test_retry_submission_returns_exact_audit_when_requested():
    request = RetrySubmission([2], with_retry_result=True)
    assert "retryResult" in request.query
    result = request.process_response(
        retry_response(retries=[{**AUDIT, "id": 22}], retryResult=AUDIT)
    )[0]
    assert result.retries[0].id == 22
    assert isinstance(result.retry_result, SubmissionRetries)
    assert result.retry_result.id == 21
    assert result.retry_result.submission_id == 2
    assert result.retry_result.previous_status == "FAILED"
    assert result.retry_result.previous_errors == "the original failure"
    assert result.retry_result.retry_errors is None


@pytest.mark.parametrize(
    "audit",
    [
        {},
        {"retryResult": None},
        {"retryResult": {**AUDIT, "submissionId": 3}},
        {"retryResult": {**AUDIT, "id": True}},
        {"retryResult": {**AUDIT, "retryErrors": 5}},
        {"retryResult": {"id": 21, "submissionId": 2, "previousStatus": "FAILED"}},
    ],
)
def test_retry_submission_does_not_infer_missing_or_malformed_audit(audit):
    request = RetrySubmission([2], with_retry_result=True)
    with pytest.raises(IndicoRequestError, match="Missing or invalid retry result"):
        request.process_response(retry_response(retries=[AUDIT], **audit))


def test_retry_submission_accepts_empty_result():
    request = RetrySubmission([2], with_retry_result=True)
    assert request.process_response({"data": {"retrySubmissions": []}}) == []
