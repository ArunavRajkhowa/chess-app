"""Second chances: the turning point of a reviewed bot game the player did not win, the game played
again from it against a bot near the player's level, and the spaced ladder over those games."""
from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.bots.roster import get_bot
from backend.routers.puzzles import MISTAKE_CLASSES, RATING_KEY
from backend.storage import games as store
from backend.storage.db import database

QUEEN_UP = "3r2k1/5ppp/8/8/8/2Q5/5PPP/6K1 w - - 0 30"  # White's queen against a rook: 80% for White at depth 12
LOST = "4r1k1/5ppp/8/8/8/8/1n3PPP/2R3K1 w - - 0 30"  # a knight down: 15% for White at depth 12
BLACK_QUEEN_UP = "6k1/5ppp/2q5/8/8/8/5PPP/3R2K1 b - - 0 30"  # QUEEN_UP with the colours swapped


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from backend import settings as s
    monkeypatch.setattr(s.settings, "DB_PATH", str(tmp_path / "t.sqlite3"))
    with TestClient(create_app()) as c:
        yield c


def _player(client) -> str:
    game_id = client.post("/api/play/games", json={"bot_id": "pip", "player_color": "white"}).json()["id"]
    return client.portal.call(database.fetch_one, "SELECT player_id FROM games WHERE id = ?", (game_id,))["player_id"]


def _sql(client, sql: str, params: tuple = ()) -> None:
    client.portal.call(database.execute, sql, params)


def _reviewed(client, player: str, ucis: list[str], result: str, start_fen: str | None = None, color: str = "white") -> str:
    """A finished bot game, stored and reviewed at the quick depth."""
    game_id = client.portal.call(lambda: store.insert_game(player, player_color=color, bot_id="sam", coach_mode=False, start_fen=start_fen))
    moves = [{"uci": u} for u in ucis]
    _sql(client, "UPDATE games SET moves_json = ?, status = 'finished', result = ? WHERE id = ?", (json.dumps(moves), result, game_id))
    job = client.post(f"/api/review/games/{game_id}", json={"mode": "quick"}).json()
    for _ in range(600):
        j = client.get(f"/api/review/jobs/{job['id']}").json()
        if j["status"] == "done":
            return game_id
        assert j["status"] != "failed", j
        time.sleep(0.1)
    raise AssertionError("review did not finish")


def _report_move(client, game_id: str, ply: int) -> dict:
    return client.get(f"/api/review/games/{game_id}").json()["report"]["moves"][ply - 1]


def _set_rating(client, player: str, rating: float) -> None:
    client.portal.call(database.set_player_value, player, RATING_KEY, {"rating": rating, "rd": 60.0, "volatility": 0.06})


def test_a_lost_game_gives_its_biggest_drop_as_a_turning_point(client):
    player = _player(client)
    assert client.get("/api/sparring/positions").json() == {"positions": [], "due": 0}
    hold = _reviewed(client, player, ["f2f3", "e7e5", "g2g4", "d8h4"], "0-1")  # g4?? from a level position
    win = _reviewed(client, player, ["c3c8", "d8c8"], "0-1", start_fen=QUEEN_UP)  # Qc8?? from a won one
    points = {p["game_id"]: p for p in client.get("/api/sparring/positions").json()["positions"]}
    assert set(points) == {hold, win}
    for game_id, ply, goal in ((hold, 3, "hold"), (win, 1, "win")):
        p, m = points[game_id], _report_move(client, game_id, ply)
        assert p["fen"] == m["fen_before"] and p["ply"] == ply and p["played_san"] == m["san"] and p["goal"] == goal
        assert p["id"] == f"{game_id}-{ply}" and player not in json.dumps(p)  # rule 9: no player id on the wire
        assert (p["win_before"] >= 70) if goal == "win" else (35 <= p["win_before"] <= 65)
        assert p["rung"] == 0 and p["due"] and not p["retired"] and p["attempts"] == 0


def test_a_won_game_and_an_already_lost_one_give_no_turning_point(client):
    player = _player(client)
    won = _reviewed(client, player, ["f2f3", "e7e5", "g2g4"], "1-0")  # g4?? from a level position, then Black lost on time
    m = _report_move(client, won, 3)
    assert m["classification"] in MISTAKE_CLASSES and 35 <= m["win_before"] <= 65 and m["win_before"] - m["win_after"] >= 12
    lost = _reviewed(client, player, ["c1c4", "e8e1"], "0-1", start_fen=LOST)
    m = _report_move(client, lost, 1)
    assert m["win_before"] < 35 and m["win_before"] - m["win_after"] >= 12  # a real drop, but nothing was left to save
    assert client.get("/api/sparring/positions").json()["positions"] == []


def test_start_plays_the_point_again_against_a_classic_bot_near_the_players_level(client):
    player = _player(client)
    origin = _reviewed(client, player, ["c3c8", "d8c8"], "0-1", start_fen=QUEEN_UP)
    point_id = f"{origin}-1"
    for rating, maia in ((1600, True), (900, False)):
        _set_rating(client, player, rating)
        r = client.post(f"/api/sparring/positions/{point_id}/start")
        assert r.status_code == 200, r.text
        g = r.json()
        assert g["start_fen"] == QUEEN_UP and g["player_color"] == "white" and g["source"] == "sparring" and g["goal"] == "win"
        assert g["moves"] == [] and g["status"] == "active"  # the player is to move
        bot = get_bot(g["bot"]["id"])
        assert bot.tier in ("beginner", "intermediate", "advanced") and abs(bot.elo - rating) <= 100
        assert (bot.maia is not None) == maia
        assert client.get(f"/api/play/games/{g['id']}").json()["goal"] == "win"
    assert client.post("/api/sparring/positions/nope-3/start").status_code == 404
    mine = dict(client.cookies)
    client.cookies.clear()  # a second browser: a new guest
    assert client.post(f"/api/sparring/positions/{point_id}/start").status_code == 404
    assert client.get("/api/sparring/positions").json()["positions"] == []
    client.cookies.clear()
    client.cookies.update(mine)
    assert client.get("/api/sparring/positions").json()["positions"][0]["id"] == point_id


def test_the_ladder_needs_three_spaced_successes_and_a_failure_starts_it_again(client):
    player = _player(client)
    origin = _reviewed(client, player, ["c3c8", "d8c8"], "0-1", start_fen=QUEEN_UP)
    point_id = f"{origin}-1"
    day = [0]  # days ago of the next finished game; games finish in this order

    def attempt(won: bool) -> dict:
        g = client.post(f"/api/sparring/positions/{point_id}/start").json()
        if won:
            _sql(client, "UPDATE games SET status = 'finished', result = '1-0' WHERE id = ?", (g["id"],))
        else:
            assert client.post(f"/api/play/games/{g['id']}/resign").json()["result"] == "0-1"
        _sql(client, "UPDATE games SET updated_at = datetime('now', ?) WHERE id = ?", (f"-{day[0]} days", g["id"]))
        return client.get("/api/sparring/positions").json()["positions"][0]

    def ladder_after(*spaced: tuple[int, bool]) -> dict:
        _sql(client, "UPDATE games SET status = 'active' WHERE source = 'sparring'")  # forget earlier attempts
        p = {}
        for days_ago, won in spaced:
            day[0] = days_ago
            p = attempt(won)
        return p

    p = ladder_after((30, False))
    assert (p["rung"], p["attempts"], p["due"]) == (0, 1, True)
    p = ladder_after((30, True))
    assert p["rung"] == 1 and p["due"]  # a month on, the next rung is due
    p = ladder_after((30, True), (30, True))
    assert p["rung"] == 1 and p["attempts"] == 2  # a second win the same day does not climb
    p = ladder_after((30, True), (28, True))
    assert p["rung"] == 2
    p = ladder_after((30, True), (28, True), (27, False))
    assert p["rung"] == 0 and p["due"]  # a failure starts the ladder again
    p = ladder_after((30, True), (29, True), (27, True))
    assert p["rung"] == 2  # the third success needs three days after the second
    assert not any(a["key"] == "second-chance" and a["earned"] for a in client.get("/api/awards").json()["awards"])
    p = ladder_after((30, True), (29, True), (26, True), (0, False))
    assert p["rung"] == 3 and p["retired"] and not p["due"] and p["due_at"] is None  # a later loss does not undo it
    assert client.get("/api/sparring/positions").json()["due"] == 0
    a = client.get("/api/awards").json()
    assert any(x["key"] == "second-chance" and x["earned"] for x in a["awards"]) and a["facts"]["sparring_retired"] == 1
    _sql(client, "DELETE FROM reviews WHERE game_id = ?", (origin,))  # the review leaves the window, or a re-review moves the point
    assert client.get("/api/sparring/positions").json()["positions"] == []
    a = client.get("/api/awards").json()
    assert any(x["key"] == "second-chance" and x["earned"] for x in a["awards"]) and a["facts"]["sparring_retired"] == 1


def _finish(client, point_id: str, result: str) -> dict:
    g = client.post(f"/api/sparring/positions/{point_id}/start").json()
    _sql(client, "UPDATE games SET status = 'finished', result = ? WHERE id = ?", (result, g["id"]))
    return next(p for p in client.get("/api/sparring/positions").json()["positions"] if p["id"] == point_id)


def test_a_draw_holds_a_level_position_but_does_not_convert_a_won_one(client):
    player = _player(client)
    hold = _reviewed(client, player, ["f2f3", "e7e5", "g2g4", "d8h4"], "0-1")
    win = _reviewed(client, player, ["c3c8", "d8c8"], "0-1", start_fen=QUEEN_UP)
    p = _finish(client, f"{hold}-3", "1/2-1/2")
    assert (p["goal"], p["rung"], p["attempts"]) == ("hold", 1, 1)
    p = _finish(client, f"{win}-1", "1/2-1/2")
    assert (p["goal"], p["rung"], p["attempts"]) == ("win", 0, 1)


def test_a_black_player_climbs_on_a_black_win(client):
    player = _player(client)
    origin = _reviewed(client, player, ["c6c1", "d1c1"], "1-0", start_fen=BLACK_QUEEN_UP, color="black")
    p = client.get("/api/sparring/positions").json()["positions"][0]
    assert (p["id"], p["player_color"], p["goal"]) == (f"{origin}-1", "black", "win")
    p = _finish(client, p["id"], "0-1")
    assert (p["rung"], p["attempts"]) == (1, 1)


def test_a_turning_point_starts_with_a_fresh_fifty_move_count(client):
    player = _player(client)
    origin = _reviewed(client, player, ["c3c8", "d8c8"], "0-1", start_fen=QUEEN_UP.replace(" 0 30", " 99 30"))
    p = client.get("/api/sparring/positions").json()["positions"][0]
    assert p["fen"] == QUEEN_UP
    r = client.post(f"/api/sparring/positions/{origin}-1/start")
    assert r.status_code == 200, r.text
    assert r.json()["start_fen"] == QUEEN_UP


def test_a_second_chance_has_no_takeback_and_no_hint(client):
    player = _player(client)
    origin = _reviewed(client, player, ["c3c8", "d8c8"], "0-1", start_fen=QUEEN_UP)
    g = client.post(f"/api/sparring/positions/{origin}-1/start").json()
    assert client.post(f"/api/play/games/{g['id']}/move", json={"move": "c3c4"}).status_code == 200
    assert client.post(f"/api/play/games/{g['id']}/takeback").status_code == 409
    assert client.get(f"/api/play/games/{g['id']}/hint").status_code == 409


def test_a_due_date_follows_the_last_counted_success(client):
    player = _player(client)
    origin = _reviewed(client, player, ["c3c8", "d8c8"], "0-1", start_fen=QUEEN_UP)
    g = client.post(f"/api/sparring/positions/{origin}-1/start").json()
    _sql(client, "UPDATE games SET status = 'finished', result = '1-0' WHERE id = ?", (g["id"],))
    p = client.get("/api/sparring/positions").json()["positions"][0]
    assert p["rung"] == 1 and not p["due"] and p["due_at"] > client.portal.call(database.fetch_one, "SELECT datetime('now') AS t")["t"].replace(" ", "T")


def test_sparring_games_stay_out_of_awards_insights_and_turning_points(client):
    player = _player(client)
    origin = _reviewed(client, player, ["c3c8", "d8c8"], "0-1", start_fen=QUEEN_UP)
    facts = client.get("/api/awards").json()["facts"]
    insights = client.get("/api/insights/me").json()["games"]
    g = client.post(f"/api/sparring/positions/{origin}-1/start").json()
    client.post(f"/api/play/games/{g['id']}/move", json={"move": "c3c8"})  # the same blunder again
    assert client.post(f"/api/play/games/{g['id']}/resign").json()["result"] == "0-1"
    job = client.post(f"/api/review/games/{g['id']}", json={"mode": "quick"}).json()
    for _ in range(600):
        status = client.get(f"/api/review/jobs/{job['id']}").json()["status"]
        if status in ("done", "failed"):
            break
        time.sleep(0.1)
    assert status == "done"
    m = _report_move(client, g["id"], 1)
    assert m["classification"] in MISTAKE_CLASSES and m["win_before"] >= 70  # it would be a turning point of its own
    after = client.get("/api/awards").json()["facts"]
    assert (after["games"], after["wins"]) == (facts["games"], facts["wins"])
    assert client.get("/api/insights/me").json()["games"] == insights
    assert [p["game_id"] for p in client.get("/api/sparring/positions").json()["positions"]] == [origin]
    listed = {r["id"]: r for r in client.get("/api/play/games").json()["games"]}
    assert listed[g["id"]]["goal"] == "win" and listed[g["id"]]["source"] == "sparring" and listed[origin]["goal"] is None
