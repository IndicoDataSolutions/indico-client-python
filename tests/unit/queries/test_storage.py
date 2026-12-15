from typing import Any, AsyncIterator, Dict, List
from unittest.mock import Mock

import pytest
import requests
import requests_mock as requests_mock_lib

from indico.client import AsyncIndicoClient, IndicoClient
from indico.errors import IndicoRequestError
from indico.queries.storage import RetrieveStorageObject, storage_path
from tests.fixtures.transport import FakeAioRequest, FakeAioResponse, FakeAioSession

PATH = "/storage/a.json"
URL = f"mock://mock{PATH}"
TEXT_HEADERS = {"Content-Type": "text/plain"}
BODY = b'{"result": 1}'


def test_storage_path() -> None:
    assert storage_path("/storage/a?name=b") == "/storage/a?name=b"


@pytest.mark.parametrize("url", ["https://h/storage/x", "/storagex/y", "@evil/x"])
def test_storage_path_rejects(url: str) -> None:
    with pytest.raises(IndicoRequestError):
        storage_path(url)


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        ({}, {}),
        ({"timeout": None}, {"timeout": None}),
        ({"timeout": 5.0}, {"timeout": 5.0}),
    ],
)
def test_retrieve_storage_object_timeout_only_when_given(
    kwargs: Dict[str, Any], expected: Dict[str, Any]
) -> None:
    request_kwargs = RetrieveStorageObject("/storage/a", **kwargs).kwargs
    assert {k: v for k, v in request_kwargs.items() if k == "timeout"} == expected


@pytest.mark.parametrize("stop_early", [False, True])
def test_stream_storage_object(
    client: IndicoClient,
    requests_mock: requests_mock_lib.Mocker,
    monkeypatch: pytest.MonkeyPatch,
    stop_early: bool,
) -> None:
    body = BODY * (128 * 1024 // len(BODY))
    download = requests_mock.get(URL, content=body, headers=TEXT_HEADERS)
    closed: List[bool] = []
    close = requests.Response.close

    def track_close(response: requests.Response) -> None:
        if response.url == URL:
            closed.append(response._content_consumed)
        close(response)

    monkeypatch.setattr(requests.Response, "close", track_close)
    stream = client.call(RetrieveStorageObject(PATH, raw_stream=True))
    assert download.call_count == 0
    chunk = next(stream)
    assert body.startswith(chunk)
    assert 0 < len(chunk) < len(body)
    assert closed == []

    if stop_early:
        stream.close()
    else:
        assert chunk + b"".join(stream) == body
    assert closed == [not stop_early]


@pytest.mark.asyncio
@pytest.mark.parametrize("stop_early", [False, True])
async def test_async_stream_storage_object(
    aio_client: AsyncIndicoClient,
    fake_aio_session: FakeAioSession,
    monkeypatch: pytest.MonkeyPatch,
    stop_early: bool,
) -> None:
    async def chunks(chunk_size: int) -> AsyncIterator[bytes]:
        yield BODY[:5]
        yield BODY[5:]

    response = FakeAioResponse(body=BODY)
    monkeypatch.setattr(response, "content", Mock(iter_chunked=chunks))
    monkeypatch.setattr(response, "read", Mock(side_effect=AssertionError("read body")))
    fake_aio_session.responses.append(response)
    closed: List[str] = []

    async def track_exit(request: FakeAioRequest, *args: Any) -> None:
        closed.append(request.call.url)

    monkeypatch.setattr(FakeAioRequest, "__aexit__", track_exit)
    stream = await aio_client.call(RetrieveStorageObject(PATH, raw_stream=True))
    assert [call.method for call in fake_aio_session.calls] == ["post"]
    assert await stream.__anext__() == BODY[:5]
    assert closed == []

    if stop_early:
        await stream.aclose()
    else:
        assert [chunk async for chunk in stream] == [BODY[5:]]
    assert closed == [URL]


def test_retrieve_storage_object_response_modes(
    client: IndicoClient, requests_mock: requests_mock_lib.Mocker
) -> None:
    requests_mock.get(URL, content=BODY, headers=TEXT_HEADERS)
    assert client.call(RetrieveStorageObject(PATH)) == {"result": 1}
    assert client.call(RetrieveStorageObject(PATH, raw_response=True)) == BODY
    stream = client.call(
        RetrieveStorageObject(PATH, raw_response=True, raw_stream=True)
    )
    assert b"".join(stream) == BODY


def test_sync_stream_survives_auth_refresh(
    client: IndicoClient, requests_mock: requests_mock_lib.Mocker
) -> None:
    requests_mock.get(
        URL, [{"status_code": 401}, {"content": BODY, "headers": TEXT_HEADERS}]
    )
    assert b"".join(client.call(RetrieveStorageObject(PATH, raw_stream=True))) == BODY


@pytest.mark.asyncio
async def test_async_stream_survives_auth_refresh(
    aio_client: AsyncIndicoClient,
    fake_aio_session: FakeAioSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def chunks(chunk_size: int) -> AsyncIterator[bytes]:
        yield BODY

    response = FakeAioResponse(body=BODY)
    monkeypatch.setattr(response, "content", Mock(iter_chunked=chunks))
    fake_aio_session.responses.extend(
        [
            FakeAioResponse(status=401),
            FakeAioResponse(body=b"{}", headers={"Content-Type": "application/json"}),
            response,
        ]
    )
    stream = await aio_client.call(RetrieveStorageObject(PATH, raw_stream=True))
    assert [chunk async for chunk in stream] == [BODY]
    assert [call.method for call in fake_aio_session.calls] == [
        "post",
        "get",
        "post",
        "get",
    ]


def test_stream_storage_object_raises_http_error(
    client: IndicoClient, requests_mock: requests_mock_lib.Mocker
) -> None:
    requests_mock.get(URL, status_code=404, content=b"missing", headers=TEXT_HEADERS)
    stream = client.call(RetrieveStorageObject(PATH, raw_stream=True))
    with pytest.raises(IndicoRequestError, match="404"):
        next(stream)


@pytest.mark.asyncio
async def test_async_stream_storage_object_refuses_redirect(
    aio_client: AsyncIndicoClient, fake_aio_session: FakeAioSession
) -> None:
    fake_aio_session.responses.append(
        FakeAioResponse(status=302, headers={"Location": "https://example.com"})
    )
    stream = await aio_client.call(
        RetrieveStorageObject(PATH, raw_stream=True, allow_redirects=False)
    )
    with pytest.raises(IndicoRequestError, match="302"):
        await stream.__anext__()
    assert [call.method for call in fake_aio_session.calls] == ["post", "get"]
