"""Position, move and whole-game analysis on top of the engine and the cache.

Evaluations are plain integers in centipawns. Mate scores are folded into the same scale
around MATE_VALUE so that they order correctly and can be told apart again for display.
"""

from __future__ import annotations

import io
import math
from typing import Any

import chess
import chess.pgn

from .cache import Cache
from .engine import Engine

MATE_VALUE = 100_000
MATE_BAND = 1_000
CP_CLAMP = 1_000
LOST_CP = -500
MIN_WIN_PROB_LOSS = 10.0
MISTAKE_WIN_PROB_LOSS = 20.0
BLUNDER_WIN_PROB_LOSS = 30.0
LINE_MOVES = 6


def is_mate(value: int) -> bool:
    """True if the value encodes a forced mate rather than a centipawn score."""
    return abs(value) >= MATE_VALUE - MATE_BAND


def win_prob(value: int) -> float:
    """Winning chances in percent for the side the value belongs to (Lichess's logistic model)."""
    if is_mate(value):
        return 100.0 if value > 0 else 0.0
    return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * value)) - 1.0)


def clamp_cp(value: int) -> int:
    """Limit a value to plus or minus ten pawns so mates and huge edges do not distort centipawn loss."""
    return max(-CP_CLAMP, min(CP_CLAMP, value))


def describe(value: int) -> dict[str, Any]:
    """Display form of a value: centipawns, or moves to mate (negative when being mated)."""
    if is_mate(value):
        moves = MATE_VALUE - abs(value)
        signed = moves if value > 0 else -moves
        return {"mate": signed, "text": f"#{moves}" if value > 0 else f"#-{moves}"}
    return {"cp": value, "text": f"{value / 100:+.2f}"}


def classify(win_prob_loss: float) -> str | None:
    """Label a move by how much winning chance it gave away; None when the loss is too small to matter."""
    if win_prob_loss >= BLUNDER_WIN_PROB_LOSS:
        return "blunder"
    if win_prob_loss >= MISTAKE_WIN_PROB_LOSS:
        return "mistake"
    if win_prob_loss >= MIN_WIN_PROB_LOSS:
        return "inaccuracy"
    return None


def color_name(color: chess.Color) -> str:
    """'white' or 'black'."""
    return "white" if color == chess.WHITE else "black"


def lichess_url(fen: str, color: chess.Color) -> str:
    """Lichess analysis board for a FEN, oriented for the given side."""
    url = "https://lichess.org/analysis/standard/" + fen.replace(" ", "_")
    return url if color == chess.WHITE else url + "?color=black"


def load_board(fen: str) -> chess.Board:
    """Parse a FEN and reject positions that could not occur in a game."""
    board = chess.Board(fen)
    if not board.is_valid():
        raise ValueError(f"FEN describes an illegal position: {board.status()!r}")
    return board


def parse_move(board: chess.Board, text: str) -> chess.Move:
    """Read a move given in SAN (Nf3) or UCI (g1f3) and make sure it is legal here."""
    text = text.strip()
    try:
        return board.parse_san(text)
    except ValueError:
        pass
    try:
        return board.parse_uci(text.lower())
    except ValueError:
        raise ValueError(f"'{text}' is not a legal move in this position") from None


def san_line(board: chess.Board, ucis: list[str], limit: int = LINE_MOVES) -> list[str]:
    """Convert the first few moves of an engine line to SAN, stopping at anything illegal."""
    board = board.copy(stack=False)
    sans: list[str] = []
    for uci in ucis[:limit]:
        move = chess.Move.from_uci(uci)
        if move not in board.legal_moves:
            break
        sans.append(board.san(move))
        board.push(move)
    return sans


def terminal_value(board: chess.Board) -> int | None:
    """Value for the side to move when the game is already over on the board, else None."""
    if board.is_checkmate():
        return -MATE_VALUE
    if board.is_stalemate() or board.is_insufficient_material():
        return 0
    return None


def depth_info(requested: int, reached: int) -> dict[str, Any]:
    """Depth fields for a result: the depth actually searched, and what was asked for if the time cap cut it short."""
    if reached >= requested:
        return {"depth": requested}
    return {"depth": reached, "requested_depth": requested, "time_capped": True}


async def analyse_cached(
    engine: Engine, cache: Cache, board: chess.Board, depth: int, multipv: int = 1, root_move: chess.Move | None = None
) -> tuple[list[dict[str, Any]], bool, int]:
    """Engine lines for a position as {value, pv}, from the side to move's view.

    Also returns whether the result came from the cache and the depth actually reached. A search
    cut short by the engine's time cap reaches less than the requested depth and is not cached.
    """
    key = (board.fen(), depth, multipv, root_move.uci() if root_move else "")
    hit = cache.get_eval(*key)
    if hit is not None:
        return hit, True, depth
    infos = await engine.analyse(board, depth, multipv, [root_move] if root_move else None)
    lines = [
        {
            "value": info["score"].pov(board.turn).score(mate_score=MATE_VALUE),
            "pv": [move.uci() for move in info.get("pv", [])],
        }
        for info in infos
        if "score" in info
    ]
    if not lines:
        raise RuntimeError(f"engine returned no evaluation for {board.fen()}")
    reached = min(info.get("depth", 0) for info in infos if "score" in info)
    if reached >= depth:
        cache.put_eval(*key, lines)
    return lines, False, min(reached, depth)


async def analyze_position(engine: Engine, cache: Cache, fen: str, depth: int, multipv: int) -> dict[str, Any]:
    """Top engine lines for a position, evaluated from the side to move's point of view."""
    board = load_board(fen)
    result: dict[str, Any] = {
        "fen": board.fen(),
        "board_url": lichess_url(board.fen(), board.turn),
        "side_to_move": color_name(board.turn),
        "eval_pov": color_name(board.turn),
        "depth": depth,
    }
    if terminal_value(board) is not None:
        outcome = board.outcome()
        return {**result, "game_over": outcome.termination.name.lower() if outcome else "draw", "lines": []}
    lines, cached, reached = await analyse_cached(engine, cache, board, depth, multipv)
    result.update(depth_info(depth, reached))
    result["from_cache"] = cached
    result["lines"] = [
        {
            "rank": rank,
            "move": san_line(board, line["pv"], 1)[0] if line["pv"] else None,
            "eval": describe(line["value"]),
            "win_prob": round(win_prob(line["value"]), 1),
            "line": san_line(board, line["pv"]),
        }
        for rank, line in enumerate(lines, start=1)
    ]
    return result


async def evaluate_move(engine: Engine, cache: Cache, fen: str, move_text: str, depth: int) -> dict[str, Any]:
    """Compare one candidate move with the engine's best move in the same position."""
    board = load_board(fen)
    move = parse_move(board, move_text)
    best_lines, best_cached, reached = await analyse_cached(engine, cache, board, depth)
    best = best_lines[0]
    best_uci = best["pv"][0] if best["pv"] else None
    if best_uci == move.uci():
        played, played_cached = best, best_cached
    else:
        played_lines, played_cached, played_reached = await analyse_cached(engine, cache, board, depth, root_move=move)
        played = played_lines[0]
        reached = min(reached, played_reached)
    value = min(played["value"], best["value"])
    cp_loss = clamp_cp(best["value"]) - clamp_cp(value)
    wp_loss = win_prob(best["value"]) - win_prob(value)
    is_best = best_uci == move.uci()
    after = board.copy(stack=False)
    after.push(move)
    return {
        "fen": board.fen(),
        "board_url": lichess_url(board.fen(), board.turn),
        "eval_pov": color_name(board.turn),
        **depth_info(depth, reached),
        "move": board.san(move),
        "eval": describe(value),
        "win_prob": round(win_prob(value), 1),
        "is_best": is_best,
        "classification": "best" if is_best else classify(wp_loss) or "good",
        "cp_loss": cp_loss,
        "win_prob_loss": round(wp_loss, 1),
        "refutation": san_line(after, played["pv"][1:]),
        "best_move": san_line(board, best["pv"], 1)[0] if best["pv"] else None,
        "best_eval": describe(best["value"]),
        "best_line": san_line(board, best["pv"]),
        "from_cache": best_cached and played_cached,
    }


def load_game(pgn: str) -> chess.pgn.Game:
    """Parse a single PGN game, refusing text that does not contain one."""
    game = chess.pgn.read_game(io.StringIO(pgn))
    if game is None:
        raise ValueError("PGN contains no game")
    return game


def move_list(game: chess.pgn.Game) -> list[dict[str, Any]]:
    """Every move of the main line with its SAN and the FEN reached after it."""
    board = game.board()
    moves: list[dict[str, Any]] = []
    for ply, move in enumerate(game.mainline_moves(), start=1):
        entry = {"ply": ply, "move_number": board.fullmove_number, "color": color_name(board.turn), "san": board.san(move)}
        board.push(move)
        entry["fen"] = board.fen()
        moves.append(entry)
    return moves


async def analyze_game(
    engine: Engine, cache: Cache, game: chess.pgn.Game, depth: int
) -> tuple[list[dict[str, Any]], int, int]:
    """Evaluate every position of the main line.

    Returns one {value, pv} per position, how many needed the engine, and how many of those
    searches were cut short by the time cap.
    """
    board = game.board()
    positions: list[dict[str, Any]] = []
    engine_calls = capped = 0
    moves = list(game.mainline_moves())
    for index in range(len(moves) + 1):
        ended = terminal_value(board)
        if ended is not None:
            positions.append({"value": ended, "pv": []})
        else:
            lines, cached, reached = await analyse_cached(engine, cache, board, depth)
            positions.append(lines[0])
            engine_calls += 0 if cached else 1
            capped += 1 if reached < depth else 0
        if index < len(moves):
            board.push(moves[index])
    return positions, engine_calls, capped


def find_moments(
    game: chess.pgn.Game, positions: list[dict[str, Any]], color: chess.Color, threshold_cp: int, max_moments: int
) -> dict[str, Any]:
    """Pick the player's costliest moves from an analyzed game.

    A move is flagged when it loses at least threshold_cp and enough winning chance to matter,
    unless it was forced or the position was already lost. The worst max_moments are returned
    in game order, with everything that gives away the answer kept under 'spoiler'.
    """
    board = game.board()
    flagged: list[dict[str, Any]] = []
    for index, move in enumerate(game.mainline_moves()):
        if board.turn == color:
            moment = _moment(board, move, index, positions, threshold_cp)
            if moment:
                flagged.append(moment)
        board.push(move)
    counts = {label: sum(1 for m in flagged if m["classification"] == label) for label in ("blunder", "mistake", "inaccuracy")}
    worst = sorted(flagged, key=lambda m: m["spoiler"]["win_prob_loss"], reverse=True)[:max_moments]
    return {"flagged_total": len(flagged), "counts": counts, "moments": sorted(worst, key=lambda m: m["ply"])}


def _moment(
    board: chess.Board, move: chess.Move, index: int, positions: list[dict[str, Any]], threshold_cp: int
) -> dict[str, Any] | None:
    """Describe the move at this ply as a critical moment, or None if it does not qualify."""
    before = positions[index]
    value_before = before["value"]
    value_after = min(-positions[index + 1]["value"], value_before)
    best_uci = before["pv"][0] if before["pv"] else None
    if board.legal_moves.count() <= 1 or value_before < LOST_CP or best_uci == move.uci():
        return None
    cp_loss = clamp_cp(value_before) - clamp_cp(value_after)
    wp_loss = win_prob(value_before) - win_prob(value_after)
    label = classify(wp_loss)
    if cp_loss < threshold_cp or label is None:
        return None
    return {
        "ply": index + 1,
        "move_number": board.fullmove_number,
        "color": color_name(board.turn),
        "fen": board.fen(),
        "board_url": lichess_url(board.fen(), board.turn),
        "played_move": board.san(move),
        "classification": label,
        "spoiler": {
            "best_move": san_line(board, before["pv"], 1)[0] if before["pv"] else None,
            "best_line": san_line(board, before["pv"]),
            "eval_before": describe(value_before),
            "eval_after": describe(value_after),
            "cp_loss": cp_loss,
            "win_prob_loss": round(wp_loss, 1),
        },
    }
