"""Odds gauntlet: six rungs against Viktor from positions with less of his material. A rung opens when
the one below is beaten by a finished, unassisted win; the games stay off the Ladder and out of the
reviewed-game features."""
from __future__ import annotations

import json
import time

import chess
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.bots.roster import get_bot
from backend.odds import ODDS_RUNGS, removed
from backend.storage import games as store
from backend.storage.db import database

QUEEN_FEN = ODDS_RUNGS[0].fen


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from backend import settings as s
    monkeypatch.setattr(s.settings, "DB_PATH", str(tmp_path / "t.sqlite3"))
    with TestClient(create_app()) as c:
        yield c


def _rungs(client) -> dict[str, dict]:
    r = client.get("/api/odds")
    assert r.status_code == 200, r.text
    return {x["key"]: x for x in r.json()["rungs"]}


def _start(client, key: str) -> dict:
    r = client.post(f"/api/odds/{key}/start")
    assert r.status_code == 200, r.text
    return r.json()


def _finish(client, game_id: str, result: str) -> None:
    client.portal.call(database.execute, "UPDATE games SET status = 'finished', result = ? WHERE id = ?", (result, game_id))


def _player(client, game_id: str) -> str:
    return client.portal.call(database.fetch_one, "SELECT player_id FROM games WHERE id = ?", (game_id,))["player_id"]


def _beat(client, keys: list[str]) -> None:
    for key in keys:
        _finish(client, _start(client, key)["id"], "1-0")


def test_every_rung_is_a_legal_start_and_removes_only_the_named_material():
    assert len({r.key for r in ODDS_RUNGS}) == len(ODDS_RUNGS) == 6
    assert ODDS_RUNGS[-1].fen is None and all(r.fen for r in ODDS_RUNGS[:-1])
    for r in ODDS_RUNGS:
        get_bot(r.bot_id)
        if r.fen is None:
            continue
        board = chess.Board(r.fen)
        assert board.is_valid(), (r.key, board.status())
        assert board.turn == chess.WHITE and board.fen() == r.fen
        start = chess.Board()
        for pt in chess.PIECE_TYPES:
            assert len(board.pieces(pt, chess.WHITE)) == len(start.pieces(pt, chess.WHITE))  # White keeps everything
            missing = len(start.pieces(pt, chess.BLACK)) - len(board.pieces(pt, chess.BLACK))
            assert missing == removed(r).count(chess.piece_symbol(pt).upper())
    assert [removed(r) for r in ODDS_RUNGS] == [["Q"], ["R"], ["N", "N"], ["N"], ["P"], []]


def test_a_new_player_sees_only_queen_odds_open(client):
    rungs = _rungs(client)
    assert list(rungs) == [r.key for r in ODDS_RUNGS]
    assert [k for k, r in rungs.items() if r["open"]] == ["queen"]
    assert all(r["beaten_at"] is None for r in rungs.values())  # absence is null, not false or 0
    assert rungs["queen"]["bot"]["id"] == "viktor" and rungs["queen"]["greeting"] and rungs["even"]["fen"] is None


def test_a_locked_rung_and_an_unknown_rung_are_refused(client):
    r = client.post("/api/odds/rook/start")
    assert r.status_code == 409 and "'queen'" in r.json()["detail"]
    r = client.post("/api/odds/bishop/start")
    assert r.status_code == 404 and "'bishop'" in r.json()["detail"]


def test_queen_odds_starts_a_white_game_from_the_rung_fen_that_is_never_rated(client):
    g = _start(client, "queen")
    assert g["start_fen"] == QUEEN_FEN and g["source"] == "odds" and g["player_color"] == "white"
    assert g["rated"] is False and g["opening"] is None and g["bot"]["id"] == "viktor" and g["goal"] is None
    assert g["moves"] == [] and g["turn"] == "w"
    assert _player(client, g["id"]) not in json.dumps(g)  # rule 9: no player id on the wire


def test_the_bot_plays_no_book_move_in_an_odds_game(client):
    g = _start(client, "queen")
    r = client.post(f"/api/play/games/{g['id']}/move", json={"move": "e2e4"})
    assert r.status_code == 200, r.text
    bot_move = r.json()["bot_move"]
    assert bot_move is not None and bot_move["source"] != "book"
    assert r.json()["game"]["opening"] is None


def test_a_win_beats_the_rung_and_opens_the_next(client):
    g = _start(client, "queen")
    _finish(client, g["id"], "1-0")
    rungs = _rungs(client)
    assert rungs["queen"]["beaten_at"] and rungs["rook"]["open"] and not rungs["two-knights"]["open"]
    assert rungs["rook"]["beaten_at"] is None
    assert _start(client, "rook")["start_fen"] == ODDS_RUNGS[1].fen


def test_an_assisted_win_or_a_loss_does_not_beat_the_rung(client):
    g = _start(client, "queen")
    assert client.get(f"/api/play/games/{g['id']}/hint").status_code == 200
    _finish(client, g["id"], "1-0")
    lost = _start(client, "queen")
    _finish(client, lost["id"], "0-1")
    drawn = _start(client, "queen")
    _finish(client, drawn["id"], "1/2-1/2")
    unfinished = _start(client, "queen")
    client.portal.call(database.execute, "UPDATE games SET result = '1-0' WHERE id = ?", (unfinished["id"],))
    rungs = _rungs(client)
    assert rungs["queen"]["beaten_at"] is None and not rungs["rook"]["open"]
    assert client.post("/api/odds/rook/start").status_code == 409
    # a takeback marks the game assisted as well
    t = _start(client, "queen")
    client.post(f"/api/play/games/{t['id']}/move", json={"move": "e2e4"})
    assert client.post(f"/api/play/games/{t['id']}/takeback").json()["assisted"] is True
    _finish(client, t["id"], "1-0")
    assert _rungs(client)["queen"]["beaten_at"] is None


def test_the_even_rung_keeps_the_opening_book_and_stays_off_the_ladder(client):
    before = client.get("/api/ladder").json()
    _beat(client, ["queen", "rook", "two-knights", "knight", "pawn"])
    assert _rungs(client)["even"]["open"]
    g = _start(client, "even")
    assert g["start_fen"] is None and g["rated"] is False and g["source"] == "odds"
    r = client.post(f"/api/play/games/{g['id']}/move", json={"move": "e2e4"}).json()
    assert r["game"]["opening"] is not None and r["game"]["rated"] is False
    _finish(client, g["id"], "0-1")
    assert _rungs(client)["even"]["beaten_at"] is None
    after = client.get("/api/ladder").json()
    assert after == before and after["rating"] is None
    assert client.portal.call(database.fetch_one, "SELECT rating_after FROM games WHERE id = ?", (g["id"],))["rating_after"] is None


def test_odds_awards_and_counts(client):
    _beat(client, ["queen"])
    a = client.get("/api/awards").json()
    earned = {x["key"]: x["earned"] for x in a["awards"]}
    assert earned["odds-queen"] and not earned["odds-knight"] and not earned["odds-even"]
    assert a["facts"]["odds_beaten"] == ["queen"]
    assert a["facts"]["games"] == 0 and a["facts"]["wins"] == 0 and not earned["first-win"]  # bot-game counts stay bot games


def test_a_reviewed_odds_game_stays_out_of_insights_second_chances_and_capsules(client):
    _beat(client, [r.key for r in ODDS_RUNGS[:-1]])
    g = _start(client, "even")
    player = _player(client, g["id"])
    board, moves = chess.Board(), []
    for san in ["f3", "e5", "g4", "Qh4#"]:  # g4?? from a level position
        mv = board.parse_san(san)
        board.push(mv)
        moves.append({"ply": board.ply(), "san": san, "uci": mv.uci(), "fen": board.fen(),
                      "by": "player" if board.ply() % 2 else "bot", "source": None, "eval_cp": None})
    client.portal.call(database.execute, "UPDATE games SET moves_json = ?, status = 'finished', result = '0-1' WHERE id = ?",
                       (json.dumps(moves), g["id"]))
    job = client.post(f"/api/review/games/{g['id']}", json={"mode": "quick"}).json()
    for _ in range(600):
        j = client.get(f"/api/review/jobs/{job['id']}").json()
        if j["status"] == "done":
            break
        assert j["status"] != "failed", j
        time.sleep(0.1)
    else:
        raise AssertionError("review did not finish")
    rep = client.get(f"/api/review/games/{g['id']}").json()["report"]
    assert any(m["classification"] in ("blunder", "mistake") for m in rep["moves"])  # a real drop, so the filters matter
    assert client.get("/api/sparring/positions").json() == {"positions": [], "due": 0}
    assert client.get("/api/capsules").json()["total"] == 0
    assert client.get("/api/insights/me").json()["games"] == 0
    assert client.portal.call(store.list_games, player)  # the game itself is the player's, in their history


def test_other_players_progress_is_invisible(client):
    _beat(client, ["queen"])
    mine = dict(client.cookies)
    client.cookies.clear()  # a second browser: a new guest
    rungs = _rungs(client)
    assert rungs["queen"]["beaten_at"] is None and not rungs["rook"]["open"]
    assert client.post("/api/odds/rook/start").status_code == 409
    client.cookies.clear()
    client.cookies.update(mine)
    assert _rungs(client)["rook"]["open"]
