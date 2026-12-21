"""Time capsules: every mistake puzzle from a reviewed bot game is sealed on the day of its review and
opens again on a spaced schedule. A solve made once the capsule is open climbs one rung; a miss starts
the ladder again; three spaced solves fix the mistake for good. All state is a query over the review
and the player's 'mistakes' attempts (the same rows the "My mistakes" tab writes): nothing else is stored."""
from __future__ import annotations

import datetime as dt

from .routers.learn import REVIEW_LADDER_DAYS
from .routers.puzzles import mistake_puzzles
from .sparring import RETIRE_AFTER, _when
from .storage.db import database

# Days from sealing (or the last counted solve) to the next opening: rungs of the Learn review ladder,
# so the ladder keeps one home. Index = the capsule's rung.
CAPSULE_DAYS = (REVIEW_LADDER_DAYS[1], REVIEW_LADDER_DAYS[2], REVIEW_LADDER_DAYS[4])


def climb(sealed_at: dt.datetime, attempts: list) -> tuple[int, dt.datetime | None, dt.datetime | None]:
    """The rung, the next opening (None once fixed) and the time it was fixed (None until then),
    from the attempts in the order they were made. A solve before the opening does not count."""
    rung, opens_at = 0, sealed_at + dt.timedelta(days=CAPSULE_DAYS[0])
    for a in attempts:
        at = _when(a["created_at"])
        if not a["solved"]:
            rung, opens_at = 0, at + dt.timedelta(days=CAPSULE_DAYS[0])
        elif at >= opens_at:
            rung += 1
            if rung >= RETIRE_AFTER:
                return rung, None, at
            opens_at = at + dt.timedelta(days=CAPSULE_DAYS[rung])
    return rung, opens_at, None


async def _attempts(player: str) -> dict[str, list]:
    """The player's 'mistakes' attempts on each capsule, in the order they were made."""
    rows = await database.fetch_all(
        "SELECT puzzle_id, solved, created_at FROM puzzle_attempts "
        "WHERE player_id = ? AND mode = 'mistakes' AND puzzle_id LIKE 'mistake-%' ORDER BY id",
        (player,),
    )
    by_id: dict[str, list] = {}
    for r in rows:
        by_id.setdefault(r["puzzle_id"], []).append(r)
    return by_id


async def capsule_state(player: str) -> list[dict]:
    """Each mistake puzzle as a capsule: its rung (0-3), when it opens, whether it is open now, and when it was fixed."""
    by_id = await _attempts(player)
    now = dt.datetime.now(dt.UTC)
    out = []
    for p in await mistake_puzzles(player):
        attempts = by_id.get(p["id"], [])
        sealed = _when(p["sealed_at"])
        rung, opens_at, fixed_at = climb(sealed, attempts)
        out.append({
            "id": p["id"], "fen": p["fen"], "moves": p["moves"], "solver_color": p["solver_color"],
            "game_id": p["source"]["game_id"], "ply": p["source"]["ply"], "played_san": p["source"]["played"],
            "best_san": p["best_san"], "win_before": p["win_before"], "win_after": p["win_after"],
            "played_on": p["played_on"], "sealed_at": sealed.isoformat(), "rung": rung,
            "opens_at": opens_at.isoformat() if opens_at else None, "open": opens_at is not None and opens_at <= now,
            "fixed": fixed_at is not None, "fixed_at": fixed_at.isoformat() if fixed_at else None,
        })
    return out


def _month(iso: str) -> str:
    return iso[:7]


def ledger(capsules: list[dict]) -> list[dict]:
    """Capsules sealed and fixed so far at the end of each month, from the first sealing to this month.
    No capsules: an empty list, not a row of zeros."""
    if not capsules:
        return []
    first = min(_month(c["sealed_at"]) for c in capsules)
    now = dt.datetime.now(dt.UTC)
    y, m = int(first[:4]), int(first[5:7])
    out = []
    while (y, m) <= (now.year, now.month):
        month = f"{y:04d}-{m:02d}"
        out.append({
            "month": month,
            "sealed": sum(1 for c in capsules if _month(c["sealed_at"]) <= month),
            "fixed": sum(1 for c in capsules if c["fixed_at"] and _month(c["fixed_at"]) <= month),
        })
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


async def fixed_count(player: str) -> int:
    """Capsules fixed for good, from the attempts and every review's sealing date: a fix stays counted
    when its review leaves the last 100 that the capsule list reads."""
    reviews = await database.fetch_all(
        "SELECT r.game_id, COALESCE(r.first_reviewed_at, r.created_at) AS sealed_at FROM reviews r "
        "JOIN games g ON g.id = r.game_id WHERE g.player_id = ? AND g.source = 'bot'",
        (player,),
    )
    sealed = {r["game_id"]: _when(r["sealed_at"]) for r in reviews}
    fixed = 0
    for pid, attempts in (await _attempts(player)).items():
        game_id = pid.removeprefix("mistake-").rsplit("-", 1)[0]  # mistake-{game_id}-{ply}
        if game_id in sealed and climb(sealed[game_id], attempts)[2] is not None:
            fixed += 1
    return fixed
