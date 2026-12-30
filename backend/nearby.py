"""Looks for a Tuneshine on the home network, when someone presses Find on the settings page. It asks private addresses only,
always the same thing, and tells the address and at most a short name: the rest of an answer can hold something private."""
import asyncio
import contextlib
import ipaddress
import json
import re
import socket
import struct

PRIVATE = [ipaddress.IPv4Network(each) for each in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
AT_ONCE, EACH, WHOLE = 16, 1, 50  # connections, and seconds for each and for everything; 254 addresses take 16
MOST = 65536  # bytes of an answer


def gateway(path="/proc/net/route"):
    """Where this machine's or container's way out is, or None. In a container that is Docker, and with some versions every
    connection seems to come from there."""
    with contextlib.suppress(OSError, ValueError, IndexError, struct.error), open(path) as routes:
        for line in routes.readlines()[1:]:
            _, to, address = line.split()[:3]
            if to == "00000000":
                return socket.inet_ntoa(struct.pack("=I", int(address, 16)))
    return None


def private(address):
    with contextlib.suppress(ValueError):
        return any(ipaddress.IPv4Address(address) in network for network in PRIVATE)
    return False


def networks(*addresses):
    """The 254 addresses around each private one, at most three times 254. Whatever else is in the list is left out."""
    found = []
    for each in addresses:
        with contextlib.suppress(ValueError):
            address = ipaddress.IPv4Address(each)
            network = ipaddress.IPv4Network((address, 24), strict=False)
            if any(address in private for private in PRIVATE) and network not in found:
                found.append(network)
    return [str(address) for network in found[:3] for address in network.hosts()]


async def state(address, port):
    """What a device answers to GET /state. Follows no redirect and uses no proxy."""
    reader, writer = await asyncio.open_connection(address, port, limit=MOST)
    try:
        writer.write(f"GET /state HTTP/1.1\r\nHost: {address}\r\nAccept: application/json\r\nConnection: close\r\n\r\n".encode())
        first, *lines = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").lower().split("\r\n")
        headers = {name: value.strip() for name, _, value in (line.partition(":") for line in lines)}
        if first.split()[1:2] != ["200"]:
            raise ValueError("no state")
        body = b""
        if "chunked" in headers.get("transfer-encoding", ""):
            while size := int((await reader.readline()).partition(b";")[0], 16):
                if len(body) + size > MOST:
                    raise ValueError("too long")
                body += await reader.readexactly(size)
                await reader.readline()
        elif "content-length" in headers:
            if int(headers["content-length"]) > MOST:
                raise ValueError("too long")
            body = await reader.readexactly(int(headers["content-length"]))
        else:
            while more := await reader.read(MOST):
                body += more
                if len(body) > MOST:
                    raise ValueError("too long")
        return json.loads(body)
    finally:
        writer.transport.abort()


def name(answer):
    """The device's name, when it is one and nothing else."""
    text = answer.get("name")
    return text if isinstance(text, str) and re.fullmatch(r"[\w .,'()&-]{1,40}", text) else ""


async def search(addresses, wanted, port=80):
    """[{"address", "name"}] of the devices whose state is `wanted`."""
    found, left = {}, iter(addresses)

    async def ask():
        for address in left:  # all of them take from the same list
            with contextlib.suppress(OSError, ValueError, EOFError, RecursionError, asyncio.LimitOverrunError):
                async with asyncio.timeout(EACH):
                    answer = await state(address, port)
                if wanted(answer):
                    found[address] = name(answer)
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(WHOLE):
            await asyncio.gather(*(ask() for _ in range(AT_ONCE)))
    return [{"address": f"http://{address}", "name": found[address]} for address in addresses if address in found]
