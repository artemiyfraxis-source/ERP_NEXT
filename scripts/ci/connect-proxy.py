"""Loopback forward proxy for the own CI runners (docs/development.md «Проверка PR»), standard library only.

The provider's path to the Azure ranges of GitHub Actions loses whole TCP connections (no SYN-ACK ever comes back for
that source port) — a runner request then hangs for its 100 s timeout and a job may be cancelled before a runner
acquires it. This proxy makes every upstream connect FAST and RETRIED: up to ATTEMPTS tries of CONNECT_TIMEOUT seconds
each, every try a new socket (new source port), cycling over all A records of the host; then it splices bytes both
ways. The same path also blackholes an ESTABLISHED connection now and then: our data stays unacknowledged while the
kernel retransmits. A watchdog reads TCP_INFO of every upstream socket once a second and cuts the tunnel when
STALL_RETRANSMITS retransmissions of unacknowledged data pile up (a few seconds) — the client sees an error and
retries at once instead of waiting for its 100 s timeout. An idle long-poll has nothing unacknowledged and is left
alone. One log line per request: host, port, attempts used, connect time, result — never payloads.

It refuses what a job has no business asking for: ports other than 443 and 80, and any name that resolves to a
non-public address (private, loopback, link-local, shared/CGNAT 100.64.0.0/10, multicast, unspecified, reserved); the
connect goes to exactly the address that was checked — no second resolution (DNS rebinding). At most MAX_CLIENTS
tunnels at once. This is hygiene, NOT a security boundary: the proxy runs as the CI account and a job can bypass or
replace it. The boundary is the host's fence for that account.

  python3 -I connect-proxy.py --port <port> [--listen 127.0.0.1]

Serves HTTP CONNECT (https_proxy) and plain absolute-URI HTTP requests (http_proxy). Listens on loopback only.
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import socket
import struct
import sys
import time

CONNECT_TIMEOUT = 2.0
ATTEMPTS = 10  # measured 22.12: 1 connect in 300 needed 5 tries
HEADER_LIMIT = 64 * 1024
IDLE_TIMEOUT = 15 * 60  # the runner long-polls; a silent tunnel is closed only after this long
STALL_RETRANSMITS = 4  # consecutive RTO retransmissions (~3 s at the usual RTO) with data unacknowledged
TCP_INFO = getattr(socket, "TCP_INFO", 11)
ALLOWED_PORTS = frozenset({80, 443})
MAX_CLIENTS = 512
SHARED = ipaddress.ip_network("100.64.0.0/10")


class Refused(Exception):
    """The target is not on the public internet or not on an allowed port."""


def parse_target(method: str, uri: str) -> tuple[str, int, bool]:
    """(host, port, is_connect) of a proxy request line; ValueError for anything else."""
    if method.upper() == "CONNECT":
        host, sep, port_text = uri.rpartition(":")
        if not sep or not port_text.isdigit():
            raise ValueError("CONNECT needs host:port")
        return host.strip("[]").lower(), int(port_text), True
    if not uri.startswith("http://"):
        raise ValueError("only CONNECT and absolute http:// URIs")
    authority = uri[len("http://"):].split("/", 1)[0]
    host, sep, port_text = authority.rpartition(":") if authority.count(":") == 1 else (authority, "", "")
    if sep and not port_text.isdigit():
        raise ValueError("bad port")
    return host.strip("[]").lower(), int(port_text) if sep else 80, False


def public_address(address: str) -> bool:
    """True only for a globally routable unicast address."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.version == 4 and ip in SHARED:
        return False
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified
                or ip.is_reserved or not ip.is_global)


def vet(port: int, addresses: list[str]) -> list[str]:
    """The addresses to connect to, or Refused: wrong port, or ANY resolved address is not public."""
    if port not in ALLOWED_PORTS:
        raise Refused(f"port {port}")
    if not addresses:
        raise Refused("no address")
    for address in addresses:
        if not public_address(address):
            raise Refused(f"address {address}")
    return addresses


def log(message: str) -> None:
    print(message, flush=True)


async def open_upstream(host: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, int]:
    if port not in ALLOWED_PORTS:
        raise Refused(f"port {port}")
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_STREAM)
    addresses = vet(port, list(dict.fromkeys(info[4][0] for info in infos)))
    last: BaseException | None = None
    for attempt in range(1, ATTEMPTS + 1):
        address = addresses[(attempt - 1) % len(addresses)]
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(address, port), CONNECT_TIMEOUT)
            return reader, writer, attempt
        except (OSError, asyncio.TimeoutError) as error:
            last = error
    raise OSError(f"{ATTEMPTS} attempts failed: {type(last).__name__}")


async def pipe(source: asyncio.StreamReader, target: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await asyncio.wait_for(source.read(65536), IDLE_TIMEOUT)
            if not data:
                break
            target.write(data)
            await target.drain()
    except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
        pass
    finally:
        try:
            if target.can_write_eof():
                target.write_eof()
        except OSError:
            pass


def stalled(sock: socket.socket) -> bool:
    """struct tcp_info (linux/tcp.h): byte 2 tcpi_retransmits (current RTO backoff count), u32 at 24 tcpi_unacked."""
    try:
        info = sock.getsockopt(socket.IPPROTO_TCP, TCP_INFO, 104)
    except OSError:
        return False
    return len(info) >= 28 and info[2] >= STALL_RETRANSMITS and struct.unpack_from("I", info, 24)[0] > 0


async def watchdog(target: str, upstream: asyncio.StreamWriter, client: asyncio.StreamWriter) -> None:
    sock = upstream.get_extra_info("socket")
    if sock is None:
        return
    while True:
        await asyncio.sleep(1)
        if stalled(sock):
            log(f"STALL {target}: cut the tunnel, the client retries")
            for writer in (upstream, client):
                writer.transport.abort()
            return


async def splice(target, a_reader, a_writer, b_reader, b_writer) -> None:
    guard = asyncio.create_task(watchdog(target, b_writer, a_writer))
    try:
        await asyncio.gather(pipe(a_reader, b_writer), pipe(b_reader, a_writer))
    finally:
        guard.cancel()
    for writer in (a_writer, b_writer):
        writer.close()


async def handle(client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
    started = time.monotonic()
    target = "?"
    try:
        head = await asyncio.wait_for(client_reader.readuntil(b"\r\n\r\n"), 30)
        if len(head) > HEADER_LIMIT:
            raise ValueError("header too large")
        request_line, _, rest = head.partition(b"\r\n")
        method, uri, version = request_line.decode("latin-1").split(" ", 2)
        host, port, is_connect = parse_target(method, uri)
        forward = b"" if is_connect else (
            f"{method} /{uri[len('http://'):].partition('/')[2]} {version}\r\n".encode("latin-1") + rest)
        target = f"{host}:{port}"
        try:
            up_reader, up_writer, attempts = await open_upstream(host, port)
        except Refused as error:
            log(f"{method} {target} REFUSED {error}")
            client_writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await client_writer.drain()
            client_writer.close()
            return
        except OSError as error:
            log(f"{method} {target} FAIL {error} {time.monotonic() - started:.1f}s")
            client_writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            await client_writer.drain()
            client_writer.close()
            return
        log(f"{method} {target} ok attempts={attempts} {time.monotonic() - started:.2f}s")
        if forward:
            up_writer.write(forward)
            await up_writer.drain()
        else:
            client_writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await client_writer.drain()
        await splice(target, client_reader, client_writer, up_reader, up_writer)
    except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as error:
        log(f"? {target} bad request: {type(error).__name__}")
        client_writer.close()


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--listen", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    if args.listen not in ("127.0.0.1", "::1", "localhost"):
        sys.exit("loopback only")
    slots = asyncio.Semaphore(MAX_CLIENTS)

    async def limited(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if slots.locked():
            log(f"BUSY: {MAX_CLIENTS} tunnels open, refused")
            writer.write(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            writer.close()
            return
        async with slots:
            await handle(reader, writer)

    server = await asyncio.start_server(limited, args.listen, args.port, limit=HEADER_LIMIT, backlog=512)
    log(f"listening on {args.listen}:{args.port}, connect {CONNECT_TIMEOUT}s x {ATTEMPTS}")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
