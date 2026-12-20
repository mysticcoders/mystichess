"""Tests for the engine-free parts of the analysis and the Chess.com record handling."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import chess
import chess.engine
import pytest

from mystichess import analysis
from mystichess.cache import Cache
from mystichess.chesscom import archive_is_final, normalize_game_id, result_for, summarize

PGN = """[White "kinabalu"]
[Black "rival"]
[Result "0-1"]

1. e4 e5 2. Qh5 Nc6 3. Qxf7+ Kxf7 0-1
"""


def flat_positions(count: int) -> list[dict]:
    """A game's worth of dead-level evaluations with no engine line."""
    return [{"value": 0, "pv": []} for _ in range(count)]


def test_win_prob_is_symmetric_and_saturates_on_mate():
    """Level is 50%, the two sides mirror each other, and mate scores pin to 0 or 100."""
    assert analysis.win_prob(0) == pytest.approx(50.0)
    assert analysis.win_prob(300) + analysis.win_prob(-300) == pytest.approx(100.0)
    assert analysis.win_prob(analysis.MATE_VALUE - 3) == 100.0
    assert analysis.win_prob(-analysis.MATE_VALUE + 3) == 0.0


def test_describe_distinguishes_cp_and_mate():
    """Centipawns render as pawns; mates render as moves to mate with the losing side negative."""
    assert analysis.describe(150) == {"cp": 150, "text": "+1.50"}
    assert analysis.describe(analysis.MATE_VALUE - 3) == {"mate": 3, "text": "#3"}
    assert analysis.describe(-analysis.MATE_VALUE + 2) == {"mate": -2, "text": "#-2"}


def test_parse_move_accepts_san_and_uci_and_rejects_illegal():
    """Both notations resolve to the same move and nonsense raises a clear error."""
    board = chess.Board()
    assert analysis.parse_move(board, "Nf3") == analysis.parse_move(board, "g1f3")
    with pytest.raises(ValueError, match="not a legal move"):
        analysis.parse_move(board, "Qh5")


def test_lichess_url_orients_for_black():
    """Spaces become underscores and Black gets a flipped board."""
    fen = chess.Board().fen()
    assert " " not in analysis.lichess_url(fen, chess.WHITE)
    assert analysis.lichess_url(fen, chess.BLACK).endswith("?color=black")


def test_find_moments_flags_the_blunder_and_hides_the_answer():
    """A queen hung from a level position is a blunder; the best move appears only under 'spoiler'."""
    game = analysis.load_game(PGN)
    positions = flat_positions(7)
    positions[4] = {"value": 30, "pv": ["h5f3", "g8f6"]}
    positions[5] = {"value": 900, "pv": ["e8f7"]}
    positions[6] = {"value": -900, "pv": []}
    found = analysis.find_moments(game, positions, chess.WHITE, 150, 5)
    assert found["counts"]["blunder"] == 1
    (moment,) = found["moments"]
    assert moment["played_move"] == "Qxf7+" and moment["move_number"] == 3
    assert "best_move" not in moment
    assert moment["spoiler"]["best_move"] == "Qf3"
    assert moment["spoiler"]["cp_loss"] == 930


def test_find_moments_ignores_big_swings_in_won_or_lost_positions():
    """Losing 300 cp while still winning easily, or while already lost, is not a critical moment."""
    game = analysis.load_game(PGN)
    won = flat_positions(7)
    won[4] = {"value": 900, "pv": ["h5f3"]}
    won[5] = {"value": -600, "pv": []}
    assert analysis.find_moments(game, won, chess.WHITE, 150, 5)["moments"] == []
    lost = flat_positions(7)
    lost[4] = {"value": -600, "pv": ["h5f3"]}
    lost[5] = {"value": 950, "pv": []}
    assert analysis.find_moments(game, lost, chess.WHITE, 150, 5)["moments"] == []


def test_find_moments_only_looks_at_the_players_moves():
    """The opponent's errors are not reported."""
    game = analysis.load_game(PGN)
    positions = flat_positions(7)
    positions[3] = {"value": 0, "pv": ["g7g6"]}
    positions[4] = {"value": 800, "pv": ["h5f7"]}
    positions[5] = {"value": -800, "pv": []}
    positions[6] = {"value": 800, "pv": []}
    assert analysis.find_moments(game, positions, chess.WHITE, 150, 5)["moments"] == []


def test_terminal_value_reports_checkmate_against_side_to_move():
    """The mated side sees the worst possible value; ordinary positions have none."""
    mated = chess.Board("rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3")
    assert analysis.terminal_value(mated) == -analysis.MATE_VALUE
    assert analysis.terminal_value(chess.Board()) is None


def test_summarize_reads_the_game_from_the_players_side():
    """Color, opponent and result follow the requested username regardless of case."""
    record = {
        "url": "https://www.chess.com/game/daily/42",
        "pgn": '[ECO "D15"]\n\n1. d4 d5 0-1',
        "end_time": 1652254803,
        "time_class": "daily",
        "time_control": "1/1209600",
        "eco": "https://www.chess.com/openings/Slav-Defense",
        "white": {"username": "kinabalu", "rating": 1415, "result": "timeout"},
        "black": {"username": "rival", "rating": 1355, "result": "win"},
    }
    summary = summarize(record, "KINABALU")
    assert summary["game_id"] == "daily/42"
    assert (summary["color"], summary["result"], summary["result_detail"]) == ("white", "loss", "timeout")
    assert (summary["opponent"], summary["opening"], summary["eco"]) == ("rival", "Slav Defense", "D15")
    assert summary["date"] == "2022-05-11"


def test_result_codes_and_ids():
    """Result codes collapse to three outcomes and ids are accepted bare or as URLs."""
    assert [result_for(c) for c in ("win", "checkmated", "resigned", "stalemate", "agreed")] == [
        "win", "loss", "loss", "draw", "draw",
    ]
    assert normalize_game_id("https://www.chess.com/game/live/7/") == "live/7"
    assert normalize_game_id("daily/42") == "daily/42"


def test_only_past_months_are_final():
    """The current month's archive must be refetched; earlier ones never change."""
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    assert archive_is_final("https://api.chess.com/pub/player/x/games/2026/11", now)
    assert not archive_is_final("https://api.chess.com/pub/player/x/games/2026/12", now)


def test_cache_round_trips_games_and_evals():
    """Stored archives and engine lines come back as written, keyed by their exact search settings."""
    cache = Cache(":memory:")
    archive = "https://api.chess.com/pub/player/x/games/2022/05"
    cache.store_archive(archive, "X", [{"url": "https://www.chess.com/game/daily/42", "end_time": 5}])
    assert cache.has_archive(archive) and not cache.has_archive(archive + "x")
    record, username = cache.game("daily/42")
    assert record["end_time"] == 5 and username == "x"
    cache.put_eval("fen", 18, 1, "", [{"value": 12, "pv": ["e2e4"]}])
    assert cache.get_eval("fen", 18, 1, "") == [{"value": 12, "pv": ["e2e4"]}]
    assert cache.get_eval("fen", 16, 1, "") is None


class FakeEngine:
    """Stands in for Stockfish: answers every search with one line at a fixed depth."""

    def __init__(self, reached: int) -> None:
        """Remember the depth to report and count how often it is asked."""
        self.reached = reached
        self.calls = 0

    async def analyse(self, board, depth, multipv=1, root_moves=None):
        """Return a single info dict the way python-chess would."""
        self.calls += 1
        score = chess.engine.PovScore(chess.engine.Cp(25), board.turn)
        return [{"score": score, "pv": [chess.Move.from_uci("e2e4")], "depth": self.reached}]


def test_time_capped_search_reports_reached_depth_and_is_not_cached():
    """A search cut short says how deep it got and is searched again next time; a full one is cached."""
    cache = Cache(":memory:")
    fen = chess.Board().fen()
    capped = FakeEngine(reached=14)
    first = asyncio.run(analysis.analyze_position(capped, cache, fen, 22, 1))
    assert (first["depth"], first["requested_depth"], first["time_capped"]) == (14, 22, True)
    asyncio.run(analysis.analyze_position(capped, cache, fen, 22, 1))
    assert capped.calls == 2
    full = FakeEngine(reached=22)
    done = asyncio.run(analysis.analyze_position(full, cache, fen, 22, 1))
    assert done["depth"] == 22 and "time_capped" not in done and not done["from_cache"]
    again = asyncio.run(analysis.analyze_position(full, cache, fen, 22, 1))
    assert again["from_cache"] and full.calls == 1
