"""起服务：同时监听 IPv4 与 IPv6 的回环地址。

`uvicorn --host 127.0.0.1` 只绑 IPv4。`localhost` 在不少系统上会先解析到
`::1`（Windows 上就是），评测脚本按 `http://localhost:8000` 访问时，每个请求
要先在 IPv6 上撞一次墙才回落到 IPv4——单题白等 2 秒，22 题就是 45 秒。

这里把两个回环地址都绑上，IPv6 不可用时自动退回只绑 IPv4。
监听范围仍然只在回环地址上，不对外暴露。

用法：
    python -m kbqa.serve [--port 8000] [--host 127.0.0.1]
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import socket
import sys

import uvicorn

from .server import app


def loopback_hosts(host: str) -> list[str]:
    """默认把 ::1 也加上；`--host` 明确给了别的地址就照办。"""
    if host != "127.0.0.1":
        return [host]
    hosts = ["127.0.0.1"]
    try:
        socket.getaddrinfo("::1", 0, socket.AF_INET6, socket.SOCK_STREAM)
    except OSError:
        return hosts
    probe = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    try:
        probe.bind(("::1", 0))
    except OSError:
        return hosts
    finally:
        probe.close()
    return hosts + ["::1"]


async def _serve(hosts: list[str], port: int, log_level: str) -> None:
    servers = []
    for host in hosts:
        config = uvicorn.Config(app, host=host, port=port, log_level=log_level)
        server = uvicorn.Server(config)
        if servers:
            # 多个 Server 并行时只有第一个装信号处理器，否则后装的会覆盖先装的，
            # Ctrl-C 之后只有最后一个能正常收尾。
            server.capture_signals = _no_signals
        servers.append(server)
    await asyncio.gather(*(server.serve() for server in servers))


@contextlib.contextmanager
def _no_signals():
    yield


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="启动经营看板 + 问答服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args(argv)

    hosts = loopback_hosts(args.host)
    print("监听：%s" % "、".join("%s:%d" % (host, args.port) for host in hosts))
    try:
        asyncio.run(_serve(hosts, args.port, args.log_level))
    except KeyboardInterrupt:  # pragma: no cover - 正常退出
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
