"""Second chances: the turning point of each reviewed bot game the player did not win, played again
from that position against a bot near the player's level. A position where the player was winning is
a "convert this" drill (win it); a level one is a "hold this" drill (draw or better). The spaced ladder
is a query over the finished sparring games: nothing is stored but the games themselves."""
from __future__ import annotations

import datetime as dt
import json

import chess

from .bots.roster import BOTS, TIER_ADVANCED, TIER_BEGINNER, TIER_INTERMEDIATE, Bot
from .review.report import KEY_MOMENT_MIN_SWING
from .routers.learn import REVIEW_LADDER_DAYS, player_level
from .routers.puzzles import MISTAKE_CLASSES
from .storage.db import database

# Wire names for a drill's goal; GameState.goal and frontend/src/lib/api.ts mirror them.
GOAL_WIN = "win"
GOAL_HOLD = "hold"
CONVERT_MIN_WIN = 70.0  # the player's win% before the drop: at or above, the position was won
HOLD_MIN_WIN = 35.0  # 35-65: the position was level; under 35 the game was already lost
HOLD_MAX_WIN = 65.0
RETIRE_AFTER = 3  # spaced successes that retire a position
# Days needed since the last counted success before the next one counts: the first success any time,
# then the first two rungs of the Learn review ladder (one home for the ladder).
SPACING = (0,) + REVIEW_LADDER_DAYS[:2]
DEFAULT_LEVEL = 1200  # no settled puzzle rating and no review estimate (a guess)
CLASSIC_TIERS = (TIER_BEGINNER, TIER_INTERMEDIATE, TIER_ADVANCED)


def _player_won(result: str | None, color: str) -> bool:
    return result in ("1-0", "0-1") and (result == "1-0") == (color == "white")


def opponent_for(level: dict | None, side: dict) -> Bot:
    """The classic bot nearest the player's level: the settled puzzle rating, else the review's estimate."""
    rating = level["puzzle_rating"] if level else side.get("estimated_rating") or DEFAULT_LEVEL
    return min((b for b in BOTS if b.tier in CLASSIC_TIERS), key=lambda b: abs(b.elo - rating))


async def turning_points(player: str) -> list[dict]:
    """One per reviewed bot game the player lost or drew: the position before their biggest drop,
    when that position was won or level."""
    rows = await database.fetch_all(
        "SELECT r.game_id, r.report_json, g.player_color, g.bot_id, g.result FROM reviews r JOIN games g ON g.id = r.game_id "
        "WHERE g.player_id = ? AND g.source = 'bot' ORDER BY r.created_at DESC LIMIT 100",
        (player,),
    )
    level = await player_level(player)
    out = []
    for r in rows:
        color = r["player_color"]
        if _player_won(r["result"], color):
            continue
        rep = json.loads(r["report_json"])
        drops = [m for m in rep["moves"] if m["color"] == color and m["classification"] in MISTAKE_CLASSES]
        if not drops:
            continue
        m = max(drops, key=lambda m: m["win_before"] - m["win_after"])
        if m["win_before"] - m["win_after"] < KEY_MOMENT_MIN_SWING:
            continue
        if m["win_before"] >= CONVERT_MIN_WIN:
            goal = GOAL_WIN
        elif HOLD_MIN_WIN <= m["win_before"] <= HOLD_MAX_WIN:
            goal = GOAL_HOLD
        else:
            continue
        bot = opponent_for(level, rep[color])
        board = chess.Board(m["fen_before"])
        board.halfmove_clock = 0  # the drill is a fresh game: the original game's fifty-move count does not carry over
        out.append({
            "id": f"{r['game_id']}-{m['ply']}", "game_id": r["game_id"], "ply": m["ply"], "move_number": m["move_number"],
            "played_san": m["san"], "best_move_san": m["best_move_san"], "fen": board.fen(), "player_color": color,
            "goal": goal, "win_before": m["win_before"], "bot_id": r["bot_id"],
            "bot": {"id": bot.id, "name": bot.name, "avatar": bot.avatar, "elo": bot.elo},
        })
    return out


def _when(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text).replace(tzinfo=dt.UTC)  # SQLite's datetime('now') is UTC


async def _finished_games(player: str) -> list:
    return await database.fetch_all(
        "SELECT start_fen, goal, result, player_color, updated_at FROM games "
        "WHERE player_id = ? AND source = 'sparring' AND status = 'finished' ORDER BY updated_at",
        (player,),
    )


def _climb(goal: str, games: list) -> tuple[int, dt.datetime | None, int]:
    """The rung, the last counted success and the attempts after these games (all from one position and goal).
    A failure starts the ladder again; a success counts only once its spacing has passed."""
    rung, last, attempts = 0, None, 0
    for g in games:
        if rung >= RETIRE_AFTER:
            break
        attempts += 1
        won = _player_won(g["result"], g["player_color"])
        if not (won or (goal == GOAL_HOLD and g["result"] == "1/2-1/2")):
            rung, last = 0, None
        elif last is None or _when(g["updated_at"]) - last >= dt.timedelta(days=SPACING[rung]):
            rung, last = rung + 1, _when(g["updated_at"])
    return rung, last, attempts


async def ladder(player: str, points: list[dict]) -> list[dict]:
    """Each point with its rung (0-3), whether it is retired or due, its attempts and when it is next due."""
    games = await _finished_games(player)
    now = dt.datetime.now(dt.UTC)
    out = []
    for p in points:
        rung, last, attempts = _climb(p["goal"], [g for g in games if g["start_fen"] == p["fen"] and g["goal"] == p["goal"]])
        retired = rung >= RETIRE_AFTER
        due_at = None if retired else (last + dt.timedelta(days=SPACING[rung]) if last else now)
        out.append({**p, "rung": rung, "retired": retired, "attempts": attempts,
                    "due_at": due_at.isoformat() if due_at else None, "due": due_at is not None and due_at <= now})
    return out


async def retired_count(player: str) -> int:
    """Positions retired, read from the sparring games alone, so a re-review or an old review does not undo one."""
    groups: dict[tuple[str, str], list] = {}
    for g in await _finished_games(player):
        groups.setdefault((g["start_fen"], g["goal"]), []).append(g)
    return sum(1 for (_, goal), gs in groups.items() if _climb(goal, gs)[0] >= RETIRE_AFTER)
