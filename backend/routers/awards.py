"""Awards: achievements computed from what the store already holds. Nothing is awarded by a flag;
every badge is a query, so it can never be out of date."""
from __future__ import annotations

from fastapi import APIRouter

from .. import capsules, odds, sparring  # module imports: they import this package's routers
from ..bots.roster import BOTS_BY_ID
from ..storage.db import database
from .account import Player

router = APIRouter(prefix="/api/awards", tags=["awards"])


async def _facts(player: str) -> dict:
    games = await database.fetch_all(
        "SELECT bot_id, player_color, result, status FROM games WHERE player_id = ? AND source = 'bot' AND status = 'finished'", (player,)
    )
    wins = [g for g in games if g["result"] in ("1-0", "0-1") and (g["result"] == "1-0") == (g["player_color"] == "white")]
    tiers_beaten = {BOTS_BY_ID[g["bot_id"]].tier for g in wins if g["bot_id"] in BOTS_BY_ID}
    puzzles = await database.fetch_one("SELECT COUNT(*) AS n, SUM(solved) AS s FROM puzzle_attempts WHERE player_id = ? AND mode = 'rated'", (player,))
    lessons = await database.fetch_one("SELECT COUNT(*) AS n FROM player_lessons WHERE player_id = ? AND completed_at IS NOT NULL", (player,))
    reviews = await database.fetch_one("SELECT COUNT(*) AS n FROM reviews r JOIN games g ON g.id = r.game_id WHERE g.player_id = ?", (player,))
    rush = max([await database.get_player_value(player, f"rush_best_{m}", 0) for m in ("3m", "5m", "survival")] or [0])
    dates = await database.get_player_value(player, "daily_solved_dates", [])
    rating = await database.get_player_value(player, "puzzle_rating", None)
    endgames = await database.get_player_value(player, "endgame_stats", {})
    return {
        "games": len(games), "wins": len(wins), "tiers_beaten": tiers_beaten,
        "puzzles_solved": int(puzzles["s"] or 0), "puzzles_tried": int(puzzles["n"] or 0),
        "lessons_done": int(lessons["n"] or 0), "reviews": int(reviews["n"] or 0), "rush_best": rush,
        "daily_days": len(dates), "puzzle_rating": rating["rating"] if rating else None,
        "endgames_solved": sum(1 for v in endgames.values() if v.get("solved")),
        "sparring_retired": await sparring.retired_count(player),
        "capsules_fixed": await capsules.fixed_count(player),
        "odds_beaten": set(await odds.beaten(player)),
    }


AWARDS = [
    ("first-game", "First game", "Finish a game against a bot", lambda f: f["games"] >= 1),
    ("first-win", "First win", "Beat any bot", lambda f: f["wins"] >= 1),
    ("beginner-slayer", "Beginner slayer", "Beat a beginner bot", lambda f: "beginner" in f["tiers_beaten"]),
    ("club-strength", "Club strength", "Beat an intermediate bot", lambda f: "intermediate" in f["tiers_beaten"]),
    ("expert", "Expert", "Beat an advanced bot", lambda f: "advanced" in f["tiers_beaten"]),
    ("giant-killer", "Giant killer", "Beat a master bot", lambda f: "master" in f["tiers_beaten"]),
    ("ten-games", "Ten games", "Finish ten games", lambda f: f["games"] >= 10),
    ("fifty-games", "Fifty games", "Finish fifty games", lambda f: f["games"] >= 50),
    ("first-review", "Student of the game", "Review a game", lambda f: f["reviews"] >= 1),
    ("ten-reviews", "Analyst", "Review ten games", lambda f: f["reviews"] >= 10),
    ("tactics-newbie", "Tactics newbie", "Solve a rated puzzle", lambda f: f["puzzles_solved"] >= 1),
    ("tactics-50", "Puzzle regular", "Solve fifty rated puzzles", lambda f: f["puzzles_solved"] >= 50),
    ("tactics-500", "Puzzle veteran", "Solve five hundred rated puzzles", lambda f: f["puzzles_solved"] >= 500),
    ("rated-1500", "1500 club", "Reach a 1500 puzzle rating", lambda f: (f["puzzle_rating"] or 0) >= 1500),
    ("rated-2000", "2000 club", "Reach a 2000 puzzle rating", lambda f: (f["puzzle_rating"] or 0) >= 2000),
    ("rush-10", "Rush starter", "Score 10 in Puzzle Rush", lambda f: f["rush_best"] >= 10),
    ("rush-25", "Rush runner", "Score 25 in Puzzle Rush", lambda f: f["rush_best"] >= 25),
    ("daily-7", "One week", "Solve the daily puzzle on seven days", lambda f: f["daily_days"] >= 7),
    ("daily-30", "One month", "Solve the daily puzzle on thirty days", lambda f: f["daily_days"] >= 30),
    ("first-lesson", "First lesson", "Complete a lesson", lambda f: f["lessons_done"] >= 1),
    ("ten-lessons", "Diligent", "Complete ten lessons", lambda f: f["lessons_done"] >= 10),
    ("endgame-5", "Technician", "Solve five endgame drills", lambda f: f["endgames_solved"] >= 5),
    ("second-chance", "Second chance", "Retire a turning point from one of your games", lambda f: f["sparring_retired"] >= 1),
    ("capsule-10", "Fixed 10 old mistakes", "Fix ten old mistakes in the Time capsule", lambda f: f["capsules_fixed"] >= 10),
    ("capsule-50", "Fixed 50 old mistakes", "Fix fifty old mistakes in the Time capsule", lambda f: f["capsules_fixed"] >= 50),
    ("odds-queen", "Queen odds", "Beat Viktor at queen odds", lambda f: "queen" in f["odds_beaten"]),
    ("odds-knight", "Knight odds", "Beat Viktor at knight odds", lambda f: "knight" in f["odds_beaten"]),
    ("odds-even", "Even terms", "Beat Viktor in an even game in the gauntlet", lambda f: "even" in f["odds_beaten"]),
]


@router.get("")
async def awards(player: Player) -> dict:
    f = await _facts(player)
    out = [{"key": k, "name": n, "how": h, "earned": bool(test(f))} for k, n, h, test in AWARDS]
    return {"awards": out, "earned": sum(1 for a in out if a["earned"]), "total": len(out), "facts": {k: (sorted(v) if isinstance(v, set) else v) for k, v in f.items()}}
