"""Contrast pairs ("Does it work?"): the generator's edits and engine check, the loader that replays
every pair, the board-fact reasons, and the API that judges the answer on the server."""
from __future__ import annotations

import json
import logging

import chess
import pytest
from fastapi.testclient import TestClient

from backend.puzzles import contrast
from backend.puzzles.contrast import load_pairs, why_different

REAL = "4k3/p2p4/8/4n3/8/8/P7/4R1K1 w - - 0 1"
TWIN = "4k3/p7/3p4/4n3/8/8/P7/4R1K1 w - - 0 1"  # the pawn pushed d7-d6 now defends e5
# measured with check_pair at depth 18 (Stockfish 16)
FIXTURE = {"id": "contrast:p1", "puzzle_id": "p1", "fen": REAL, "twin_fen": TWIN, "last_move": "c6e5", "move": "e1e5",
           "edit": {"from": "d7", "to": "d6"}, "real_win": 90.4, "twin_win": 13.3, "twin_best": "e1b1",
           "twin_line": ["d6e5", "g1f1", "e8e7", "f1e2", "e7d6", "e2e3"], "rating": 900, "themes": ["hangingPiece"], "depth": 18}


def _write(path, rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


@pytest.fixture()
def pairs_file(tmp_path, monkeypatch):
    path = tmp_path / "pairs.jsonl"
    _write(path, [FIXTURE])
    monkeypatch.setattr(contrast, "PAIRS_PATH", path)
    load_pairs.cache_clear()
    yield path
    load_pairs.cache_clear()


def test_loader_replays_pairs_and_drops_broken_ones(pairs_file, caplog):
    illegal = {**FIXTURE, "id": "contrast:illegal", "twin_fen": "4k3/p7/3p4/4n3/8/8/P7/3R2K1 w - - 0 1", "edit": {"from": "d7", "to": "d6"}}
    two_pieces = {**FIXTURE, "id": "contrast:two", "twin_fen": "4k3/8/p2p4/4n3/8/8/P7/4R1K1 w - - 0 1", "edit": {"from": "d7", "to": "d6"}}
    bad_line = {**FIXTURE, "id": "contrast:line", "twin_line": ["d6e5", "e8e7"]}
    _write(pairs_file, [FIXTURE, illegal, two_pieces, bad_line])
    with caplog.at_level(logging.WARNING, logger="chess.contrast"):
        pairs = load_pairs()
    assert list(pairs) == ["contrast:p1"]
    dropped = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(dropped) == 3
    for pid in ("contrast:illegal", "contrast:two", "contrast:line"):
        assert any(pid in m and "pairs.jsonl" in m for m in dropped), pid


def test_loader_drops_a_twin_on_the_path_of_the_last_move(pairs_file, caplog):
    # the rook came h3-h8; the twin's pawn on h6 stands on that path, so the stated game cannot reach the twin
    path = {**FIXTURE, "id": "contrast:path", "fen": "4k2r/p2p4/8/4n3/8/8/P7/4R1K1 w - - 0 1", "twin_fen": "4k2r/3p4/7p/4n3/8/8/P7/4R1K1 w - - 0 1",
            "last_move": "h3h8", "edit": {"from": "a7", "to": "h6"}, "twin_line": []}
    castled = {**FIXTURE, "id": "contrast:castled", "fen": "2kr4/p2p4/8/4n3/8/8/P7/4R1K1 w - - 0 1",
               "twin_fen": "2kr4/p7/3p4/4n3/8/8/P7/4R1K1 w - - 0 1", "last_move": "e8c8", "twin_line": []}  # the rook on d8 is the castling rook
    _write(pairs_file, [path, castled])
    with caplog.at_level(logging.WARNING, logger="chess.contrast"):
        pairs = load_pairs()
    assert list(pairs) == ["contrast:castled"]
    assert any("contrast:path" in r.getMessage() and "h6" in r.getMessage() for r in caplog.records)


def _reasons(real: str, twin: str, key: str, frm: str, to: str, line: list[str], best: str) -> list[str]:
    return why_different(chess.Board(real), chess.Board(twin), chess.Move.from_uci(key), chess.parse_square(frm), chess.parse_square(to),
                         [chess.Move.from_uci(u) for u in line], chess.Move.from_uci(best))


def test_why_different_names_the_board_fact(pairs_file):
    pair = load_pairs()["contrast:p1"]
    assert pair.reasons[0] == "The pawn on d6 now defends e5."
    assert pair.reasons[1:] == ["After Rxe5+, dxe5 takes the rook on e5 for free.", "Better was Rb1."]
    assert pair.line_san[0] == "dxe5" and pair.best_san == "Rb1"
    # every move named is the key move, a move of the stored line, or the stored best move
    named = {"Rxe5+", "Rb1", *pair.line_san}
    sans = [t for r in pair.reasons[1:] for t in r.rstrip(".").replace(",", "").split() if len(t) > 2 and chess.SAN_REGEX.match(t)]
    assert sans and set(sans) <= named
    # the own knight that supported Qh7+ steps away
    own = _reasons("6k1/5pp1/8/6N1/8/3Q4/8/6K1 w - - 0 1", "6k1/5pp1/8/8/4N3/3Q4/8/6K1 w - - 0 1", "d3h7", "g5", "e4", ["g8h7"], "g1g2")
    assert own[0] == "Your knight no longer supports h7: it stands on e4."
    assert own[1] == "After Qh7+, Kxh7 takes the queen on h7 for free."
    king = _reasons(REAL, "5k2/p2p4/8/4n3/8/8/P7/4R1K1 w - - 0 1", "e1e5", "e8", "f8", ["d7d6"], "e1b1")
    assert king[0] == "The king stands on f8, not e8."


def test_edits_keep_material_and_the_key_move():
    from scripts.generate_contrast_pairs import edits
    real, key, last = chess.Board(REAL), chess.Move.from_uci("e1e5"), chess.Move.from_uci("c6e5")
    twins = edits(real, key, last)
    assert any(t.fen() == TWIN for t, _ in twins)
    material = sorted(p.symbol() for p in real.piece_map().values())
    for twin, mv in twins:
        assert twin.is_valid() and key in twin.legal_moves
        assert sorted(p.symbol() for p in twin.piece_map().values()) == material
        untouched = {key.from_square, key.to_square, last.from_square, last.to_square}
        assert not {mv.from_square, mv.to_square} & untouched
        for sq in untouched:
            assert twin.piece_at(sq) == real.piece_at(sq)
    # the rook came g2-g7: no twin puts a piece on its path (contrast:lichess:008lc once had a knight on g6)
    real, key, last = chess.Board("7k/pb1qn1rn/1p2R2Q/2p2p2/2Pp4/3B4/PP3P1P/4RK2 w - - 2 28"), chess.Move.from_uci("h6g7"), chess.Move.from_uci("g2g7")
    twins = edits(real, key, last)
    assert twins and not any(t.occupied & chess.between(last.from_square, last.to_square) for t, _ in twins)


def test_check_pair_accepts_a_clean_pair_and_rejects_a_drawn_twin(event_loop):
    from backend.engine.pool import EnginePool
    from scripts.generate_contrast_pairs import check_pair

    async def run():
        pool = EnginePool()
        await pool.start()
        try:
            key = chess.Move.from_uci("e1e5")
            clean = await check_pair(pool, chess.Board(REAL), chess.Board(TWIN), key, 12)
            drawn = await check_pair(pool, chess.Board("4k3/3p4/8/4n3/8/8/8/4R1K1 w - - 0 1"), chess.Board("4k3/8/3p4/4n3/8/8/8/4R1K1 w - - 0 1"), key, 12)
            return clean, drawn
        finally:
            await pool.stop()

    clean, drawn = event_loop.run_until_complete(run())
    assert clean is not None and clean["twin_best"] == "e1b1" and clean["twin_line"][0] == "d6e5"
    assert drawn is None  # both lines are a draw: the key move is no mistake there


def test_every_shipped_pair_loads():
    load_pairs.cache_clear()
    try:
        lines = [x for x in contrast.PAIRS_PATH.read_text(encoding="utf-8").splitlines() if x.strip()]
        assert lines and len(load_pairs()) == len(lines)
    finally:
        load_pairs.cache_clear()


@pytest.fixture()
def client(tmp_path, monkeypatch, pairs_file):
    from backend import settings as s
    from backend.puzzles import store
    monkeypatch.setattr(s.settings, "DB_PATH", str(tmp_path / "t.sqlite3"))
    pdir = tmp_path / "puzzles"
    pdir.mkdir()
    # the source puzzle is in the library too, so a contrast answer could only reach it through its id
    source = {"id": "p1", "fen": "4k3/p2p4/2n5/8/8/8/P7/4R1K1 b - - 0 1", "moves": ["c6e5", "e1e5"], "rating": 900, "rd": 80, "themes": ["hangingPiece"]}
    (pdir / "fixture.jsonl").write_text(json.dumps(source) + "\n")
    monkeypatch.setattr(store, "PUZZLES_DIR", pdir)
    store.load_library.cache_clear()
    assert list(store.load_library().by_id) == ["p1"]  # the fixture puzzle must load, or the library is silently empty
    from backend.app import create_app
    with TestClient(create_app()) as c:
        yield c
    store.load_library.cache_clear()


async def _await(coro):
    return await coro


def _run(client, coro):
    """On the app's own loop: the store's lock must only ever be taken there."""
    return client.portal.call(_await, coro)


def test_answer_is_judged_on_the_server(client):
    from backend.storage.db import database
    nxt = client.get("/api/contrast/next").json()
    assert "p1" not in nxt["id"]  # the library id would give the side away: its puzzle replays to the real fen
    url = f"/api/contrast/{nxt['id']}/answer"
    assert nxt["fen"] in {REAL, TWIN} and nxt["san"] == "Rxe5"  # no check mark: it would differ between the sides
    assert nxt["solver_color"] == "white" and nxt["themes"] == ["Hanging piece"] and "side" not in nxt
    real = client.post(url, json={"fen": REAL, "play": True, "seconds": 3}).json()
    assert real["correct"] is True and real["side"] == "works"
    assert real["edit"] == {"from": "d7", "to": "d6"} and real["reasons"][0] == "The pawn on d6 now defends e5."
    twin = client.post(url, json={"fen": TWIN, "play": True}).json()
    assert twin["correct"] is False and twin["side"] == "fails"
    held = client.post(url, json={"fen": TWIN, "play": False}).json()
    assert held["correct"] is True
    other = client.post(url, json={"fen": chess.STARTING_FEN, "play": True})
    assert other.status_code == 422 and chess.STARTING_FEN in other.json()["detail"]
    assert client.post("/api/contrast/contrast:nope/answer", json={"fen": REAL, "play": True}).status_code == 404
    rows = _run(client, database.fetch_all("SELECT puzzle_id, mode, solved FROM puzzle_attempts ORDER BY id"))
    assert [(r["puzzle_id"], r["mode"], r["solved"]) for r in rows] == [
        ("contrast:p1:works", "contrast", 1), ("contrast:p1:fails", "contrast", 0), ("contrast:p1:fails", "contrast", 1)]


def test_contrast_answers_stay_out_of_puzzle_views(client):
    from backend.insights.strengths import puzzle_strengths
    from backend.puzzles.store import load_library
    from backend.routers.plans import _records
    from backend.storage.db import database
    url = f"/api/contrast/{client.get('/api/contrast/next').json()['id']}/answer"
    for _ in range(3):
        client.post(url, json={"fen": REAL, "play": True})
        client.post(url, json={"fen": TWIN, "play": True})  # a miss
    player = _run(client, database.fetch_one("SELECT player_id FROM puzzle_attempts"))["player_id"]
    assert client.get("/api/puzzles/review").json()["due"] == 0
    assert client.get("/api/puzzles/stats/me").json()["attempts"] == 0
    assert _run(client, puzzle_strengths(player)) == []
    assert not _run(client, _records(player))["solved_puzzle_ids"] & set(load_library().by_id)


def test_contrast_stats_are_null_before_any_answer_then_count(client):
    assert client.get("/api/contrast/stats").json() == {"works": None, "fails": None}
    client.post(f"/api/contrast/{client.get('/api/contrast/next').json()['id']}/answer", json={"fen": REAL, "play": True})
    assert client.get("/api/contrast/stats").json() == {"works": {"shown": 1, "played": 1}, "fails": None}


def test_contrast_answers_do_not_push_rated_puzzles_out_of_the_recent_window(client):
    from backend.routers.puzzles import _recent_ids
    from backend.storage.db import database
    client.post(f"/api/contrast/{client.get('/api/contrast/next').json()['id']}/answer", json={"fen": REAL, "play": True})
    player = _run(client, database.fetch_one("SELECT player_id FROM puzzle_attempts"))["player_id"]
    insert = "INSERT INTO puzzle_attempts(player_id, puzzle_id, solved, seconds, rating_before, rating_after, mode) VALUES(?,?,?,?,?,?,?)"
    _run(client, database.execute(insert, (player, "p1", 1, 5, 1500, 1510, "rated")))
    for _ in range(300):  # more contrast answers than the window holds
        _run(client, database.execute(insert, (player, "contrast:p1:works", 1, 2, 1510, 1510, "contrast")))
    assert "p1" in _run(client, _recent_ids(player))
