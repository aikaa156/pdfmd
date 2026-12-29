"""`POST /api/picture {"url"}`: a picture from the web for the live view, after a person pressed Show Pictures.

The page itself reaches no address but the server's (its policy), so the server asks. It is a POST with a JSON body because a document can hold any
`<img src>`, which is a GET, but no script: a text cannot ask by itself. What is asked says nothing about the person or the document. A name is looked up
here and the connection goes to the number that was checked, again after every redirect: a text must not reach the router or another computer of the
person's own network, nor pdfmd's server. For the same reason a proxy of the environment is not used. Nothing is written to the disk.
"""

from __future__ import annotations

import http.client
import io
import ipaddress
import os
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote, urljoin, urlsplit

from .core import ApiError
from .stream import FilePart, PIECE_BYTES

CA_BUNDLES = ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt")
NAT64, NAT64_LOCAL = ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48")
HEADERS = {"User-Agent": "pdfmd", "Accept": "image/*", "Accept-Encoding": "identity"}
STARTS = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF87a", "image/gif"), (b"GIF89a", "image/gif"), (b"BM", "image/bmp"), (b"\0\0\1\0", "image/x-icon"))


@dataclass
class Picture(FilePart):
    mime: str = "application/octet-stream"
    headers = {}


def public(address: str) -> bool:
    """Whether a number is one of the public net. An IPv4 number inside an IPv6 one counts as itself."""
    number = ipaddress.ip_address(address.split("%")[0])
    if number.version == 6:
        inner = number.ipv4_mapped or number.sixtofour or (number.teredo[1] if number.teredo else None)
        if number in NAT64:
            inner = ipaddress.ip_address(int(number) & 0xFFFFFFFF)
        if inner is not None:
            return public(str(inner))
        if number.is_site_local or number in NAT64_LOCAL:
            return False
    return number.is_global and not number.is_multicast and not number.is_reserved


def trust() -> ssl.SSLContext:
    """The system's certificates; for a Python that has none of its own (python.org's on macOS) the system's file, else certifi's."""
    context, own = ssl.create_default_context(), ssl.get_default_verify_paths()
    if os.name != "nt" and not own.cafile and not own.capath:
        bundle = next((path for path in CA_BUNDLES if os.path.isfile(path)), None)
        if bundle is None:
            try:
                import certifi
                bundle = certifi.where()
            except ImportError:
                return context
        context.load_verify_locations(bundle)
    return context


def failed(why: str) -> ApiError:
    return ApiError(502, "picture", why)


def place(url: object):
    """The parts of a web address: its scheme, host, port and what is asked there."""
    try:
        if not isinstance(url, str):
            raise ValueError
        parts = urlsplit(url.strip())
        host, port = parts.hostname, parts.port
        if parts.scheme not in ("http", "https") or not host or parts.username is not None or parts.password is not None:
            raise ValueError
        host = host if host.isascii() and ":" in host else host.encode("idna").decode("ascii")
        if re.search(r"[\x00-\x20/\\]", host):
            raise ValueError
    except ValueError:              # UnicodeError is one
        raise ApiError(400, "url", "`url` is the http or https address of a picture") from None
    target = quote(parts.path or "/", safe="%/:=&~+!$,;'@()*") + ("?" + quote(parts.query, safe="%/:=&?~+!$,;'@()*[]") if parts.query else "")
    return parts.scheme, host, port or (443 if parts.scheme == "https" else 80), target


def fetch(url: object, limit: int | None, seconds: float | None) -> tuple[bytes, str]:
    """(the picture, its type), or an ApiError that says why there is none. `seconds` is for all of it, redirects included."""
    until, seen = None if seconds is None else time.monotonic() + seconds, set()
    while True:
        scheme, host, port, target = place(url)
        if (scheme, host, port, target) in seen:
            raise failed("the address leads back to itself")
        seen.add((scheme, host, port, target))
        late = threading.Event()
        try:
            answer = _ask(scheme, host, port, target, limit, until, late)
        except ApiError:
            raise
        except (OSError, http.client.HTTPException, ValueError) as error:
            if late.is_set() or isinstance(error, TimeoutError) or until is not None and time.monotonic() >= until:
                raise failed(f"{host} did not answer within {seconds:g} s (the setting serve-picture-seconds)") from None
            if isinstance(error, ssl.SSLCertVerificationError):
                raise failed(f"the certificate of {host} is not valid") from None
            raise failed(f"{host} could not be reached") from None
        if isinstance(answer, str):
            url = urljoin(f"{scheme}://{f'[{host}]' if ':' in host else host}:{port}{target}", answer)
            continue
        return answer


def _left(until: float | None) -> float | None:
    if until is None:
        return None
    left = until - time.monotonic()
    if left <= 0:
        raise TimeoutError
    return left


def _connect(host: str, port: int, until: float | None) -> socket.socket:
    numbers = list(dict.fromkeys(found[4][0] for found in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    allowed = [number for number in numbers if public(number)]
    if not allowed:
        raise ApiError(403, "own_network", f"{host} is this computer or lies in its own network, and a document's pictures are not fetched from there")
    for number in allowed:
        try:
            return socket.create_connection((number, port), timeout=_left(until))
        except OSError as error:
            last = error
    raise last


def _ask(scheme: str, host: str, port: int, target: str, limit: int | None, until: float | None, late: threading.Event) -> tuple[bytes, str] | str:
    """One request: the picture and its type, or where a redirect leads."""
    line = _connect(host, port, until)
    timer = connection = None
    try:
        if scheme == "https":
            line = trust().wrap_socket(line, server_hostname=host)
        if until is not None:
            # A time limit of a socket is for one read: a server that sends a byte now and then would never end.
            def cut(held=line):
                late.set()
                try:
                    held.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            timer = threading.Timer(_left(until), cut)
            timer.daemon = True
            timer.start()
        connection = (http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection)(host, port)
        connection.sock, connection.auto_open = line, 0
        connection.request("GET", target, headers=HEADERS)
        response = connection.getresponse()
        if response.status in (301, 302, 303, 307, 308) and response.getheader("Location"):
            return response.getheader("Location")
        if response.status != 200:
            raise failed(f"{host} answered {response.status} {response.reason}".rstrip())
        pieces, size = [], 0
        while True:
            piece = response.read1(PIECE_BYTES)
            if not piece:
                break
            size += len(piece)
            if limit is not None and size > limit:
                raise failed(f"the picture is larger than {limit / 1048576:g} MB (the setting serve-picture-mb)")
            pieces.append(piece)
        if late.is_set() or response.length:
            raise OSError("the answer ended too early")
        data = b"".join(pieces)
        kind = kind_of(data, response.getheader("Content-Type") or "", target)
        if kind is None or (response.getheader("Content-Encoding") or "identity").strip().lower() != "identity":
            raise ApiError(502, "not_a_picture", f"what {host} sent is not a picture")
        return data, kind
    finally:
        if timer:
            timer.cancel()
        if connection:
            connection.close()
        line.close()


def kind_of(data: bytes, told: str, target: str) -> str | None:
    """The type by the first bytes, whatever the server calls it; an SVG is a text, so there its name or the server has to say so."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return "image/avif"
    if (told.split(";")[0].strip().lower() == "image/svg+xml" or target.split("?")[0].lower().endswith(".svg")) and b"<svg" in data:
        return "image/svg+xml"
    return next((kind for start, kind in STARTS if data.startswith(start)), None)


def answer(studio, body: dict) -> tuple[int, Picture]:
    if studio.max_picture_bytes == 0 or studio.picture_seconds == 0:
        raise ApiError(403, "pictures_off", "pictures from the web are switched off (the settings serve-picture-mb and serve-picture-seconds)")
    data, kind = fetch(body.get("url"), studio.max_picture_bytes, studio.picture_seconds)
    return 200, Picture(io.BytesIO(data), 0, len(data), len(data), False, kind)
