"""Puzzle API: the next rated puzzle, custom puzzles by theme, attempts with Glicko-2 updates,
Puzzle Rush runs, the daily puzzle, and the solver's stats."""
from __future__ import annotations

import datetime as dt
import json
import random

import chess
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ..content.lessons import lesson_for_theme
from ..engine.pool import pool
from ..locks import KeyedLocks
from ..puzzles.difficulty import difficulty
from ..puzzles.glicko import Rating, update
from ..puzzles.store import PuzzleLibrary, load_library
from ..review import classify as C
from ..review.report import review_moves
from ..storage.db import database
from .account import Player
from .review import QUICK_DEPTH

router = APIRouter(prefix="/api/puzzles", tags=["puzzles"])

RATING_KEY = "puzzle_rating"
RUSH_LENGTH = 60
_RATING_LOCKS = KeyedLocks()  # one rating read-update-write at a time per player


class AttemptRequest(BaseModel):
    moves: list[str] = Field(default_factory=list, max_length=40)  # the solver's moves in UCI, as played
    hinted: bool = False  # a hint was used: the attempt counts as missed (it can only lower the result)
    seconds: float | None = Field(None, ge=0)
    mode: str = Field("rated", pattern="^(rated|custom|rush|daily|mistakes|review)$")


def solves(fen: str, line: list[str], played: list[str], *, solver_first: bool) -> bool:
    """Replays the solver's moves against the puzzle line with python-chess. Solved when every solver
    move is the line's move and the line ends, or when the solver mates (any mate counts, as on lichess)."""
    board = chess.Board(fen)
    i = 0
    if not solver_first:
        board.push_uci(line[0])
        i = 1
    for uci in played:
        if i >= len(line):
            return False
        try:
            mv = chess.Move.from_uci(uci)
        except ValueError:
            return False
        if mv not in board.legal_moves:
            return False
        board.push(mv)
        if board.is_checkmate():
            return True
        if mv.uci() != line[i]:
            return False
        if i == len(line) - 1:
            return True
        board.push_uci(line[i + 1])
        i += 2
    return False


async def _player_rating(player: str) -> Rating:
    d = await database.get_player_value(player, RATING_KEY, None)
    return Rating(**d) if d else Rating()


async def _recent_ids(player: str, limit: int = 300) -> set[str]:
    rows = await database.fetch_all("SELECT puzzle_id FROM puzzle_attempts WHERE player_id = ? AND mode != 'contrast' ORDER BY id DESC LIMIT ?", (player, limit))
    return {r["puzzle_id"] for r in rows}


MISTAKE_MIN_CP_LOSS = 150
MISTAKE_CLASSES = ("blunder", "miss", "mistake")


async def just_as_good(fen: str, played: list[str]) -> bool:
    """One legal move the engine rates within GOOD_MAX_DROP of the best (the study's "just as good").
    It also solves a mistake puzzle: in the bots' own games 17 of 41 such positions held a second one."""
    board = chess.Board(fen)
    try:
        move = chess.Move.from_uci(played[0]) if len(played) == 1 else None
    except ValueError:
        return False
    if move not in board.legal_moves:
        return False
    rm = (await review_moves([move], pool, depth=QUICK_DEPTH, start_fen=fen)).moves[0]
    return rm.win_before - rm.win_after <= C.GOOD_MAX_DROP


async def mistake_puzzles(player: str) -> list[dict]:
    """Puzzles made from the player's own mistakes in reviewed bot games: find the move you missed."""
    rows = await database.fetch_all(
        "SELECT r.game_id, r.report_json, COALESCE(r.first_reviewed_at, r.created_at) AS reviewed_at, g.player_color, g.bot_id, g.created_at FROM reviews r JOIN games g ON g.id = r.game_id "
        "WHERE g.player_id = ? AND g.source = 'bot' ORDER BY r.created_at DESC LIMIT 100",
        (player,),
    )
    attempts = await database.fetch_all(
        "SELECT puzzle_id, solved FROM puzzle_attempts WHERE player_id = ? AND mode = 'mistakes' ORDER BY id DESC LIMIT 500", (player,)
    )
    solved_ids = {a["puzzle_id"] for a in attempts if a["solved"]}
    out = []
    for r in rows:
        rep = json.loads(r["report_json"])
        for m in rep["moves"]:
            if m["color"] != r["player_color"] or m["classification"] not in MISTAKE_CLASSES or m["cp_loss"] < MISTAKE_MIN_CP_LOSS:
                continue
            board = chess.Board(m["fen_before"])
            line = []
            try:
                for san in m["best_line_san"][:1]:  # the one move you missed; later moves of the line are often not unique
                    mv = board.parse_san(san)
                    line.append(mv.uci())
                    board.push(mv)
            except ValueError:
                continue
            if not line:
                continue
            pid = f"mistake-{r['game_id']}-{m['ply']}"
            out.append({
                "id": pid, "fen": m["fen_before"], "moves": line, "solver_first": True,
                "rating": difficulty(m["fen_before"], line, ["myMistake", m["phase"], m["classification"]], solver_first=True),
                "themes": ["myMistake", m["phase"], m["classification"]], "goal": "Find the move you missed",
                "source": {"white": "You" if r["player_color"] == "white" else r["bot_id"], "black": "You" if r["player_color"] == "black" else r["bot_id"], "game_id": r["game_id"], "ply": m["ply"], "played": m["san"]},
                "solver_color": r["player_color"], "solved_before": pid in solved_ids,
                "sealed_at": r["reviewed_at"], "played_on": r["created_at"], "best_san": m["best_line_san"][0],
                "win_before": m["win_before"], "win_after": m["win_after"],
            })
    return out


async def due_puzzles(player: str) -> dict:
    """Library puzzles missed before, on the same spaced ladder as lesson tasks, from the attempt history
    alone: every solve since the last miss climbs a rung; a miss starts the ladder again."""
    from .learn import REVIEW_LADDER_DAYS  # one home for the ladder

    rows = await database.fetch_all("SELECT puzzle_id, solved, created_at FROM puzzle_attempts WHERE player_id = ? AND mode != 'rush' ORDER BY id", (player,))
    state: dict[str, dict] = {}
    for r in rows:
        s = state.setdefault(r["puzzle_id"], {"missed": False, "streak": 0, "last": r["created_at"]})
        if r["solved"]:
            s["streak"] += 1
        else:
            s["missed"], s["streak"] = True, 0
        s["last"] = r["created_at"]
    now = dt.datetime.utcnow()
    lib = load_library()
    due, later = [], 0
    for pid, s in state.items():
        p = lib.by_id.get(pid)
        if not s["missed"] or not p:
            continue
        interval = REVIEW_LADDER_DAYS[min(s["streak"], len(REVIEW_LADDER_DAYS) - 1)]
        due_at = dt.datetime.strptime(s["last"][:19], "%Y-%m-%d %H:%M:%S") + dt.timedelta(days=interval)
        if due_at <= now:
            due.append((due_at, p.public()))
        else:
            later += 1
    due.sort(key=lambda t: t[0])
    return {"puzzles": [p for _, p in due], "due": len(due), "later": later}


@router.get("/review")
async def review(player: Player) -> dict:
    return await due_puzzles(player)


@router.get("/mistakes")
async def mistakes(player: Player, limit: int = 40) -> dict:
    out = sorted(await mistake_puzzles(player), key=lambda p: (p["solved_before"], -p["rating"]))
    return {"puzzles": out[:limit], "total": len(out)}


@router.get("/themes")
async def themes() -> dict:
    lib = load_library()
    out = []
    for t in lib.themes():
        lsn = lesson_for_theme(t["key"])
        out.append({**t, "lesson": {"id": lsn.id, "title": lsn.title} if lsn else None})
    return {"themes": out, "total": len(lib.all)}


@router.get("/next")
async def next_puzzle(
    player: Player,
    themes: str | None = Query(None, description="comma separated theme keys"),
    min_rating: int | None = None,
    max_rating: int | None = None,
    opening: str | None = Query(None, description="an opening tag prefix, as the study plan links it: 'Sicilian_Defense'"),
) -> dict:
    lib = load_library()
    if not lib.all:
        raise HTTPException(503, "no puzzles installed; run scripts/generate_puzzles.py")
    if opening:
        from ..plans.catalog import opening_puzzles  # one home for how a tag matches an opening name
        lib = PuzzleLibrary(opening_puzzles(opening))
        if not lib.all:
            raise HTTPException(404, f"no puzzle carries the opening tag {opening!r}")
    rating = await _player_rating(player)
    theme_list = [t for t in (themes or "").split(",") if t]
    p = lib.pick(rating=rating.rating, themes=theme_list or None, exclude=await _recent_ids(player),
                 min_rating=min_rating, max_rating=max_rating)
    if p is None:
        raise HTTPException(404, "no puzzle matches those filters")
    return {"puzzle": p.public(), "player_rating": round(rating.rating)}


DAILY_KEY = "daily_solved_dates"


def _streak(dates: list[str], today: dt.date) -> int:
    have = {dt.date.fromisoformat(d) for d in dates}
    day = today if today in have else today - dt.timedelta(days=1)
    n = 0
    while day in have:
        n += 1
        day -= dt.timedelta(days=1)
    return n


def _daily_puzzle(today: dt.date):
    """The same puzzle for everyone on a given day, rated 1200-2000 when the library has one."""
    lib = load_library()
    candidates = [p for p in lib.all if 1200 <= p.rating <= 2000] or lib.all
    return random.Random(today.isoformat()).choice(candidates)


@router.get("/daily")
async def daily(player: Player) -> dict:
    if not load_library().all:
        raise HTTPException(503, "no puzzles installed")
    today = dt.date.today()
    p = _daily_puzzle(today)
    dates = await database.get_player_value(player, DAILY_KEY, [])
    return {"date": today.isoformat(), "puzzle": p.public(), "solved_today": today.isoformat() in dates, "streak": _streak(dates, today)}


@router.get("/{puzzle_id}")
async def get_puzzle(puzzle_id: str) -> dict:
    p = load_library().by_id.get(puzzle_id)
    if not p:
        raise HTTPException(404, "no such puzzle")
    return {"puzzle": p.public()}


@router.post("/{puzzle_id}/attempt")
async def attempt(puzzle_id: str, req: AttemptRequest, player: Player) -> dict:
    """Judges the attempt from the moves played; the browser's verdict is never trusted."""
    async with _RATING_LOCKS[player]:
        return await _judge_attempt(puzzle_id, req, player)


async def _judge_attempt(puzzle_id: str, req: AttemptRequest, player: str) -> dict:
    p = load_library().by_id.get(puzzle_id)
    before = await _player_rating(player)
    if not p and req.mode == "mistakes":
        m = next((x for x in await mistake_puzzles(player) if x["id"] == puzzle_id), None)
        if m is None:
            raise HTTPException(404, f"no mistake puzzle {puzzle_id!r}")
        solved = not req.hinted and (solves(m["fen"], m["moves"], req.moves, solver_first=True) or await just_as_good(m["fen"], req.moves))
        await database.execute(
            "INSERT INTO puzzle_attempts(player_id, puzzle_id, solved, seconds, rating_before, rating_after, mode) VALUES(?,?,?,?,?,?,?)",
            (player, puzzle_id, int(solved), req.seconds, before.rating, before.rating, req.mode),
        )
        return {"solved": solved, "rating_before": round(before.rating), "rating_after": round(before.rating), "delta": 0, "puzzle_rating": None}
    if not p:
        raise HTTPException(404, "no such puzzle")
    solved = solves(p.fen, p.moves, req.moves, solver_first=False) and not req.hinted
    after = before
    # only the first rated attempt on a puzzle moves the rating, as on lichess
    first_rated = req.mode == "rated" and not await database.fetch_one(
        "SELECT 1 FROM puzzle_attempts WHERE player_id = ? AND puzzle_id = ? AND mode = 'rated' LIMIT 1", (player, puzzle_id))
    if first_rated:
        after = update(before, Rating(rating=p.rating, rd=p.rd), 1.0 if solved else 0.0)
        await database.set_player_value(player, RATING_KEY, {"rating": after.rating, "rd": after.rd, "volatility": after.volatility})
    await database.execute(
        "INSERT INTO puzzle_attempts(player_id, puzzle_id, solved, seconds, rating_before, rating_after, mode) VALUES(?,?,?,?,?,?,?)",
        (player, puzzle_id, int(solved), req.seconds, before.rating, after.rating, req.mode),
    )
    streak = None
    if req.mode == "daily" and p.id == _daily_puzzle(dt.date.today()).id:
        dates = await database.get_player_value(player, DAILY_KEY, [])
        today = dt.date.today()
        if solved and today.isoformat() not in dates:
            dates = sorted(set(dates + [today.isoformat()]))[-400:]
            await database.set_player_value(player, DAILY_KEY, dates)
        streak = _streak(dates, today)
    return {"solved": solved, "rating_before": round(before.rating), "rating_after": round(after.rating),
            "delta": round(after.rating - before.rating), "puzzle_rating": p.rating, "streak": streak}


@router.get("/rush/start")
async def rush_start(mode: str = Query("3m", pattern="^(3m|5m|survival)$")) -> dict:
    """A ramp of puzzles from very easy to hard. Difficulty rises with the index."""
    lib = load_library()
    if not lib.all:
        raise HTTPException(503, "no puzzles installed")
    rng = random.Random()
    seq = []
    used: set[str] = set()
    for i in range(RUSH_LENGTH):
        target = 500 + i * 35
        p = lib.pick(rating=target, themes=None, exclude=used, spread=120, rng=rng)
        if p is None or p.id in used:
            break
        used.add(p.id)
        seq.append(p.public())
    return {"mode": mode, "seconds": {"3m": 180, "5m": 300, "survival": None}[mode], "strikes": 3, "puzzles": seq}


class RushResult(BaseModel):
    mode: str = Field(pattern="^(3m|5m|survival)$")
    score: int = Field(ge=0, le=RUSH_LENGTH)
    wrong: int = Field(ge=0, le=RUSH_LENGTH)
    seconds: float = Field(ge=0)


@router.post("/rush/finish")
async def rush_finish(req: RushResult, player: Player) -> dict:
    best = await database.get_player_value(player, f"rush_best_{req.mode}", 0)
    is_best = req.score > best
    if is_best:
        await database.set_player_value(player, f"rush_best_{req.mode}", req.score)
    history = await database.get_player_value(player, f"rush_history_{req.mode}", [])
    history = (history + [{"score": req.score, "wrong": req.wrong, "seconds": req.seconds, "at": dt.datetime.now().isoformat(timespec="seconds")}])[-50:]
    await database.set_player_value(player, f"rush_history_{req.mode}", history)
    return {"best": max(best, req.score), "new_best": is_best, "history": history}


@router.get("/stats/me")
async def stats(player: Player) -> dict:
    rating = await _player_rating(player)
    rows = await database.fetch_all(
        "SELECT solved, mode, created_at, rating_after, puzzle_id FROM puzzle_attempts WHERE player_id = ? ORDER BY id DESC LIMIT 500", (player,)
    )
    rated = [r for r in rows if r["mode"] == "rated"]
    solved = sum(1 for r in rated if r["solved"])
    lib = load_library()
    by_theme: dict[str, dict[str, int]] = {}
    for r in rated:
        p = lib.by_id.get(r["puzzle_id"])
        if not p:
            continue
        for t in p.themes:
            d = by_theme.setdefault(t, {"tried": 0, "solved": 0})
            d["tried"] += 1
            d["solved"] += int(r["solved"])
    weakest = sorted((t for t in by_theme.items() if t[1]["tried"] >= 3), key=lambda kv: kv[1]["solved"] / kv[1]["tried"])[:5]
    return {
        "rating": round(rating.rating), "rd": round(rating.rd), "attempts": len(rated), "solved": solved,
        "accuracy": round(100 * solved / len(rated), 1) if rated else None,
        "history": [{"at": r["created_at"], "rating": round(r["rating_after"])} for r in reversed(rated[:100])],
        "by_theme": by_theme, "weakest_themes": [t for t, _ in weakest],
        "rush_best": {m: await database.get_player_value(player, f"rush_best_{m}", 0) for m in ("3m", "5m", "survival")},
    }
