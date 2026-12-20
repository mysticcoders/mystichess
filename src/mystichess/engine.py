"""One long-lived Stockfish process shared by every tool call."""

from __future__ import annotations

import asyncio

import chess
import chess.engine


class Engine:
    """Lazily started UCI engine; an async lock makes searches run one at a time.

    Every search is bounded by a time cap as well as its depth, and cancelling the awaiting
    task stops the search, so no caller can hold the lock for long after it has gone away.
    """

    def __init__(self, path: str, threads: int, hash_mb: int, max_seconds: float) -> None:
        """Remember how to start the engine; nothing is spawned until the first search."""
        self._path = path
        self._max_seconds = max_seconds
        self._options = {"Threads": threads, "Hash": hash_mb}
        self._lock = asyncio.Lock()
        self._transport: asyncio.SubprocessTransport | None = None
        self._protocol: chess.engine.UciProtocol | None = None

    async def _ensure(self) -> chess.engine.UciProtocol:
        """Start and configure the engine process if it is not running."""
        if self._protocol is None:
            self._transport, self._protocol = await chess.engine.popen_uci(self._path)
            await self._protocol.configure(self._options)
        return self._protocol

    async def _reset(self) -> None:
        """Drop a dead engine process so the next search starts a fresh one."""
        if self._transport is not None:
            self._transport.close()
        self._transport = self._protocol = None

    async def analyse(
        self, board: chess.Board, depth: int, multipv: int = 1, root_moves: list[chess.Move] | None = None
    ) -> list[chess.engine.InfoDict]:
        """Search a position until the depth or the time cap is reached, whichever comes first.

        Returns one info dict per line; each carries the depth it actually reached. Time spent
        waiting for the lock does not count against the cap. Restarts once if the engine died.
        """
        async with self._lock:
            for attempt in (1, 2):
                try:
                    protocol = await self._ensure()
                    return await protocol.analyse(
                        board, chess.engine.Limit(depth=depth, time=self._max_seconds), multipv=multipv, root_moves=root_moves
                    )
                except chess.engine.EngineTerminatedError:
                    await self._reset()
                    if attempt == 2:
                        raise
        raise RuntimeError("unreachable")

    async def close(self) -> None:
        """Ask the engine to quit."""
        async with self._lock:
            if self._protocol is not None:
                await self._protocol.quit()
            self._transport = self._protocol = None
