"""Upload MaaXTXL release archives and release notes to the update service."""

from __future__ import annotations

import argparse
import http.client
import json
import mimetypes
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen


SUCCESS_CODES = {0, 200, "0", "200"}
TERMINAL_STATUSES = {2, 3, 4}


class PublishError(RuntimeError):
    """Describe a failed API, OSS, or asynchronous processing operation."""


def api_request(
    base_url: str,
    token: str,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    query: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Send an authenticated JSON request and validate its business result."""

    url = urljoin(base_url.rstrip("/") + "/", path.lstrip("/"))
    if query:
        url = f"{url}?{urlencode(query)}"

    body = None
    headers = {
        "Accept": "application/json",
        # The update backend expects the raw uploader token, without Bearer.
        "Authorization": token,
        "User-Agent": "MaaXTXL-publish-update/1",
    }
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=60) as response:
            raw_body = response.read().decode("utf-8")
    except HTTPError as error:
        response_body = error.read().decode("utf-8", errors="replace")
        raise PublishError(
            f"{method} {url} returned HTTP {error.code}: {response_body}"
        ) from error
    except URLError as error:
        raise PublishError(f"{method} {url} failed: {error.reason}") from error

    try:
        result = json.loads(raw_body)
    except json.JSONDecodeError as error:
        raise PublishError(
            f"{method} {url} returned invalid JSON: {raw_body[:500]}"
        ) from error

    if not isinstance(result, dict):
        raise PublishError(f"{method} {url} returned a non-object JSON response")

    code = result.get("code")
    if code not in SUCCESS_CODES:
        message = result.get("message", result.get("msg", "unknown error"))
        raise PublishError(f"{method} {url} failed with code {code!r}: {message}")

    return result


def require_mapping(result: dict[str, Any], operation: str) -> dict[str, Any]:
    """Return a response data object or raise a useful protocol error."""

    data = result.get("data")
    if not isinstance(data, dict):
        raise PublishError(f"{operation} response does not contain an object data field")
    return data


def multipart_field(name: str, value: str, boundary: str) -> bytes:
    """Build one small text section of an OSS multipart request."""

    return (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
        f"{value}\r\n"
    ).encode("utf-8")


def upload_to_oss(policy: dict[str, Any], archive_path: Path) -> None:
    """Stream an archive to OSS using the short-lived form policy."""

    required_fields = ("host", "key", "access_key", "policy", "signature")
    missing = [field for field in required_fields if not policy.get(field)]
    if missing:
        raise PublishError(f"upload policy is missing fields: {', '.join(missing)}")

    host = str(policy["host"])
    parsed = urlsplit(host)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise PublishError(f"invalid OSS upload host: {host}")

    boundary = f"----MaaXTXL{uuid.uuid4().hex}"
    fields = [
        ("key", str(policy["key"])),
        ("OSSAccessKeyId", str(policy["access_key"])),
        ("policy", str(policy["policy"])),
        ("Signature", str(policy["signature"])),
        ("success_action_status", "200"),
    ]
    field_parts = [multipart_field(name, value, boundary) for name, value in fields]
    content_type = mimetypes.guess_type(archive_path.name)[0] or "application/zip"
    file_header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{archive_path.name}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8")
    closing = f"\r\n--{boundary}--\r\n".encode("utf-8")
    content_length = sum(map(len, field_parts)) + len(file_header) + archive_path.stat().st_size + len(closing)

    connection_class = (
        http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    )
    connection = connection_class(parsed.netloc, timeout=120)
    request_path = parsed.path or "/"
    if parsed.query:
        request_path = f"{request_path}?{parsed.query}"

    try:
        connection.putrequest("POST", request_path)
        connection.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
        connection.putheader("Content-Length", str(content_length))
        connection.putheader("User-Agent", "MaaXTXL-publish-update/1")
        connection.endheaders()
        for part in field_parts:
            connection.send(part)
        connection.send(file_header)
        with archive_path.open("rb") as archive:
            while chunk := archive.read(1024 * 1024):
                connection.send(chunk)
        connection.send(closing)

        response = connection.getresponse()
        response_body = response.read().decode("utf-8", errors="replace")
        if response.status < 200 or response.status >= 300:
            raise PublishError(
                f"OSS upload returned HTTP {response.status}: {response_body[:1000]}"
            )
    except OSError as error:
        raise PublishError(f"OSS upload failed: {error}") from error
    finally:
        connection.close()


def read_status(result: dict[str, Any]) -> tuple[int, str]:
    """Extract a processing status and optional diagnostic message."""

    data = result.get("data")
    if isinstance(data, dict):
        raw_status = data.get("status")
        message = str(data.get("message", data.get("msg", "")))
    else:
        raw_status = data
        message = ""

    try:
        return int(raw_status), message
    except (TypeError, ValueError) as error:
        raise PublishError(f"status response contains an invalid status: {raw_status!r}") from error


def wait_for_processing(
    base_url: str,
    token: str,
    rid: str,
    status_key: str,
    timeout: float,
    poll_interval: float,
) -> None:
    """Wait until the backend finishes generating release metadata or deltas."""

    deadline = time.monotonic() + timeout
    while True:
        result = api_request(
            base_url,
            token,
            "GET",
            f"/resources/{quote(rid, safe='')}/versions/status",
            query={"key": status_key},
        )
        status, message = read_status(result)
        if status in TERMINAL_STATUSES:
            if status == 2:
                return
            reason = message or "the backend did not provide a reason"
            raise PublishError(f"backend processing ended with status {status}: {reason}")
        if status != 1:
            raise PublishError(f"backend processing returned unknown status {status}")
        if time.monotonic() >= deadline:
            raise PublishError(f"backend processing timed out after {timeout:g} seconds")
        time.sleep(poll_interval)


def publish_archive(args: argparse.Namespace) -> None:
    """Request a policy, upload one archive, send its callback, and wait."""

    if not args.os_name or not args.arch:
        raise PublishError("--os and --arch are required when --file is used")

    archive_path = args.file.resolve()
    if not archive_path.is_file():
        raise PublishError(f"release archive does not exist: {archive_path}")
    if archive_path.suffix.lower() != ".zip":
        raise PublishError(f"release archive must be a ZIP file: {archive_path}")

    version_path = f"/resources/{quote(args.rid, safe='')}/versions/"
    release = {
        "name": args.version,
        "os": args.os_name,
        "arch": args.arch,
        "channel": args.channel,
        "filename": archive_path.name,
    }
    print(f"Requesting upload policy for {archive_path.name}...", flush=True)
    policy = require_mapping(
        api_request(args.base_url, args.token, "POST", version_path, payload=release),
        "upload policy",
    )

    print(f"Uploading {archive_path.name} to OSS...", flush=True)
    upload_to_oss(policy, archive_path)

    callback = {
        "name": args.version,
        "os": args.os_name,
        "arch": args.arch,
        "channel": args.channel,
        "key": str(policy["key"]),
    }
    print("Notifying the update backend...", flush=True)
    callback_data = require_mapping(
        api_request(
            args.base_url,
            args.token,
            "POST",
            f"/resources/{quote(args.rid, safe='')}/versions/callback",
            payload=callback,
        ),
        "upload callback",
    )
    status_key = callback_data.get("status_key")
    if not status_key:
        raise PublishError("upload callback response is missing data.status_key")

    print("Waiting for backend processing...", flush=True)
    wait_for_processing(
        args.base_url,
        args.token,
        args.rid,
        str(status_key),
        args.timeout,
        args.poll_interval,
    )
    print(f"Published archive {archive_path.name}.", flush=True)


def publish_release_note(args: argparse.Namespace) -> None:
    """Publish UTF-8 release notes after all platform archives succeed."""

    note_path = args.release_note.resolve()
    if not note_path.is_file():
        raise PublishError(f"release note does not exist: {note_path}")
    content = note_path.read_text(encoding="utf-8")
    if len(content) > 20_000:
        raise PublishError(
            f"release note has {len(content)} Unicode characters; the limit is 20000"
        )

    print(f"Publishing release note from {note_path}...", flush=True)
    api_request(
        args.base_url,
        args.token,
        "PUT",
        f"/resources/{quote(args.rid, safe='')}/versions/release-note",
        payload={
            "version_name": args.version,
            "channel": args.channel,
            "content": content,
        },
    )
    print(f"Published release note for {args.version}.", flush=True)


def positive_number(value: str) -> float:
    """Parse a strictly positive timeout or polling interval."""

    number = float(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("value must be greater than zero")
    return number


def parse_args() -> argparse.Namespace:
    """Parse upload settings from arguments, with secret-friendly env defaults."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.environ.get("XTXL_UPDATE_BASE_URL"),
        help="Update service base URL (or XTXL_UPDATE_BASE_URL).",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("XTXL_UPLOAD_TOKEN"),
        help="Raw uploader token (or XTXL_UPLOAD_TOKEN).",
    )
    parser.add_argument("--rid", default="MaaXTXL", help="Update resource ID.")
    parser.add_argument("--version", required=True, help="Release version name.")
    parser.add_argument(
        "--channel",
        choices=("stable", "beta", "alpha"),
        default="stable",
        help="Release channel.",
    )
    parser.add_argument("--os", dest="os_name", help="Platform OS name.")
    parser.add_argument("--arch", help="Platform architecture name.")
    parser.add_argument("--file", type=Path, help="Platform release ZIP to upload.")
    parser.add_argument(
        "--release-note",
        type=Path,
        help="UTF-8 release note to publish after archive uploads succeed.",
    )
    parser.add_argument(
        "--timeout",
        type=positive_number,
        default=1800.0,
        help="Maximum backend processing wait in seconds (default: 1800).",
    )
    parser.add_argument(
        "--poll-interval",
        type=positive_number,
        default=5.0,
        help="Status polling interval in seconds (default: 5).",
    )
    args = parser.parse_args()

    if not args.base_url:
        parser.error("--base-url or XTXL_UPDATE_BASE_URL is required")
    if not args.token:
        parser.error("--token or XTXL_UPLOAD_TOKEN is required")
    if not args.file and not args.release_note:
        parser.error("at least one of --file or --release-note is required")
    return args


def main() -> int:
    """Run the selected archive and release-note publishing operations."""

    args = parse_args()
    try:
        if args.file:
            publish_archive(args)
        if args.release_note:
            publish_release_note(args)
    except (OSError, PublishError, UnicodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
