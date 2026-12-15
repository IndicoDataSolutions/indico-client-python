import io
import json
from typing import TYPE_CHECKING

from indico.client.request import HTTPMethod, HTTPRequest, RequestChain
from indico.errors import IndicoInputError, IndicoRequestError
from indico.types.model_export import ExportUpload

if TYPE_CHECKING:  # pragma: no cover
    from typing import Any, Dict, Iterator, List, Optional, Type, Union

    from indico.typing import AnyDict

URL_PREFIX = "indico-file:///storage"
UNSET: "Any" = object()


def storage_path(url: str) -> str:
    """Accept a platform storage URL only when it is a `/storage/` path on the configured host.

    Raises:
        IndicoRequestError: if the URL does not start with `/storage/`.
    """
    if not url.startswith("/storage/"):
        raise IndicoRequestError(
            code="FAILURE", error=f"Unexpected storage URL: {url!r}"
        )
    return url


def parse_export_upload(data: "Optional[AnyDict]", subject: str) -> ExportUpload:
    """Build an ExportUpload from a GraphQL payload, rejecting a null payload or missing upload URL."""
    upload = ExportUpload(**(data or {}))
    if not getattr(upload, "upload_url", None):
        raise IndicoRequestError(
            code="FAILURE",
            error=f"The platform returned no upload URL for the {subject}.",
        )
    return upload


class ProxiedUpload(HTTPRequest["List[AnyDict]"]):
    """Upload a file to a platform-issued `/storage/` path without following redirects."""

    def __init__(self, upload: ExportUpload, file_path: str):
        super().__init__(
            HTTPMethod.POST,
            storage_path(upload.upload_url),
            files=[file_path],
            allow_redirects=False,
            timeout=None,
        )


class RetrieveStorageObject(HTTPRequest["Any"]):
    """
    Retrieve an object stored on the Indico Platform

    Results of some operations, notably DocumentExtraction can be quite large
    and are stored on disk in the Indico Platform. You need to retrieve them
    using RetrieveStorageObject.

    Args:
        storage_object (str or dict): either a string or dict with a url of the storage object to be retrieved. If a dict then "url" should be used as the key for the storage object url.
        raw_response (bool): return the body as bytes without content-type based decoding. Defaults to False
        allow_redirects (bool): follow redirects; proxied downloads pass False so the session cookie never leaves the host. Defaults to True
        timeout (float or None): client timeout in seconds, None disables it; left to the client default when omitted
        raw_stream (bool): return a generator (sync) or async generator (async)
            of byte chunks instead of buffering or decoding the body. Defaults to False.
            Takes precedence over raw_response.

    Returns:
        Contents of the storage object, most often JSON. With raw_stream=True,
        the download starts on iteration, and request errors are raised during
        iteration. If stopping early, close the generator with close() or
        await aclose() before leaving the client context.
    """

    def __init__(
        self,
        storage_object: "Union[AnyDict, str]",
        raw_response: bool = False,
        allow_redirects: bool = True,
        timeout: "Any" = UNSET,
        *,
        raw_stream: bool = False,
    ):
        if isinstance(storage_object, dict):
            try:
                url = storage_object["url"]
            except KeyError:
                raise IndicoRequestError(
                    code="FAILURE",
                    error=(
                        "Unable to retrieve result. Please check the status of the job"
                        " object. If the status is 'FAILURE', check the job object"
                        " result for more detailed information."
                    ),
                )
        else:
            url = storage_object

        url = url.replace("indico-file://", "")
        extra: "Dict[str, Any]" = {} if timeout is UNSET else {"timeout": timeout}
        super().__init__(
            method=HTTPMethod.GET,
            path=url,
            raw_response=raw_response,
            raw_stream=raw_stream,
            allow_redirects=allow_redirects,
            **extra,
        )


class UploadDocument(HTTPRequest["List[AnyDict]"]):
    """
    Upload an object stored on the Indico Platform

    Used internally for uploading documents to indico platform for later processing

    Args:
        files (str): A list of local filepaths to upload.
        streams (Dict[str, io.BufferedIOBase]): A dict of filenames to BufferedIOBase streams
            (any class that inherits BufferedIOBase is acceptable).

    Returns:
        files: Storage object to be used for further processing requests (e.g., document extraction).
    """

    def __init__(
        self,
        files: "Optional[List[str]]" = None,
        streams: "Optional[Dict[str, io.BufferedIOBase]]" = None,
    ):
        if (files is None and streams is None) or (
            files is not None and streams is not None
        ):
            raise IndicoInputError("Must define one of files or streams, but not both.")

        super().__init__(
            HTTPMethod.POST, "/storage/files/store", files=files, streams=streams
        )

    def process_response(self, response: "List[AnyDict]") -> "List[AnyDict]":
        files = [
            {
                "filename": f["name"],
                "filemeta": json.dumps(
                    {
                        "path": f["path"],
                        "name": f["name"],
                        "uploadType": f["upload_type"],
                    }
                ),
            }
            for f in response
        ]
        return files


class UploadBatched(RequestChain["List[AnyDict]"]):
    """
    Batch uploading of files to the Indico Platform

    Args:
        filepaths (str): list of filepaths to upload
        batch_size (int): number of files to load per batch
        request_cls (HTTPRequest): Type of upload request: UploadDocument or UploadImage

    Returns:
        files: storage objects for further processing (e.g., document extraction or dataset creation)
    """

    def __init__(
        self,
        files: "List[str]",
        batch_size: int = 20,
        request_cls: "Type[Any]" = UploadDocument,
    ):
        self.result: "Optional[List[Any]]" = None
        self.files = files
        self.batch_size = batch_size
        self.request_cls = request_cls

    def requests(self) -> "Iterator[Any]":
        self.result = []
        for i in range(0, len(self.files), self.batch_size):
            yield self.request_cls(self.files[i : i + self.batch_size])
            self.result.extend(self.previous)


class CreateStorageURLs(UploadDocument):
    """
    Upload an object stored on the Indico Platform and return only the storage URL to the object

    Args:
        files (str): list of filepaths to upload

    Returns:
        urls: list of storage urls to be use for further processing requests (e.g., form extraction)
    """

    def process_response(self, response: "Any") -> "Any":
        errors = [f["error"] for f in response if f.get("error")]
        if errors:
            raise IndicoInputError(
                "\n".join(error for error in errors),
            )
        urls = [URL_PREFIX + f["path"] for f in response]
        return urls


# Alias to ensure backwards compatibility
UploadImages = CreateStorageURLs
