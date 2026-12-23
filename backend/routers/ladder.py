"""The Ladder: a playing rating from unassisted games against the calibrated bots (routers/play.py
is_rated), Glicko-2 against each bot's measured strength (bots/roster.py LADDER_ELO). The rungs, the
rival and the monthly seasons are queries over the games: nothing is stored but the games and the rating."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter

from ..bots.roster import BOTS_BY_ID, LADDER_ELO, bot_public
from ..puzzles.glicko import PROVISIONAL_RD, Rating
from ..storage.db import database
from .account import Player

router = APIRouter(prefix="/api/ladder", tags=["ladder"])

RATING_KEY = "play_rating"  # player_values key; routers/play.py writes it when a rated game ends


async def ladder_rating(player: str) -> Rating:
    d = await database.get_player_value(player, RATING_KEY, None)
    return Rating(**d) if d else Rating()


def _won(g: dict) -> bool:
    return g["result"] in ("1-0", "0-1") and (g["result"] == "1-0") == (g["player_color"] == "white")


def _season(month: str, games: list[dict]) -> dict:
    wins = [g for g in games if _won(g)]
    upsets = [(LADDER_ELO[g["bot_id"]] - g["rating_before"], g) for g in wins if g["bot_id"] in LADDER_ELO]
    gap, best = max(upsets, key=lambda u: u[0], default=(0, None))
    return {
        "month": month, "games": len(games), "wins": len(wins),
        "peak": max((g["rating_after"] for g in games), default=None),
        "best_upset": {"bot_id": best["bot_id"], "bot_name": BOTS_BY_ID[best["bot_id"]].name, "ladder_elo": LADDER_ELO[best["bot_id"]],
                       "rating": best["rating_before"], "gap": gap} if best and gap > 0 else None,
    }


@router.get("")
async def ladder(player: Player) -> dict:
    stored = await database.get_player_value(player, RATING_KEY, None)
    rated = await database.fetch_all(
        "SELECT bot_id, player_color, result, rating_before, rating_after, updated_at FROM games "
        "WHERE player_id = ? AND rating_after IS NOT NULL ORDER BY updated_at, rowid", (player,))
    # head-to-head counts every finished game against the bot from the start position, rated or not: the record the player remembers
    h2h = {r["bot_id"]: r for r in await database.fetch_all(
        "SELECT bot_id, COUNT(*) AS n, SUM(CASE WHEN result = '1/2-1/2' THEN 1 ELSE 0 END) AS draws, "
        "SUM(CASE WHEN (result = '1-0' AND player_color = 'white') OR (result = '0-1' AND player_color = 'black') THEN 1 ELSE 0 END) AS wins "
        "FROM games WHERE player_id = ? AND source = 'bot' AND status = 'finished' AND start_fen IS NULL GROUP BY bot_id", (player,))}
    rungs = []
    for bot_id, elo in sorted(LADDER_ELO.items(), key=lambda kv: kv[1]):
        r = h2h.get(bot_id, {"n": 0, "wins": 0, "draws": 0})
        rungs.append({"bot": bot_public(BOTS_BY_ID[bot_id]), "ladder_elo": elo, "wins": r["wins"], "draws": r["draws"], "losses": r["n"] - r["wins"] - r["draws"]})
    current = stored["rating"] if stored else Rating().rating  # a new player starts where Glicko starts
    rival = next((r for r in rungs if r["wins"] == 0 and r["ladder_elo"] >= current), None)
    months: dict[str, list[dict]] = {}
    for g in rated:
        months.setdefault(g["updated_at"][:7], []).append(g)
    this_month = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")  # updated_at is SQLite's datetime('now'): UTC
    return {
        "rating": {"rating": stored["rating"], "rd": stored["rd"], "provisional": stored["rd"] > PROVISIONAL_RD} if stored else None,
        "history": [{"at": g["updated_at"], "rating": g["rating_after"]} for g in rated],
        "rungs": rungs,
        "rival": rival,
        "season": _season(this_month, months.get(this_month, [])),
        "past_seasons": [_season(m, gs) for m, gs in sorted(months.items(), reverse=True) if m != this_month],
    }
