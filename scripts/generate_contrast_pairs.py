"""Builds contrast pairs ("Does it work?") from the puzzle library. A pair is a library puzzle's
position, where its first solver move (a capture or a check) wins, and a twin: the same position
with one piece moved one step, where the same move does not win. Every pair is checked by the
engine at two depths; --audit re-checks shipped pairs deeper and prints the false-pair rate.
Usage: python -m scripts.generate_contrast_pairs --limit 600
       python -m scripts.generate_contrast_pairs --audit 100"""
from __future__ import annotations

import argparse
import asyncio
import collections
import json
import random
import time
from pathlib import Path

import chess

from backend.engine.pool import EnginePool
from backend.engine.score import win_percent_from_score
from backend.puzzles.contrast import PAIRS_PATH
from backend.puzzles.store import CONTEXT_THEMES, Puzzle, load_library
from backend.review import classify as C

SOURCE_DEPTH = 14
CHECK_DEPTHS = (12, 18)
AUDIT_DEPTH = 24
LINE_PLIES = 6
OWN_MAX_SHARE = 0.2  # own-piece edits make the answer easy: at most this share of the pairs
DEFENDER, KING, OWN = "defender", "king", "own"


def edit_kind(twin: chess.Board, to: chess.Square) -> str:
    piece = twin.piece_at(to)
    if piece is None:
        raise ValueError(f"no piece on edit square {chess.square_name(to)} in {twin.fen()}")
    if piece.color == twin.turn:
        return OWN
    return KING if piece.piece_type == chess.KING else DEFENDER


def edits(board: chess.Board, key: chess.Move, last_move: chess.Move) -> list[tuple[chess.Board, chess.Move]]:
    """Every twin of `board`: one piece moved one quiet step, next to the key move's target or the
    defending king, with the key move still legal. Defender edits first, then king, then own."""
    fixed = {key.from_square, key.to_square, last_move.from_square, last_move.to_square,
             *chess.SquareSet(chess.between(last_move.from_square, last_move.to_square))}
    king = board.king(not board.turn)
    near = {sq for sq in chess.SQUARES if chess.square_distance(sq, key.to_square) <= 1
            or (king is not None and chess.square_distance(sq, king) <= 1)}
    out: list[tuple[chess.Board, chess.Move]] = []
    for sq, piece in board.piece_map().items():
        if sq in fixed:
            continue
        mover = board.copy(stack=False)
        mover.turn = piece.color
        mover.ep_square = None
        for mv in mover.generate_pseudo_legal_moves(from_mask=chess.BB_SQUARES[sq]):
            if mv.to_square in fixed or mover.piece_at(mv.to_square) or mv.promotion or mover.is_castling(mv):
                continue
            if mv.from_square not in near and mv.to_square not in near:
                continue
            twin = board.copy(stack=False)
            twin.remove_piece_at(sq)
            twin.set_piece_at(mv.to_square, piece)
            twin.castling_rights = twin.clean_castling_rights()
            twin.ep_square = None
            if twin.is_valid() and key in twin.legal_moves and twin.is_check() == board.is_check():
                out.append((twin, mv))
    order = {DEFENDER: 0, KING: 1, OWN: 2}
    out.sort(key=lambda t: order[edit_kind(t[0], t[1].to_square)])
    return out


async def _win_after(pool: EnginePool, board: chess.Board, move: chess.Move | None, depth: int, slot: str):
    """The solver's win% after `move` (or in `board` itself), with the engine's best move and line."""
    solver = board.turn
    b = board.copy(stack=False)
    if move is not None:
        b.push(move)
    if b.is_checkmate():
        return 100.0, None, []
    if b.is_game_over():
        return 50.0, None, []
    info = (await pool.analyse(b, depth=depth, multipv=1, slot=slot))[0]
    pv = info.get("pv") or []
    return win_percent_from_score(info["score"], solver), (pv[0] if pv else None), pv


async def check_pair(pool: EnginePool, real: chess.Board, twin: chess.Board, key: chess.Move, depth: int,
                     slot: str = "analysis") -> dict | None:
    """The pair holds at `depth`: the key move wins in the real position (a miss to skip it), and
    in the twin it leaves the solver at most level while a better move gains a clear margin (a
    mistake by the review ladder). Returns the numbers, or None."""
    twin_win, _, twin_line = await _win_after(pool, twin, key, depth, slot)
    if twin_win > C.MISS_MIN_WIN_AFTER:
        return None
    best_win, best, _ = await _win_after(pool, twin, None, depth, slot)
    if best is None or best == key or best_win - twin_win < C.INACCURACY_MAX_DROP:
        return None
    real_win, _, _ = await _win_after(pool, real, key, depth, slot)
    if real_win < C.MISS_MIN_BEST_WIN:
        return None
    return {"real_win": round(real_win, 1), "twin_win": round(twin_win, 1), "twin_best": best.uci(),
            "twin_line": [m.uci() for m in twin_line[:LINE_PLIES]]}


def source_of(p: Puzzle) -> tuple[chess.Board, chess.Move, chess.Move, list[str]] | None:
    """The real position, the opponent's last move, the key move and the motif themes, or None
    when the puzzle has no motif or its key move is neither a capture nor a check."""
    motifs = [t for t in p.themes if t not in CONTEXT_THEMES]
    board = chess.Board(p.fen)
    last = chess.Move.from_uci(p.moves[0])
    board.push(last)
    board = chess.Board(board.fen())
    key = chess.Move.from_uci(p.moves[1])
    if not motifs or not (board.is_capture(key) or board.gives_check(key)):
        return None
    return board, last, key, motifs


async def pair_for(pool: EnginePool, p: Puzzle, slot: str, kinds: collections.Counter) -> dict | None:
    src = source_of(p)
    if src is None:
        return None
    real, last, key, motifs = src
    real_win, _, _ = await _win_after(pool, real, key, SOURCE_DEPTH, slot)
    if real_win < C.MISS_MIN_BEST_WIN:
        return None
    for twin, mv in edits(real, key, last):
        kind = edit_kind(twin, mv.to_square)
        if kind == OWN and kinds[OWN] + 1 > OWN_MAX_SHARE * (sum(kinds.values()) + 1):
            continue
        if await check_pair(pool, real, twin, key, CHECK_DEPTHS[0], slot) is None:
            continue
        deep = await check_pair(pool, real, twin, key, CHECK_DEPTHS[1], slot)
        if deep is None:
            continue
        kinds[kind] += 1
        return {"id": f"contrast:{p.id}", "puzzle_id": p.id, "fen": real.fen(), "twin_fen": twin.fen(),
                "last_move": last.uci(), "move": key.uci(),
                "edit": {"from": chess.square_name(mv.from_square), "to": chess.square_name(mv.to_square)},
                **deep, "rating": p.rating, "themes": motifs, "depth": CHECK_DEPTHS[1]}
    return None


def _read(out: Path) -> list[dict]:
    return [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]


def _mix(rows: list[dict]) -> collections.Counter:
    return collections.Counter(edit_kind(chess.Board(r["twin_fen"]), chess.parse_square(r["edit"]["to"])) for r in rows)


async def generate(out: Path, limit: int, seed: int) -> None:
    sources = list(load_library().all)
    random.Random(seed).shuffle(sources)
    queue = sources[:limit]
    rows: list[dict] = []
    kinds: collections.Counter = collections.Counter()
    done = 0
    start = time.monotonic()
    pool = EnginePool()
    await pool.start()
    out.parent.mkdir(parents=True, exist_ok=True)

    async def worker(slot: str) -> None:
        nonlocal done
        while queue:
            p = queue.pop()
            row = await pair_for(pool, p, slot, kinds)
            done += 1
            if row:
                rows.append(row)
                with out.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row) + "\n")
            if done % 20 == 0:
                print(f"{done}/{limit} sources, {len(rows)} pairs, {time.monotonic() - start:.0f} s, mix {dict(kinds)}", flush=True)

    out.write_text("", encoding="utf-8")
    try:
        await asyncio.gather(*(worker(slot) for slot in {id(s): name for name, s in pool.slots.items()}.values()))
    finally:
        await pool.stop()
    rows.sort(key=lambda r: r["id"])
    out.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    secs = time.monotonic() - start
    print(f"{len(rows)} pairs from {limit} sources (yield {len(rows) / max(1, limit):.0%}) in {secs:.0f} s "
          f"({secs / max(1, limit):.1f} s per source); edits {dict(_mix(rows))}")


async def audit(out: Path, n: int, seed: int, prune: bool = False, depth: int = AUDIT_DEPTH) -> None:
    """Re-checks n random shipped pairs at a deeper search; with prune, every pair, keeping only those that pass."""
    rows = _read(out)
    sample = rows if prune else random.Random(seed).sample(rows, min(n, len(rows)))
    pool = EnginePool()
    await pool.start()
    false: list[str] = []
    try:
        for r in sample:
            ok = await check_pair(pool, chess.Board(r["fen"]), chess.Board(r["twin_fen"]), chess.Move.from_uci(r["move"]), depth)
            if ok is None:
                false.append(r["id"])
                print(f"false pair at depth {depth}: {r['id']}", flush=True)
    finally:
        await pool.stop()
    if prune:
        rows = [r for r in rows if r["id"] not in false]
        out.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    mix = _mix(rows)
    print(f"audit: {len(false)} of {len(sample)} pairs fail at depth {depth} ({len(false) / max(1, len(sample)):.1%}); "
          f"{len(rows)} pairs shipped, edits {dict(mix)} (own {mix[OWN] / max(1, len(rows)):.0%})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(PAIRS_PATH))
    ap.add_argument("--limit", type=int, default=600, help="source puzzles to try")
    ap.add_argument("--audit", type=int, default=0, help="re-check this many shipped pairs at depth 24 instead")
    ap.add_argument("--prune", action="store_true", help="re-check every shipped pair at --depth and keep only those that pass")
    ap.add_argument("--depth", type=int, default=AUDIT_DEPTH, help="search depth for --audit and --prune")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    if a.audit or a.prune:
        asyncio.run(audit(Path(a.out), a.audit, a.seed, prune=a.prune, depth=a.depth))
    else:
        asyncio.run(generate(Path(a.out), a.limit, a.seed))
