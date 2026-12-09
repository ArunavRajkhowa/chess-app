"""The Ladder: unassisted games against the calibrated bots move a Glicko-2 playing rating, and the
Ladder page reads the rungs, the rival and the monthly seasons from the games."""
from __future__ import annotations

import json

import chess
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.bots.roster import BOTS_BY_ID, LADDER_ELO, LADDER_RD
from backend.bots.specialists import specialist_bots
from backend.puzzles.glicko import Rating, update
from backend.routers.account import _merge_statements
from backend.routers.ladder import RATING_KEY
from backend.storage import games as store
from backend.storage.db import database


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from backend import settings as s
    monkeypatch.setattr(s.settings, "DB_PATH", str(tmp_path / "t.sqlite3"))
    with TestClient(create_app()) as c:
        yield c


def _new(client, bot_id: str = "mei", color: str = "white", **extra) -> dict:
    r = client.post("/api/play/games", json={"bot_id": bot_id, "player_color": color, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def _player(client, game_id: str) -> str:
    return client.portal.call(database.fetch_one, "SELECT player_id FROM games WHERE id = ?", (game_id,))["player_id"]


def _row(client, game_id: str) -> dict:
    return client.portal.call(database.fetch_one, "SELECT rating_before, rating_after, assisted, updated_at FROM games WHERE id = ?", (game_id,))


def _stored_rating(client, player: str) -> dict | None:
    return client.portal.call(database.get_player_value, player, RATING_KEY, None)


def _seed_moves(client, game_id: str, sans: list[str]) -> None:
    """Replaces the game's moves with these, the bot's and the player's alternating from move 1 (the bot is White)."""
    board, moves = chess.Board(), []
    for san in sans:
        mv = board.parse_san(san)
        board.push(mv)
        moves.append({"ply": board.ply(), "san": san, "uci": mv.uci(), "fen": board.fen(),
                      "by": "bot" if board.ply() % 2 else "player", "source": None, "eval_cp": None})
    client.portal.call(database.execute, "UPDATE games SET moves_json = ? WHERE id = ?", (json.dumps(moves), game_id))


MEI = Rating(LADDER_ELO["mei"], LADDER_RD)


def test_ladder_bots_are_the_calibrated_classic_bots():
    assert LADDER_ELO["mei"] == 1383  # data/bot_calibration.json: 9.5 / 20
    # a score of 0 or of every game is only a ceiling or a floor; the coach adapts; specialists are not on the ladder
    for bot_id in ("pip", "max", "luna", "stockfish", "coach"):
        assert bot_id not in LADDER_ELO
    assert not set(LADDER_ELO) & set(specialist_bots())
    assert set(LADDER_ELO) <= set(BOTS_BY_ID)


def test_a_win_by_checkmate_is_rated_against_the_bots_measured_strength(client):
    game = _new(client, color="black")
    assert game["rated"] is True and game["rating_after"] is None
    _seed_moves(client, game["id"], ["f3", "e5", "g4"])
    r = client.post(f"/api/play/games/{game['id']}/move", json={"move": "Qh4#"}).json()["game"]
    assert r["result"] == "0-1" and r["termination"] == "checkmate"
    expected = update(Rating(), MEI, 1.0)
    assert r["rating_before"] == pytest.approx(1200.0) and r["rating_after"] == pytest.approx(expected.rating)
    assert r["rating_after"] - r["rating_before"] == pytest.approx(80.0)  # a new player's first result is capped
    stored = _stored_rating(client, _player(client, game["id"]))
    assert stored == pytest.approx({"rating": expected.rating, "rd": expected.rd, "volatility": expected.volatility})


def test_a_draw_by_repetition_and_a_resignation_move_the_rating(client):
    game = _new(client, color="black")
    _seed_moves(client, game["id"], ["Nf3", "Nf6", "Ng1", "Ng8", "Nf3", "Nf6", "Ng1"])
    drawn = client.post(f"/api/play/games/{game['id']}/move", json={"move": "Ng8"}).json()["game"]
    assert drawn["result"] == "1/2-1/2"
    assert drawn["rating_after"] == pytest.approx(update(Rating(), MEI, 0.5).rating)
    assert drawn["rating_after"] > drawn["rating_before"]  # a draw with a stronger bot gains

    lost = client.post(f"/api/play/games/{_new(client)['id']}/resign").json()
    assert lost["rating_before"] == pytest.approx(drawn["rating_after"])
    assert lost["rating_after"] < lost["rating_before"]
    assert _stored_rating(client, _player(client, lost["id"]))["rating"] == pytest.approx(lost["rating_after"])


def test_a_flagged_game_is_a_rated_loss(client):
    game = _new(client, time_control="5+0")
    flagged = client.post(f"/api/play/games/{game['id']}/flag").json()
    assert flagged["termination"] == "timeout" and flagged["rated"] is True
    assert flagged["rating_after"] < flagged["rating_before"] == pytest.approx(1200.0)


def test_a_game_is_rated_once(client):
    game = _new(client)
    client.post(f"/api/play/games/{game['id']}/resign")
    player = _player(client, game["id"])
    stored = _stored_rating(client, player)
    assert client.post(f"/api/play/games/{game['id']}/resign").status_code == 409
    again = client.get(f"/api/play/games/{game['id']}").json()
    assert again["rating_after"] == pytest.approx(stored["rating"])
    assert _stored_rating(client, player) == stored


def test_hint_or_takeback_makes_a_win_unrated_but_a_loss_still_counts(client):
    hinted = _new(client, color="black")
    assert client.get(f"/api/play/games/{hinted['id']}/hint").status_code == 200
    assert client.get(f"/api/play/games/{hinted['id']}").json()["rated"] is False
    _seed_moves(client, hinted["id"], ["f3", "e5", "g4"])
    won = client.post(f"/api/play/games/{hinted['id']}/move", json={"move": "Qh4#"}).json()["game"]
    assert won["result"] == "0-1" and won["rated"] is False and won["assisted"] is True and won["rating_after"] is None
    assert _row(client, hinted["id"])["rating_before"] is None
    assert _stored_rating(client, _player(client, hinted["id"])) is None

    took = _new(client)
    client.post(f"/api/play/games/{took['id']}/move", json={"move": "e2e4"})
    assert client.post(f"/api/play/games/{took['id']}/takeback").json()["rated"] is False
    lost = client.post(f"/api/play/games/{took['id']}/resign").json()
    assert lost["rated"] is True and lost["assisted"] is True
    assert lost["rating_after"] < lost["rating_before"] == pytest.approx(1200.0)


def test_a_hint_after_the_game_ended_does_not_mark_it(client):
    game = _new(client)
    done = client.post(f"/api/play/games/{game['id']}/resign").json()
    client.portal.call(store.mark_assisted, _player(client, game["id"]), game["id"])  # a hint that waited on the game lock
    again = client.get(f"/api/play/games/{game['id']}").json()
    assert again["rated"] is True and again["assisted"] is False and again["rating_after"] == pytest.approx(done["rating_after"])


def test_an_abandoned_rated_game_is_lost_when_the_next_rated_game_starts(client):
    left = _new(client)
    client.get(f"/api/play/games/{left['id']}/hint")  # help does not save an abandoned game either
    _new(client, "mei", coach_mode=True)  # an unrated game leaves it alone
    assert client.get(f"/api/play/games/{left['id']}").json()["status"] == "active"

    _new(client, "leo")
    lost = client.get(f"/api/play/games/{left['id']}").json()
    assert lost["status"] == "finished" and lost["termination"] == "abandoned" and lost["result"] == "0-1"
    assert lost["rated"] is True and lost["rating_after"] < lost["rating_before"] == pytest.approx(1200.0)
    assert _stored_rating(client, _player(client, left["id"]))["rating"] == pytest.approx(lost["rating_after"])


def test_sign_in_keeps_one_rating_series(client):
    guest_game = _new(client)
    client.post(f"/api/play/games/{guest_game['id']}/resign")
    guest = _player(client, guest_game["id"])
    owner = "a" * 32
    client.portal.call(database.set_player_value, owner, RATING_KEY, {"rating": 1600.0, "rd": 80.0, "volatility": 0.06})
    client.portal.call(database.transaction, _merge_statements(guest, owner))
    row = _row(client, guest_game["id"])
    assert (row["rating_before"], row["rating_after"]) == (None, None)  # the account's rating wins: the guest's games are unrated history
    assert _stored_rating(client, owner)["rating"] == pytest.approx(1600.0)

    # an account without a Ladder rating takes the guest's rating and its history
    other = _new(client)
    rated = client.post(f"/api/play/games/{other['id']}/resign").json()
    client.portal.call(database.transaction, _merge_statements(_player(client, other["id"]), "b" * 32))
    assert _row(client, other["id"])["rating_after"] == pytest.approx(rated["rating_after"])
    assert _stored_rating(client, "b" * 32)["rating"] == pytest.approx(rated["rating_after"])


@pytest.mark.parametrize("bot_id, extra", [
    ("pip", {}),  # scored 0 in calibration: no measured strength
    ("opening-caro-kann-1000", {}),  # a specialist
    ("mei", {"fen": "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3"}),
    ("mei", {"coach_mode": True}),
])
def test_unrated_games(client, bot_id, extra):
    game = _new(client, bot_id, **extra)
    assert game["rated"] is False
    done = client.post(f"/api/play/games/{game['id']}/resign").json()
    assert done["rating_before"] is None and done["rating_after"] is None
    assert _stored_rating(client, _player(client, game["id"])) is None


def test_ladder_page_for_a_new_player_has_no_rating(client):
    body = client.get("/api/ladder").json()
    assert body["rating"] is None and body["history"] == []
    assert [r["bot"]["id"] for r in body["rungs"]] == sorted(LADDER_ELO, key=LADDER_ELO.get)
    assert all(r["wins"] == r["draws"] == r["losses"] == 0 for r in body["rungs"])
    assert body["rival"]["bot"]["id"] == min((b for b, e in LADDER_ELO.items() if e >= 1200), key=LADDER_ELO.get)
    assert body["season"]["games"] == 0 and body["season"]["peak"] is None and body["past_seasons"] == []


def test_ladder_page_counts_rungs_rival_and_seasons(client):
    win = _new(client, color="black")
    _seed_moves(client, win["id"], ["f3", "e5", "g4"])
    won = client.post(f"/api/play/games/{win['id']}/move", json={"move": "Qh4#"}).json()["game"]
    lost = client.post(f"/api/play/games/{_new(client, 'leo')['id']}/resign").json()
    client.post(f"/api/play/games/{_new(client, 'mei', coach_mode=True)['id']}/resign")  # unrated, still head-to-head
    client.portal.call(database.execute, "UPDATE games SET updated_at = datetime('now', '-40 days') WHERE id = ?", (win["id"],))

    body = client.get("/api/ladder").json()
    assert body["rating"]["rating"] == pytest.approx(lost["rating_after"])
    assert body["rating"]["provisional"] is True  # two games: the deviation is still over 110
    assert [h["rating"] for h in body["history"]] == pytest.approx([won["rating_after"], lost["rating_after"]])
    rungs = {r["bot"]["id"]: r for r in body["rungs"]}
    assert (rungs["mei"]["wins"], rungs["mei"]["draws"], rungs["mei"]["losses"]) == (1, 0, 1)
    assert (rungs["leo"]["wins"], rungs["leo"]["losses"]) == (0, 1)
    rating = body["rating"]["rating"]
    unbeaten = [b for b, e in LADDER_ELO.items() if b != "mei" and e >= rating]
    assert body["rival"]["bot"]["id"] == min(unbeaten, key=LADDER_ELO.get)
    assert body["season"]["games"] == 1 and body["season"]["wins"] == 0
    assert body["season"]["peak"] == pytest.approx(lost["rating_after"]) and body["season"]["best_upset"] is None
    (past,) = body["past_seasons"]
    assert past["games"] == 1 and past["wins"] == 1 and past["month"] < body["season"]["month"]
    assert past["best_upset"]["bot_id"] == "mei" and past["best_upset"]["gap"] == pytest.approx(LADDER_ELO["mei"] - 1200.0)


def test_a_win_from_a_set_position_does_not_beat_the_rival(client):
    rival = client.get("/api/ladder").json()["rival"]["bot"]["id"]
    game = _new(client, rival, fen="6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1")
    won = client.post(f"/api/play/games/{game['id']}/move", json={"move": "Ra8#"}).json()["game"]
    assert won["result"] == "1-0"
    body = client.get("/api/ladder").json()
    assert body["rival"]["bot"]["id"] == rival and body["rival"]["wins"] == 0


def test_beating_weak_bots_pays_almost_nothing():
    """Measured on glicko.update: a settled 1400 player gains 4.2 for beating Sam, 16.7 for beating Mei, loses 18.3 to Mei."""
    settled = Rating(1400.0, 80.0)
    step = {(b, s): update(settled, Rating(LADDER_ELO[b], LADDER_RD), s).rating - 1400.0 for b in ("sam", "mei") for s in (0.0, 1.0)}
    assert step[("sam", 1.0)] < 5
    assert step[("mei", 1.0)] == pytest.approx(16.7, abs=0.1)
    assert step[("mei", 0.0)] == pytest.approx(-18.3, abs=0.1)
