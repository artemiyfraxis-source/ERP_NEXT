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

  python3 connect-proxy.py [--listen 127.0.0.1] [--port 18431]

Serves HTTP CONNECT (https_proxy) and plain absolute-URI HTTP requests (http_proxy). Listens on loopback only.
"""

from __future__ import annotations

import argparse
import asyncio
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


def log(message: str) -> None:
    print(message, flush=True)


async def open_upstream(host: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, int]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(info[4][0] for info in infos))
    if not addresses:
        raise OSError(f"no address for {host}")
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
        if method.upper() == "CONNECT":
            host, _, port_text = uri.rpartition(":")
            host, port = host.strip("[]"), int(port_text)
            forward = b""
        else:  # plain http: GET http://host[:port]/path HTTP/1.1
            if not uri.startswith("http://"):
                raise ValueError("only CONNECT and absolute http:// URIs")
            authority, _, path = uri[len("http://"):].partition("/")
            host, _, port_text = authority.partition(":")
            port = int(port_text or 80)
            forward = f"{method} /{path} {version}\r\n".encode("latin-1") + rest
        target = f"{host}:{port}"
        try:
            up_reader, up_writer, attempts = await open_upstream(host, port)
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
    parser.add_argument("--port", type=int, default=18431)
    args = parser.parse_args()
    if args.listen not in ("127.0.0.1", "::1", "localhost"):
        sys.exit("loopback only")
    server = await asyncio.start_server(handle, args.listen, args.port, limit=HEADER_LIMIT, backlog=512)
    log(f"listening on {args.listen}:{args.port}, connect {CONNECT_TIMEOUT}s x {ATTEMPTS}")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
