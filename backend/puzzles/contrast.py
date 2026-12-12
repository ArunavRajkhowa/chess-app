"""Contrast pairs ("Does it work?"): a library puzzle's position, where its first solver move wins,
and a twin with one piece moved one step, where the same move does not. Built offline by
scripts/generate_contrast_pairs.py into data/contrast/pairs.jsonl (outside data/puzzles/, so the
puzzle library does not load them). Every pair is replayed at load; a broken one is dropped."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from functools import lru_cache

import chess

from ..coach.facts import NAMES
from ..settings import REPO_ROOT
from ..study.reasons import move_reasons

LOGGER = logging.getLogger("chess.contrast")
PAIRS_PATH = REPO_ROOT / "data" / "contrast" / "pairs.jsonl"

# Wire values: which side of a pair was shown. frontend/src/lib/api.ts mirrors them.
WORKS = "works"
FAILS = "fails"


@dataclass
class ContrastPair:
    id: str
    puzzle_id: str
    fen: str
    twin_fen: str
    last_move: str
    move: str
    edit_from: str
    edit_to: str
    real_win: float
    twin_win: float
    twin_best: str
    twin_line: list[str]
    rating: int
    themes: list[str]
    san: str = ""  # the key move without + or #: the same on both sides, so the mark does not give the answer
    reasons: list[str] = field(default_factory=list)
    line_san: list[str] = field(default_factory=list)
    best_san: str = ""

    def side_of(self, fen: str) -> str | None:
        return WORKS if fen == self.fen else FAILS if fen == self.twin_fen else None

    @property
    def solver_color(self) -> str:
        return "white" if self.fen.split(" ")[1] == "w" else "black"


def why_different(real: chess.Board, twin: chess.Board, key: chess.Move, frm: chess.Square, to: chess.Square,
                  line: list[chess.Move], best: chess.Move) -> list[str]:
    """Board facts that separate the twin from the real position, then the engine's answer in the
    twin. Every move named is replayed from the stored line or the stored best move."""
    out: list[str] = []
    piece = twin.piece_at(to)
    target = key.to_square
    name, tsq = NAMES[piece.piece_type], chess.square_name(target)
    now_on, was_on = chess.square_name(to), chess.square_name(frm)
    if piece.color != real.turn and target in twin.attacks(to) and target not in real.attacks(frm):
        out.append(f"The {name} on {now_on} now defends {tsq}.")
    elif piece.color == real.turn and target in real.attacks(frm) and target not in twin.attacks(to):
        out.append(f"Your {name} no longer supports {tsq}: it stands on {now_on}.")
    elif piece.piece_type == chess.KING:
        out.append(f"The king stands on {now_on}, not {was_on}.")
    after = twin.copy(stack=False)
    key_san = after.san(key)
    after.push(key)
    if line:
        why = move_reasons(after, line[0])
        does = "is checkmate" if why[:1] == ["checkmate"] else why[0] if why else "is the answer"
        out.append(f"After {key_san}, {after.san(line[0])} {does}.")
    out.append(f"Better was {twin.san(best)}.")
    return out


def _checked(d: dict) -> ContrastPair:
    """Builds a pair after replaying it: both positions valid with the solver to move, the opponent's
    last move already on both boards with nothing on its path, the key move legal in both, the boards differing in exactly
    the edit, the engine's best move and line legal in the twin."""
    real, twin = chess.Board(d["fen"]), chess.Board(d["twin_fen"])
    for label, b in (("fen", real), ("twin_fen", twin)):
        if not b.is_valid():
            raise ValueError(f"{label} {b.fen()!r} is not a legal position: {b.status()!r}")
    if real.turn != twin.turn:
        raise ValueError(f"side to move differs: fen {d['fen']!r}, twin_fen {d['twin_fen']!r}")
    last = chess.Move.from_uci(d["last_move"])
    for label, b in (("fen", real), ("twin_fen", twin)):
        mover = b.piece_at(last.to_square)
        if b.piece_at(last.from_square) or mover is None or mover.color == b.turn:
            raise ValueError(f"last_move {last.uci()} is not on the board of {label} {b.fen()!r}")
        path = chess.SquareSet(b.occupied & chess.between(last.from_square, last.to_square))
        if path and mover.piece_type != chess.KING:  # castling passes its own rook
            raise ValueError(f"last_move {last.uci()} passes the piece on {', '.join(chess.square_name(s) for s in path)} in {label} {b.fen()!r}")
    key = chess.Move.from_uci(d["move"])
    for label, b in (("fen", real), ("twin_fen", twin)):
        if key not in b.legal_moves:
            raise ValueError(f"move {key.uci()} is illegal in {label} {b.fen()!r}")
    frm, to = chess.parse_square(d["edit"]["from"]), chess.parse_square(d["edit"]["to"])
    a, b = real.piece_map(), twin.piece_map()
    changed = {sq for sq in set(a) | set(b) if a.get(sq) != b.get(sq)}
    if changed != {frm, to} or frm in b or to in a or a[frm] != b[to]:
        raise ValueError(f"boards differ on {sorted(chess.square_name(s) for s in changed)}; expected the edit {d['edit']}")
    best = chess.Move.from_uci(d["twin_best"])
    if best not in twin.legal_moves:
        raise ValueError(f"twin_best {best.uci()} is illegal in {twin.fen()!r}")
    after = twin.copy()
    after.push(key)
    line = [chess.Move.from_uci(u) for u in d["twin_line"]]
    line_san: list[str] = []
    for mv in line:
        if mv not in after.legal_moves:
            raise ValueError(f"twin_line move {mv.uci()} is illegal in {after.fen()!r}")
        line_san.append(after.san(mv))
        after.push(mv)
    return ContrastPair(
        id=d["id"], puzzle_id=d["puzzle_id"], fen=real.fen(), twin_fen=twin.fen(), last_move=last.uci(), move=key.uci(),
        edit_from=d["edit"]["from"], edit_to=d["edit"]["to"], real_win=float(d["real_win"]), twin_win=float(d["twin_win"]),
        twin_best=best.uci(), twin_line=list(d["twin_line"]), rating=int(d["rating"]), themes=list(d["themes"]),
        san=real.san(key).rstrip("+#"), reasons=why_different(real, twin, key, frm, to, line, best), line_san=line_san, best_san=twin.san(best),
    )


@lru_cache(maxsize=1)
def load_pairs() -> dict[str, ContrastPair]:
    pairs: dict[str, ContrastPair] = {}
    if not PAIRS_PATH.exists():
        LOGGER.warning("no contrast pairs: %s is missing", PAIRS_PATH)
        return pairs
    with PAIRS_PATH.open(encoding="utf-8") as fh:
        for n, line in enumerate(fh, start=1):
            line = line.strip()
            if not line:
                continue
            pid = "?"
            try:
                d = json.loads(line)
                pid = d.get("id", "?")
                pair = _checked(d)
                pairs[pair.id] = pair
            except (ValueError, KeyError, TypeError) as exc:
                LOGGER.warning("dropped contrast pair %s in %s line %d: %s", pid, PAIRS_PATH.name, n, exc)
    LOGGER.info("contrast pairs: %d from %s", len(pairs), PAIRS_PATH)
    return pairs
