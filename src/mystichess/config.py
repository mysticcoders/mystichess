"""Runtime settings, read once from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

LOCAL_HOSTS = ["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", "[::1]", "[::1]:*"]


@dataclass(frozen=True)
class Settings:
    """Everything the server needs to know about its environment."""

    default_user: str = "KINABALU"
    db_path: str = "data/mystichess.db"
    stockfish_path: str = "stockfish"
    engine_threads: int = 2
    engine_hash_mb: int = 256
    engine_max_seconds: float = 20.0
    game_depth: int = 16
    max_depth: int = 24
    user_agent: str = "mystichess/0.1 (self-hosted game review MCP server)"
    allowed_hosts: list[str] = field(default_factory=list)

    @classmethod
    def from_env(cls) -> Settings:
        """Build settings from MYSTICHESS_* variables, falling back to the defaults above."""
        env = os.environ
        hosts = [h.strip() for h in env.get("MYSTICHESS_ALLOWED_HOSTS", "").split(",") if h.strip()]
        return cls(
            default_user=env.get("MYSTICHESS_USER", cls.default_user),
            db_path=env.get("MYSTICHESS_DB", cls.db_path),
            stockfish_path=env.get("STOCKFISH_PATH", cls.stockfish_path),
            engine_threads=int(env.get("ENGINE_THREADS", cls.engine_threads)),
            engine_hash_mb=int(env.get("ENGINE_HASH_MB", cls.engine_hash_mb)),
            engine_max_seconds=float(env.get("ENGINE_MAX_SECONDS", cls.engine_max_seconds)),
            game_depth=int(env.get("MYSTICHESS_GAME_DEPTH", cls.game_depth)),
            max_depth=int(env.get("MYSTICHESS_MAX_DEPTH", cls.max_depth)),
            user_agent=env.get("MYSTICHESS_USER_AGENT", cls.user_agent),
            allowed_hosts=hosts,
        )

    def host_allowlist(self) -> list[str]:
        """Host header values the HTTP transport accepts: loopback plus any configured proxy names."""
        extra = [variant for host in self.allowed_hosts for variant in (host, f"{host}:*")]
        return LOCAL_HOSTS + extra
