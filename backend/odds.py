"""Odds gauntlet: six games against one strong bot, each from a start position with less of his material.
The player is White. A rung is beaten by a finished, unassisted win; the next rung opens when the one
below is beaten. Progress is a query over the finished odds games: nothing is stored but the games."""
from __future__ import annotations

from dataclasses import dataclass

import chess

from .bots.roster import bot_public, get_bot
from .storage.db import database

SOURCE_ODDS = "odds"  # games.source for a gauntlet game; GameState.source in frontend/src/lib/api.ts mirrors it


@dataclass(frozen=True)
class Rung:
    key: str
    label: str
    fen: str | None  # None: the normal start position, so the opening book still names the opening
    bot_id: str
    greeting: str


# Easiest first. The rook rung loses Black's queenside castling right with the a8 rook.
ODDS_RUNGS: tuple[Rung, ...] = (
    Rung("queen", "Queen odds", "rnb1kbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", "viktor",
         "Take my queen. You will need it."),
    Rung("rook", "Rook odds", "1nbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQk - 0 1", "viktor",
         "A rook for you. Use it before I make it irrelevant."),
    Rung("two-knights", "Two knights odds", "r1bqkb1r/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", "viktor",
         "No knights for me. I will manage."),
    Rung("knight", "Knight odds", "r1bqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", "viktor",
         "One knight. That is all I give now."),
    Rung("pawn", "Pawn and move", "rnbqkbnr/ppppp1pp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", "viktor",
         "My f-pawn and the first move. Watch my king's side."),
    Rung("even", "Even game", None, "viktor", "No gifts left. Show me what you learned."),
)
RUNGS_BY_KEY = {r.key: r for r in ODDS_RUNGS}
_BY_FEN = {chess.Board(r.fen).fen(): r for r in ODDS_RUNGS if r.fen}


def rung_of(start_fen: str | None) -> Rung | None:
    """The rung of an odds game's start position (None start: the even rung)."""
    if start_fen is None:
        return RUNGS_BY_KEY["even"]
    return _BY_FEN.get(chess.Board(start_fen).fen())


def removed(rung: Rung) -> list[str]:
    """The piece letters taken off the bot's side, from the piece counts against the normal start."""
    if rung.fen is None:
        return []
    full, board = chess.Board(), chess.Board(rung.fen)
    return [chess.piece_symbol(pt).upper() for pt in chess.PIECE_TYPES[::-1]
            for _ in range(len(full.pieces(pt, chess.BLACK)) - len(board.pieces(pt, chess.BLACK)))]


async def beaten(player: str) -> dict[str, str]:
    """Rung key -> time of the first finished, unassisted win on that rung."""
    rows = await database.fetch_all(
        "SELECT start_fen, player_color, result, assisted, updated_at FROM games "
        "WHERE player_id = ? AND source = ? AND status = 'finished' ORDER BY updated_at",
        (player, SOURCE_ODDS),
    )
    out: dict[str, str] = {}
    for r in rows:
        rung = rung_of(r["start_fen"])
        won = r["result"] == ("1-0" if r["player_color"] == "white" else "0-1")
        if rung and won and not r["assisted"]:
            out.setdefault(rung.key, r["updated_at"])
    return out


async def rungs(player: str) -> list[dict]:
    won = await beaten(player)
    return [{
        "key": r.key, "label": r.label, "fen": r.fen, "bot": bot_public(get_bot(r.bot_id)), "greeting": r.greeting,
        "removed": removed(r), "beaten_at": won.get(r.key), "open": i == 0 or ODDS_RUNGS[i - 1].key in won,
    } for i, r in enumerate(ODDS_RUNGS)]
