"""Contrast pairs API ("Does it work?"): a random side of a pair near the player's puzzle rating, the
answer judged on the server and stored in puzzle_attempts with mode 'contrast', and the player's hit
and hold-back counts. Its own prefix: under /api/puzzles, POST /{puzzle_id}/attempt would match."""
from __future__ import annotations

import hashlib
import random

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..puzzles.contrast import FAILS, WORKS, load_pairs
from ..puzzles.store import THEME_INFO, PuzzleLibrary
from ..storage.db import database
from .account import Player
from .puzzles import _player_rating

router = APIRouter(prefix="/api/contrast", tags=["contrast"])

MODE = "contrast"
RECENT_PAIRS = 100  # a pair answered in this many recent answers is not served again while others remain
STATS_WINDOW = 200


class AnswerRequest(BaseModel):
    fen: str = Field(max_length=100)  # the position shown: the server reads the side from it
    play: bool
    seconds: float | None = Field(None, ge=0)


def _served_id(pair_id: str) -> str:
    """The id /next serves: a hash, because the pair id names the library puzzle, which replays to the real side."""
    return hashlib.sha256(pair_id.encode()).hexdigest()[:16]


async def _recent(player: str, limit: int) -> list[dict]:
    return await database.fetch_all(
        "SELECT puzzle_id, solved FROM puzzle_attempts WHERE player_id = ? AND mode = ? ORDER BY id DESC LIMIT ?", (player, MODE, limit))


@router.get("/next")
async def next_pair(player: Player) -> dict:
    pairs = load_pairs()
    if not pairs:
        raise HTTPException(503, "no contrast pairs installed; run scripts/generate_contrast_pairs.py")
    rating = await _player_rating(player)
    recent = {r["puzzle_id"].rsplit(":", 1)[0] for r in await _recent(player, RECENT_PAIRS)}
    pair = PuzzleLibrary(list(pairs.values())).pick(rating=rating.rating, themes=None, exclude=recent)  # same near/fallback as puzzles
    fen = random.choice((pair.fen, pair.twin_fen))
    return {
        "id": _served_id(pair.id), "fen": fen, "last_move": pair.last_move, "move": pair.move, "san": pair.san,
        "solver_color": pair.solver_color, "themes": [THEME_INFO[t][0] for t in pair.themes if t in THEME_INFO], "rating": pair.rating,
    }


@router.post("/{pair_id}/answer")
async def answer(pair_id: str, req: AnswerRequest, player: Player) -> dict:
    """Right when the player plays the move in the position where it works and holds back in the twin."""
    pair = next((p for p in load_pairs().values() if _served_id(p.id) == pair_id), None)
    if pair is None:
        raise HTTPException(404, f"no contrast pair {pair_id!r}")
    side = pair.side_of(req.fen)
    if side is None:
        raise HTTPException(422, f"fen {req.fen!r} is neither side of pair {pair_id!r}")
    correct = req.play == (side == WORKS)
    rating = (await _player_rating(player)).rating
    await database.execute(
        "INSERT INTO puzzle_attempts(player_id, puzzle_id, solved, seconds, rating_before, rating_after, mode) VALUES(?,?,?,?,?,?,?)",
        (player, f"{pair.id}:{side}", int(correct), req.seconds, rating, rating, MODE),
    )
    return {
        "correct": correct, "side": side, "real": {"fen": pair.fen, "win": pair.real_win}, "twin": {"fen": pair.twin_fen, "win": pair.twin_win},
        "edit": {"from": pair.edit_from, "to": pair.edit_to}, "last_move": pair.last_move, "move": pair.move,
        "reasons": pair.reasons, "line_san": pair.line_san, "best_san": pair.best_san,
    }


@router.get("/stats")
async def stats(player: Player) -> dict:
    """Played when it works and held back when it fails, over the last answers; null with none shown."""
    rows = await _recent(player, STATS_WINDOW)
    works = [r["solved"] for r in rows if r["puzzle_id"].endswith(f":{WORKS}")]
    fails = [r["solved"] for r in rows if r["puzzle_id"].endswith(f":{FAILS}")]
    return {
        "works": {"shown": len(works), "played": sum(works)} if works else None,
        "fails": {"shown": len(fails), "held": sum(fails)} if fails else None,
    }
