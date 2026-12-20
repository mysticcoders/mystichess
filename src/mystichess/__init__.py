"""mystichess: an MCP server that reviews Chess.com games with Stockfish."""

from __future__ import annotations

import click

from .config import Settings


@click.command()
@click.option("--host", envvar="MYSTICHESS_HOST", default="127.0.0.1", show_default=True, help="Address to listen on.")
@click.option("--port", envvar="MYSTICHESS_PORT", default=8765, show_default=True, type=int, help="Port to listen on.")
def main(host: str, port: int) -> None:
    """Serve the mystichess MCP tools over streamable HTTP at /mcp."""
    from .server import run

    run(Settings.from_env(), host, port)
