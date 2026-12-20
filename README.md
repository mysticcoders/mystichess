# mystichess

A self-hosted MCP server that pulls a player's Chess.com games, runs Stockfish on them, and finds the
moments where things went wrong, so Claude can coach through them: show the position, ask for a move,
then compare the answer with the engine's lines.

## Tools

| Tool | What it returns |
| --- | --- |
| `list_games` | Recent games, newest first, with optional `result` and `time_class` filters |
| `get_game` | Metadata, PGN, and every move with SAN and the FEN after it |
| `analyze_position` | Top engine lines for a FEN (default depth 18, 3 lines) |
| `find_critical_moments` | The player's costliest moves in a game; the engine's answer is kept under `spoiler` |
| `evaluate_move` | One candidate move against the best move: centipawn and win-probability loss, refutation line |

Game tools report evaluations from the player's side. `analyze_position` and `evaluate_move` report them
from the side to move (`eval_pov`). Every position comes with a Lichess analysis link.

A move is flagged when it loses at least `threshold_cp` centipawns and at least 10 points of winning
chance (20 is a mistake, 30 a blunder). Forced moves and positions already lost by more than five pawns
are skipped.

## Run

```sh
docker compose up -d --build
docker compose logs -f
```

The container publishes `127.0.0.1:8765` only, so nothing is reachable from the LAN. Expose it to the
tailnet and tell the server which hostname to accept (requests with any other `Host` header get a 421):

```sh
echo 'MYSTICHESS_ALLOWED_HOSTS=<nuc>.<tailnet>.ts.net' > .env
docker compose up -d
tailscale serve --bg --https=443 http://127.0.0.1:8765
claude mcp add --transport http chess https://<nuc>.<tailnet>.ts.net/mcp
```

Check that it is closed to the LAN and open on the tailnet:

```sh
curl -m 5 http://<lan-ip>:8765/mcp
curl -s -X POST https://<nuc>.<tailnet>.ts.net/mcp \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

The first should fail to connect; the second should list five tools.

## Update

```sh
git pull
docker compose build --pull --no-cache
docker compose up -d
```

A rebuild picks up the latest Stockfish release. Pin one with
`docker compose build --build-arg STOCKFISH_RELEASE=sf_19`. The cache lives in the `data` volume and
survives rebuilds; `docker compose down -v` deletes it.

## Environment

| Variable | Default | Purpose |
| --- | --- | --- |
| `MYSTICHESS_USER` | `KINABALU` | Default Chess.com username for `list_games` |
| `MYSTICHESS_ALLOWED_HOSTS` | empty | Comma-separated hostnames accepted besides loopback (the Tailscale name) |
| `MYSTICHESS_GAME_DEPTH` | `16` | Search depth for the whole-game sweep in `find_critical_moments` |
| `MYSTICHESS_MAX_DEPTH` | `24` | Upper limit on the `depth` a caller may ask for |
| `ENGINE_THREADS` | `2` | Stockfish threads |
| `ENGINE_HASH_MB` | `256` | Stockfish hash table size in MB |
| `ENGINE_MAX_SECONDS` | `20` | Time cap for a single engine search, on top of its depth limit |
| `MYSTICHESS_DB` | `/data/mystichess.db` | SQLite cache path |
| `MYSTICHESS_HOST`, `MYSTICHESS_PORT` | `0.0.0.0`, `8765` in the image | Listen address inside the container |
| `STOCKFISH_PATH` | `/usr/local/bin/stockfish` | Engine binary |
| `MYSTICHESS_USER_AGENT` | `mystichess/0.1 (...)` | User-Agent sent to the Chess.com API |

## Development

```sh
uv sync
uv run pytest
STOCKFISH_PATH=$(which stockfish) uv run mystichess
```

Searches run one at a time on a single Stockfish process. Each stops at its depth or at
`ENGINE_MAX_SECONDS`, whichever comes first; a search cut short reports the depth it reached
(`time_capped: true`) and is not cached. When a client cancels a call (as MCP clients do on a timeout),
the search stops and the next one starts at once. A client that only drops its connection without
cancelling is not noticed, so its search runs until the time cap.

Completed monthly archives are cached forever; the current month is refetched on every `list_games`.
Engine results are cached per position, depth and line count, so a second review of the same game does
not touch the engine.

## License

The code in this repository is MIT licensed; see `LICENSE`.

It depends on two GPL-3.0 components: the `chess` library (python-chess), which it imports, and
Stockfish, which it runs as a separate process and which the Docker image bundles. Running mystichess
yourself carries no extra obligation, but anyone who distributes a working copy or the image has to
follow GPL-3.0 for the combination.
