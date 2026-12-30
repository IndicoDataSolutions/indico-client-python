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


def test_retry_submission_returns_audit_for_rejected_retry():
    request = RetrySubmission([2], with_retry_result=True)
    rejection = "Submission retried within 60s retry cooldown period"
    audit = {
        **AUDIT,
        "id": 22,
        "previousStatus": "PROCESSING",
        "previousErrors": None,
        "retryErrors": rejection,
    }
    result = request.process_response(
        retry_response(retries=[AUDIT], retryResult=audit)
    )[0]

    assert isinstance(result.retry_result, SubmissionRetries)
    assert result.retry_result.id == 22
    assert result.retry_result.previous_errors is None
    assert result.retry_result.retry_errors == rejection


@pytest.mark.parametrize("history_ids", [(909, 910), (910, 909)])
@pytest.mark.parametrize("result_id", [909, 910])
def test_overlapping_retries_return_the_audit_for_each_request(history_ids, result_id):
    audits = {
        909: {**AUDIT, "id": 909},
        910: {
            **AUDIT,
            "id": 910,
            "previousStatus": "PROCESSING",
            "previousErrors": None,
            "retryErrors": "Retry cooldown",
        },
    }
    request = RetrySubmission([2], with_retry_result=True)
    (result,) = request.process_response(
        retry_response(
            retries=[audits[i] for i in history_ids], retryResult=audits[result_id]
        )
    )
    assert [audit.id for audit in result.retries] == list(history_ids)
    assert isinstance(result.retry_result, SubmissionRetries)
    assert result.retry_result.id == result_id
    assert result.retry_result.retry_errors == audits[result_id]["retryErrors"]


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
    with pytest.raises(
        IndicoRequestError, match="Missing or invalid retry result for submission 2"
    ) as exc:
        request.process_response(retry_response(retries=[AUDIT], **audit))
    assert "may already have been accepted" in str(exc.value)
    assert "retry history before resubmitting" in str(exc.value)


def test_retry_submission_accepts_empty_result():
    request = RetrySubmission([2], with_retry_result=True)
    assert request.process_response({"data": {"retrySubmissions": []}}) == []


@pytest.mark.parametrize(
    "returned_ids",
    [[4, 3], [2, 2], [3, 2], [2], [2, 3, 4]],
    ids=["unrequested", "duplicate", "reordered", "partial", "extra"],
)
def test_retry_submission_rejects_mismatched_batch(returned_ids):
    request = RetrySubmission([2, 3], with_retry_result=True)
    rows = [
        {"id": sid, "retryResult": {**AUDIT, "id": sid + 20, "submissionId": sid}}
        for sid in returned_ids
    ]
    with pytest.raises(IndicoRequestError, match="requested submission IDs") as exc:
        request.process_response({"data": {"retrySubmissions": rows}})
    assert "may already have been accepted" in str(exc.value)


def test_retry_submission_accepts_matching_batch_in_request_order():
    request = RetrySubmission([3, 2], with_retry_result=True)
    rows = [
        {"id": sid, "retryResult": {**AUDIT, "id": sid + 20, "submissionId": sid}}
        for sid in [3, 2]
    ]
    results = request.process_response({"data": {"retrySubmissions": rows}})
    assert [result.retry_result.id for result in results] == [23, 22]
