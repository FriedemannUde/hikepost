import hashlib
import io
import secrets
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from PIL import Image
from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic.alias_generators import to_camel

from hikepost.auth.keychain import load_secret, store_secret

API_PATH = "/b2api/v4"
AUTHORIZE_URL = f"https://api.backblazeb2.com{API_PATH}/b2_authorize_account"
ALLOWED_HOST_SUFFIXES = (".backblazeb2.com", ".backblaze.com")  # upload pods use the latter
REQUIRED_CAPABILITIES = frozenset({"writeFiles", "shareFiles", "deleteFiles"})
KEYCHAIN_ACCOUNT = "backblaze-b2"
DOWNLOAD_LINK_SECONDS = 3600
CONTENT_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".mp4": "video/mp4"}
# Instagram's limits: 8 MB for images, 100 MB for carousel videos.
MAX_UPLOAD_BYTES = {"image/jpeg": 8_000_000, "video/mp4": 100_000_000}


class MediaHostError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class B2Credentials:
    key_id: str
    application_key: str


@dataclass(frozen=True, slots=True)
class B2Session:
    account_id: str
    token: str
    api_url: str
    download_url: str
    bucket_id: str
    bucket_name: str
    capabilities: frozenset[str]


class _Response(BaseModel):
    model_config = ConfigDict(extra="ignore", alias_generator=to_camel)


class _AllowedBucket(_Response):
    id: str
    name: str | None = None


class _Allowed(_Response):
    buckets: list[_AllowedBucket] | None = None
    capabilities: list[str]


class _StorageApi(_Response):
    api_url: str
    download_url: str
    allowed: _Allowed


class _ApiInfo(_Response):
    storage_api: _StorageApi


class _Authorization(_Response):
    account_id: str
    authorization_token: str
    api_info: _ApiInfo


class _UploadTarget(_Response):
    upload_url: str
    authorization_token: str


class _File(_Response):
    file_id: str
    file_name: str


class _DownloadAuthorization(_Response):
    authorization_token: str


class _Bucket(_Response):
    bucket_id: str
    bucket_type: str


class _Buckets(_Response):
    buckets: list[_Bucket]


def save_credentials(credentials: B2Credentials) -> None:
    store_secret(
        KEYCHAIN_ACCOUNT,
        {"key_id": credentials.key_id, "application_key": credentials.application_key},
    )


def load_credentials() -> B2Credentials | None:
    stored = load_secret(KEYCHAIN_ACCOUNT)
    if stored is None:
        return None
    try:
        return B2Credentials(key_id=stored["key_id"], application_key=stored["application_key"])
    except KeyError as error:
        raise MediaHostError(
            "Stored B2 credentials are incomplete; run `hikepost auth b2`"
        ) from error


class B2Client:
    """Backblaze B2 native API; download links carry a token and must never be logged."""

    def __init__(self, credentials: B2Credentials) -> None:
        self._credentials = credentials
        self._http = httpx.Client(timeout=httpx.Timeout(30.0), follow_redirects=False)

    def __enter__(self) -> "B2Client":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._http.close()

    def authorize(self) -> B2Session:
        response = self._send(
            "GET",
            AUTHORIZE_URL,
            auth=(self._credentials.key_id, self._credentials.application_key),
        )
        authorization = _parse(response, _Authorization)
        storage = authorization.api_info.storage_api
        _require_b2_url(storage.api_url)
        _require_b2_url(storage.download_url)
        buckets = storage.allowed.buckets or []
        if len(buckets) != 1 or not buckets[0].name:
            raise MediaHostError("The B2 application key must be restricted to exactly one bucket")
        missing = REQUIRED_CAPABILITIES - set(storage.allowed.capabilities)
        if missing:
            raise MediaHostError(f"The B2 application key lacks: {', '.join(sorted(missing))}")
        return B2Session(
            account_id=authorization.account_id,
            token=authorization.authorization_token,
            api_url=storage.api_url.rstrip("/"),
            download_url=storage.download_url.rstrip("/"),
            bucket_id=buckets[0].id,
            bucket_name=buckets[0].name,
            capabilities=frozenset(storage.allowed.capabilities),
        )

    def bucket_is_private(self, session: B2Session) -> bool | None:
        if "listBuckets" not in session.capabilities:
            return None
        listing = self._call(
            session,
            "b2_list_buckets",
            {"accountId": session.account_id, "bucketId": session.bucket_id},
            _Buckets,
        )
        return all(bucket.bucket_type == "allPrivate" for bucket in listing.buckets)

    @contextmanager
    def staged(self, files: Sequence[Path]) -> Iterator[list[str]]:
        """Upload files, yield expiring download links, and delete the files afterwards."""
        session = self.authorize()
        prefix = f"hikepost/{secrets.token_urlsafe(18)}/"
        uploaded: list[_File] = []
        try:
            for index, path in enumerate(files, start=1):
                name = f"{prefix}{index:02d}{path.suffix.lower()}"
                uploaded.append(self._upload(session, name, path))
            token = self._call(
                session,
                "b2_get_download_authorization",
                {
                    "bucketId": session.bucket_id,
                    "fileNamePrefix": prefix,
                    "validDurationInSeconds": DOWNLOAD_LINK_SECONDS,
                },
                _DownloadAuthorization,
            ).authorization_token
            yield [_download_link(session, file.file_name, token) for file in uploaded]
        finally:
            undeleted = self._delete_all(session, uploaded)
        if undeleted:
            raise MediaHostError(
                f"Could not delete {undeleted} staged file(s); "
                "the bucket lifecycle rule removes them"
            )

    def _upload(self, session: B2Session, name: str, path: Path) -> _File:
        content_type = CONTENT_TYPES.get(path.suffix.lower())
        if content_type is None:
            raise MediaHostError(f"Unsupported media type: {path.name}")
        if path.stat().st_size > MAX_UPLOAD_BYTES[content_type]:
            raise MediaHostError(f"{path.name} exceeds {MAX_UPLOAD_BYTES[content_type]} bytes")
        data = path.read_bytes()
        target = self._call(
            session, "b2_get_upload_url", {"bucketId": session.bucket_id}, _UploadTarget
        )
        _require_b2_url(target.upload_url)
        response = self._send(
            "POST",
            target.upload_url,
            content=data,
            headers={
                "Authorization": target.authorization_token,
                "X-Bz-File-Name": quote(name, safe="/"),
                "Content-Type": content_type,
                "X-Bz-Content-Sha1": hashlib.sha1(data, usedforsecurity=False).hexdigest(),
            },
        )
        return _parse(response, _File)

    def _delete_all(self, session: B2Session, files: list[_File]) -> int:
        undeleted = 0
        for file in files:
            try:
                self._call(
                    session,
                    "b2_delete_file_version",
                    {"fileName": file.file_name, "fileId": file.file_id},
                    _File,
                )
            except MediaHostError:
                undeleted += 1
        return undeleted

    def _call[T: _Response](
        self, session: B2Session, operation: str, payload: dict[str, Any], model: type[T]
    ) -> T:
        response = self._send(
            "POST",
            f"{session.api_url}{API_PATH}/{operation}",
            json=payload,
            headers={"Authorization": session.token},
        )
        return _parse(response, model)

    def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return self._http.request(method, url, **kwargs)
        except httpx.HTTPError as error:
            raise MediaHostError("Backblaze B2 is unreachable") from error


def check_round_trip(client: B2Client) -> None:
    """Stage a tiny JPEG and fetch it anonymously, as Meta will."""
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (232, 89, 36)).save(buffer, format="JPEG")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "hikepost-check.jpg"
        path.write_bytes(buffer.getvalue())
        with client.staged([path]) as links, httpx.Client(timeout=30.0) as anonymous:
            try:
                response = anonymous.get(links[0])
            except httpx.HTTPError as error:
                raise MediaHostError("Staged file is not reachable") from error
            if response.status_code != 200 or response.content != buffer.getvalue():
                raise MediaHostError(f"Staged file fetch failed ({response.status_code})")


def _parse[T: _Response](response: httpx.Response, model: type[T]) -> T:
    if response.status_code >= 400:
        raise MediaHostError(f"B2 request failed ({response.status_code}, {_error_code(response)})")
    try:
        return model.model_validate(response.json())
    except ValidationError as error:
        # Field paths and error kinds only: input values may contain tokens.
        problems = "; ".join(
            f"{'.'.join(str(part) for part in item['loc'])} {item['type']}"
            for item in error.errors(include_url=False, include_input=False)
        )
        raise MediaHostError(
            f"Unexpected B2 response for {model.__name__.lstrip('_')}: {problems}"
        ) from None
    except ValueError as error:
        raise MediaHostError(
            f"Unexpected B2 response for {model.__name__.lstrip('_')}: not JSON"
        ) from error


def _error_code(response: httpx.Response) -> str:
    try:
        code = response.json().get("code")
    except ValueError:
        return "unknown"
    return code if isinstance(code, str) and code.isidentifier() else "unknown"


def _require_b2_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or not (parts.hostname or "").endswith(ALLOWED_HOST_SUFFIXES):
        raise MediaHostError("B2 returned an unexpected host")


def _download_link(session: B2Session, file_name: str, token: str) -> str:
    return (
        f"{session.download_url}/file/{quote(session.bucket_name)}/{quote(file_name, safe='/')}"
        f"?Authorization={quote(token, safe='')}"
    )
