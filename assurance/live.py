"""One operator-directed public HTTPS observation, independent of review state."""
import http.client
import ipaddress
import json
import math
import os
import re
import signal
import socket
import ssl
import sys

from .storage import unique

MAX_RESPONSE = 64 * 1024
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
TARGET = re.compile(rf"https://((?:{LABEL}\.)+[a-z]{{2,63}})(/[a-zA-Z0-9_~./-]*)?")


def _target(url):
    match = TARGET.fullmatch(url)
    if not match or len(match[1]) > 253:
        raise ValueError("use a lowercase public HTTPS hostname and a simple path")
    host, path = match[1], match[2] or "/"
    if ("//" in path or any(p in (".", "..") for p in path.split("/"))
            or host.endswith((".localhost", ".local", ".internal", ".home.arpa"))):
        raise ValueError("unsupported hostname or path")
    return host, path


def _resolve(host):
    # Only ordinary public IPv4 unicast. Never ask a higher-level HTTP
    # library to resolve again or to choose a proxy from the environment.
    records = socket.getaddrinfo(host + ".", 443, socket.AF_INET, socket.SOCK_STREAM)
    if not records:
        raise ValueError("no IPv4 destination")
    for family, _, _, _, address in records:
        ip = ipaddress.IPv4Address(address[0])
        if (family != socket.AF_INET or not ip.is_global or ip.is_multicast or ip.is_reserved
                or ip in ipaddress.ip_network("192.0.0.0/24")
                or ip in ipaddress.ip_network("192.88.99.0/24")):
            raise ValueError("nonpublic destination")
    return str(ipaddress.IPv4Address(records[0][4][0]))


def _get(host, path):
    ip = _resolve(host)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    # Use the system roots, without environment TLS overrides or key logging.
    context.load_verify_locations(cafile=ssl.get_default_verify_paths().openssl_cafile)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as raw:
        raw.settimeout(5)
        raw.connect((ip, 443))
        with context.wrap_socket(raw, server_hostname=host) as connection:
            request = (f"GET {path} HTTP/1.1\r\nHost: {host}\r\nAccept: application/json\r\n"
                       "Accept-Encoding: identity\r\nConnection: close\r\n\r\n")
            connection.sendall(request.encode("ascii"))
            with http.client.HTTPResponse(connection) as response:
                response.begin()
                if (response.status != 200 or response.headers.get_content_type() != "application/json"
                        or response.getheader("Content-Encoding", "identity") != "identity"):
                    raise ValueError("expected an uncompressed 200 JSON response")
                size = response.length
                if size is not None and size > MAX_RESPONSE:
                    raise ValueError("response too large")
                body = response.read(MAX_RESPONSE + 1)
                if len(body) > MAX_RESPONSE or (size is not None and len(body) != size):
                    raise ValueError("truncated or excessive response")
                return body


def _scalar(body, field):
    value = json.loads(body.decode("utf-8"), object_pairs_hook=unique)
    for part in field.split("."):
        if not isinstance(value, dict) or part not in value:
            raise ValueError("field missing")
        value = value[part]
    if type(value) not in (int, float, str, bool) or (type(value) is float and not math.isfinite(value)):
        raise ValueError("expected scalar")
    rendered = json.dumps(value, ensure_ascii=True)
    if len(rendered) > 160:
        raise ValueError("value too long")
    return rendered


def _expired(*_):
    raise TimeoutError("live observation timed out")


def _observe(host, path, field):
    # Cover resolution and a slow trickle of bytes as well as socket idleness.
    if signal.getitimer(signal.ITIMER_REAL)[0]:
        raise ValueError("timer unavailable")
    previous = signal.signal(signal.SIGALRM, _expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, 15)
        return _scalar(_get(host, path), field)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _ask(tty, prompt):
    import termios

    termios.tcflush(tty.fileno(), termios.TCIFLUSH)
    tty.write(prompt.encode("ascii"))
    line = tty.readline(1024)
    if not line.endswith(b"\n"):
        raise ValueError("incomplete terminal input")
    return line[:-1].decode("ascii")


def _session(tty):
    host, path = _target(_ask(tty, "Public HTTPS URL (no secrets or queries): "))
    field = _ask(tty, "JSON object field (e.g. result.count): ")
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_-]*(?:\.[a-zA-Z_][a-zA-Z0-9_-]*)*", field):
        raise ValueError("invalid field")
    reply = _ask(tty, f"One GET https://{host}{path} for {field}. No redirects or credentials.\n"
                       f"Confirm you may contact this read-only endpoint. Type GET {host}: ")
    if reply != "GET " + host:
        raise ValueError("live observation declined")
    try:
        rendered = _observe(host, path, field)
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        # Response bytes, arbitrary headers and DNS error text are untrusted.
        raise ValueError("live observation incomplete") from None
    tty.write((rendered + "\n").encode("ascii"))


def run():
    """Never accept URL, authority or field selection from flags, hooks or stdin."""
    if (not sys.platform.startswith("linux") or not sys.stdin.isatty()
            or not sys.stdout.isatty() or not sys.stderr.isatty()):
        raise ValueError("live observation requires an interactive Linux terminal")
    with open("/dev/tty", "r+b", buffering=0) as tty:
        if not tty.isatty() or os.tcgetpgrp(tty.fileno()) != os.getpgrp():
            raise ValueError("live observation requires a foreground terminal")
        _session(tty)
