"""Time capsules: a mistake from a reviewed bot game sealed on its review day, opened again 3, 7 and 35
days later, and fixed for good after three spaced, server-judged solves."""
from __future__ import annotations

import datetime as dt
import json
import time

import pytest
from fastapi.testclient import TestClient

from backend import capsules
from backend.app import create_app
from backend.storage.db import database
from tests.test_sparring import QUEEN_UP, _player, _reviewed, _sql

SEALED = dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.UTC)
# The engine plays 5.Nc3; 5.d4 is 1.2% worse (tests/test_puzzles.py); 5.Nxe5 loses a piece for a pawn.
TWO_GOOD = "rnb1kbnr/pp1p2pp/2p2q2/4pP2/2P5/5N2/PP1P1PPP/RNBQKB1R w KQkq - 1 5"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from backend import settings as s
    monkeypatch.setattr(s.settings, "DB_PATH", str(tmp_path / "t.sqlite3"))
    with TestClient(create_app()) as c:
        yield c


def _row(day: float, solved: bool) -> dict:
    return {"solved": int(solved), "created_at": (SEALED + dt.timedelta(days=day)).strftime("%Y-%m-%d %H:%M:%S")}


def _at(day: float) -> dt.datetime:
    return SEALED + dt.timedelta(days=day)


def test_climb_opens_on_the_ladder_and_counts_only_spaced_solves():
    assert capsules.CAPSULE_DAYS == (3, 7, 35)
    assert capsules.climb(SEALED, []) == (0, _at(3), None)
    assert capsules.climb(SEALED, [_row(4, True)]) == (1, _at(11), None)
    assert capsules.climb(SEALED, [_row(1, True)]) == (0, _at(3), None)  # solved before it opened: does not count
    assert capsules.climb(SEALED, [_row(4, True), _row(5, True)]) == (1, _at(11), None)  # cramming does not climb
    rung2 = [_row(3, True), _row(10, True)]
    assert capsules.climb(SEALED, rung2) == (2, _at(45), None)
    assert capsules.climb(SEALED, rung2 + [_row(20, False)]) == (0, _at(23), None)  # a miss starts again
    fixed = rung2 + [_row(45, True)]
    assert capsules.climb(SEALED, fixed) == (3, None, _at(45))  # fixed on the third solve's day
    assert capsules.climb(SEALED, fixed + [_row(50, False)]) == (3, None, _at(45))  # a later miss does not undo it


def test_ledger_is_cumulative_by_month_and_empty_without_capsules():
    assert capsules.ledger([]) == []
    rows = capsules.ledger([
        {"sealed_at": "2026-10-03T00:00:00+00:00", "fixed_at": "2026-11-20T00:00:00+00:00"},
        {"sealed_at": "2026-11-02T00:00:00+00:00", "fixed_at": None},
    ])
    assert rows[:2] == [{"month": "2026-10", "sealed": 1, "fixed": 0}, {"month": "2026-11", "sealed": 2, "fixed": 1}]
    now = dt.datetime.now(dt.UTC)
    assert rows[-1]["month"] == f"{now.year:04d}-{now.month:02d}" and rows[-1]["sealed"] == 2 and rows[-1]["fixed"] == 1


def _get(client) -> dict:
    return client.get("/api/capsules").json()


def _answer(client, pid: str, uci: str, hinted: bool = False) -> bool:
    r = client.post(f"/api/puzzles/{pid}/attempt", json={"moves": [uci], "mode": "mistakes", "hinted": hinted})
    assert r.status_code == 200, r.text
    return r.json()["solved"]


def _days_pass(client, days: int) -> None:
    """Moves the review and every attempt back in time: as if the days had passed."""
    _sql(client, "UPDATE reviews SET created_at = datetime(created_at, ?)", (f"-{days} days",))
    _sql(client, "UPDATE puzzle_attempts SET created_at = datetime(created_at, ?)", (f"-{days} days",))


def _opens_in(c: dict) -> float:
    return (dt.datetime.fromisoformat(c["opens_at"]) - dt.datetime.now(dt.UTC)).total_seconds() / 86400


def _queen_capsule(client) -> tuple[str, dict]:
    player = _player(client)
    game_id = _reviewed(client, player, ["c3c8", "d8c8"], "0-1", start_fen=QUEEN_UP)  # Qc8?? hangs the queen
    caps = _get(client)["capsules"]
    assert len(caps) == 1 and caps[0]["game_id"] == game_id and caps[0]["ply"] == 1
    return player, caps[0]


def test_a_new_player_has_no_capsules_and_no_ledger(client):
    assert _get(client) == {"capsules": [], "open": 0, "sealed": 0, "fixed": 0, "total": 0, "next_opens_at": None, "ledger": []}


def test_a_mistake_is_sealed_then_fixed_by_three_spaced_solves(client):
    player, c = _queen_capsule(client)
    assert c["fen"] == QUEEN_UP and c["played_san"].startswith("Qc8") and c["best_san"] and c["moves"]
    assert c["win_before"] - c["win_after"] > 30 and c["rung"] == 0 and not c["open"] and not c["fixed"]
    assert 2.9 < _opens_in(c) <= 3  # sealed on the review day, opens three days later
    r = _get(client)
    assert (r["open"], r["sealed"], r["fixed"], r["total"]) == (0, 1, 0, 1) and r["next_opens_at"] == c["opens_at"]
    assert r["ledger"][-1]["sealed"] == 1 and r["ledger"][-1]["fixed"] == 0
    assert player not in json.dumps(r)  # rule 9: no player id on the wire
    best = c["moves"][0]

    assert _answer(client, c["id"], best)  # solved, but before the opening: no rung
    assert _get(client)["capsules"][0]["rung"] == 0
    for days, rung, next_gap in ((4, 1, 7), (8, 2, 35)):
        _days_pass(client, days)
        assert _get(client)["capsules"][0]["open"]
        assert _answer(client, c["id"], best)
        c = _get(client)["capsules"][0]
        assert c["rung"] == rung and not c["open"] and next_gap - 0.1 < _opens_in(c) <= next_gap
    _days_pass(client, 36)
    assert _answer(client, c["id"], best)
    r = _get(client)
    c = r["capsules"][0]
    assert c["fixed"] and c["rung"] == 3 and c["opens_at"] is None and not c["open"]
    assert (r["fixed"], r["open"], r["sealed"], r["next_opens_at"]) == (1, 0, 0, None)
    assert r["ledger"][-1] == {**r["ledger"][-1], "sealed": 1, "fixed": 1} and len(r["ledger"]) >= 2
    assert not _answer(client, c["id"], "c3c8")  # a later miss does not undo it
    assert _get(client)["capsules"][0]["fixed"]
    job = client.post(f"/api/review/games/{c['game_id']}", json={"mode": "quick"}).json()  # a re-review moves the review date
    for _ in range(600):
        if client.get(f"/api/review/jobs/{job['id']}").json()["status"] == "done":
            break
    assert _get(client)["fixed"] == 1  # the first attempt keeps the sealing date


def test_a_wrong_move_and_a_hinted_one_do_not_climb_and_reset_the_ladder(client):
    _, c = _queen_capsule(client)
    best = c["moves"][0]
    _days_pass(client, 4)
    assert _answer(client, c["id"], best)
    _days_pass(client, 8)
    assert not _answer(client, c["id"], "c3c8")  # the server judges the miss
    c = _get(client)["capsules"][0]
    assert c["rung"] == 0 and not c["open"] and 2.9 < _opens_in(c) <= 3
    _days_pass(client, 4)
    assert not _answer(client, c["id"], best, hinted=True)  # a hint makes it a miss
    c = _get(client)["capsules"][0]
    assert c["rung"] == 0 and not c["open"]


def test_a_move_just_as_good_as_the_best_climbs(client):
    player = _player(client)
    _reviewed(client, player, ["f3e5"], "0-1", start_fen=TWO_GOOD)  # Nxe5? loses a piece for a pawn
    c = _get(client)["capsules"][0]
    assert c["fen"] == TWO_GOOD and c["moves"][0] != "d2d4"
    _days_pass(client, 4)
    assert _answer(client, c["id"], "d2d4")  # not the engine's move, within GOOD_MAX_DROP of it
    assert _get(client)["capsules"][0]["rung"] == 1


def test_capsules_are_scoped_to_their_player(client):
    _, c = _queen_capsule(client)
    mine = dict(client.cookies)
    client.cookies.clear()  # a second browser: a new guest
    assert _get(client)["total"] == 0
    r = client.post(f"/api/puzzles/{c['id']}/attempt", json={"moves": [c["moves"][0]], "mode": "mistakes"})
    assert r.status_code == 404
    client.cookies.clear()
    client.cookies.update(mine)
    assert _get(client)["total"] == 1


def test_fixed_capsules_earn_the_awards(client, monkeypatch):
    async def ten(player: str) -> int:
        return 10

    a = client.get("/api/awards").json()
    assert a["facts"]["capsules_fixed"] == 0 and not any(x["key"] == "capsule-10" and x["earned"] for x in a["awards"])
    monkeypatch.setattr(capsules, "fixed_count", ten)
    earned = {x["key"] for x in client.get("/api/awards").json()["awards"] if x["earned"]}
    assert "capsule-10" in earned and "capsule-50" not in earned


def _reviewed_at(client, game_id: str) -> str:
    row = client.portal.call(database.fetch_one, "SELECT created_at FROM reviews WHERE game_id = ?", (game_id,))
    return row["created_at"]


def _rereview(client, game_id: str) -> None:
    """Reviews the game again and checks that the review's date moved to now."""
    before = _reviewed_at(client, game_id)
    job = client.post(f"/api/review/games/{game_id}", json={"mode": "quick"}).json()
    for _ in range(600):
        status = client.get(f"/api/review/jobs/{job['id']}").json()["status"]
        if status in ("done", "failed"):
            break
        time.sleep(0.1)
    assert status == "done"
    assert _reviewed_at(client, game_id) > before


def test_a_rereview_keeps_a_capsule_fixed_by_solves_made_on_time(client):
    _, c = _queen_capsule(client)
    best = c["moves"][0]
    for days in (3, 7, 35):  # each solve on the day the capsule opens: the first attempt is after the sealing
        _days_pass(client, days)
        assert _get(client)["capsules"][0]["open"]
        assert _answer(client, c["id"], best)
    assert _get(client)["fixed"] == 1
    _rereview(client, c["game_id"])
    c = _get(client)["capsules"][0]
    assert c["fixed"] and c["rung"] == 3


def test_a_rereview_does_not_reseal_an_unopened_capsule(client):
    _, c = _queen_capsule(client)
    _days_pass(client, 2)
    sealed, opens = _get(client)["capsules"][0]["sealed_at"], _get(client)["capsules"][0]["opens_at"]
    _rereview(client, c["game_id"])
    after = _get(client)["capsules"][0]
    assert (after["sealed_at"], after["opens_at"]) == (sealed, opens)


def test_a_fix_still_counts_once_its_review_leaves_the_last_100(client):
    player, c = _queen_capsule(client)
    best = c["moves"][0]
    for days in (3, 7, 35):
        _days_pass(client, days)
        assert _answer(client, c["id"], best)
    assert client.get("/api/awards").json()["facts"]["capsules_fixed"] == 1
    for i in range(100):  # newer reviews push the fixed one out of the window
        _sql(client, "INSERT INTO games(id, player_id, player_color, bot_id, status, moves_json, source) VALUES(?, ?, 'white', 'sam', 'finished', '[]', 'bot')", (f"g{i}", player))
        _sql(client, "INSERT INTO reviews(game_id, report_json) VALUES(?, ?)", (f"g{i}", json.dumps({"moves": []})))
    assert _get(client)["total"] == 0
    assert client.get("/api/awards").json()["facts"]["capsules_fixed"] == 1
