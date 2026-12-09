"""The play API: create a game against a bot, submit a move, get the bot's reply, ask for a
hint or a takeback, resign. The server holds the rules (python-chess) so a game is always legal."""
from __future__ import annotations

import contextlib
import logging
import random
from dataclasses import asdict

import chess
import chess.pgn
from fastapi import APIRouter, HTTPException

from ..bots.guide import guide_note
from ..bots.roster import LADDER_ELO, LADDER_RD, SPECIALTY_ENDGAME, bot_public, find_bot, get_bot
from ..bots.selector import choose_move
from ..engine.pool import pool
from ..engine.score import cp_from_score, describe_score
from ..openings.book import load_book
from ..puzzles.glicko import Rating, update
from ..schema.play import GameState, HintResponse, MoveRecord, MoveRequest, MoveResponse, NewGameRequest
from ..storage import games as store
from ..locks import KeyedLocks
from .account import Player
from .ladder import RATING_KEY, ladder_rating

LOGGER = logging.getLogger("chess.play")
router = APIRouter(prefix="/api/play", tags=["play"])

HINT_DEPTH = 16
LIVE_EVAL_DEPTH = 12
START_CHECK_DEPTH = 12
START_MAX_EDGE_CP = 150  # a specialist's middlegame start must be this close to level, in the engine's view
_START_VERDICTS: dict[str, int] = {}  # fen -> cp (White's view), so each start position is checked once
PIECE_VALUES = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
# One lock per game: a move, takeback, resign or flag reads the game, changes it and stores it whole.
_GAME_LOCKS = KeyedLocks()
_LADDER_LOCKS = KeyedLocks()  # one Ladder rating read-update-write at a time per player


def _board_from_moves(moves: list[dict], start_fen: str | None = None) -> chess.Board:
    board = chess.Board(start_fen) if start_fen else chess.Board()
    for m in moves:
        board.push_uci(m["uci"])
    return board


def _board_of(row: dict) -> chess.Board:
    return _board_from_moves(row["moves"], row.get("start_fen"))


def _pgn(moves: list[dict], row: dict, bot_name: str) -> str:
    game = chess.pgn.Game()
    white = "You" if row["player_color"] == "white" else bot_name
    black = bot_name if row["player_color"] == "white" else "You"
    game.headers["Event"] = "Chess Coach bot game"
    game.headers["White"] = white
    game.headers["Black"] = black
    game.headers["Result"] = row.get("result") or "*"
    if row.get("start_fen"):
        game.setup(chess.Board(row["start_fen"]))
    if row.get("time_control"):
        minutes, inc = row["time_control"].split("+")
        game.headers["TimeControl"] = f"{int(minutes) * 60}+{inc}"
    if row.get("opening_eco"):
        game.headers["ECO"] = row["opening_eco"]
    if row.get("opening_name"):
        game.headers["Opening"] = row["opening_name"]
    node = game
    for m in moves:
        node = node.add_variation(chess.Move.from_uci(m["uci"]))
    return str(game)


def is_rated(row: dict) -> bool:
    """A Ladder game: a bot game from the start position against a calibrated bot, without coach mode. A hint or a
    takeback makes a win or a draw unrated, but a loss still counts, so help cannot erase a loss."""
    return (row["source"] == "bot" and not row.get("start_fen") and row.get("bot_id") in LADDER_ELO
            and not row.get("coach_mode")
            and (not row.get("assisted") or (row["status"] == "finished" and _player_score(row) == 0.0)))


def _player_score(row: dict) -> float:
    if row["result"] == "1/2-1/2":
        return 0.5
    return 1.0 if (row["result"] == "1-0") == (row["player_color"] == "white") else 0.0


def _termination(board: chess.Board) -> tuple[str, str] | None:
    if board.is_checkmate():
        return ("0-1" if board.turn == chess.WHITE else "1-0", "checkmate")
    if board.is_stalemate():
        return ("1/2-1/2", "stalemate")
    if board.is_insufficient_material():
        return ("1/2-1/2", "insufficient material")
    if board.is_repetition(3):
        return ("1/2-1/2", "threefold repetition")
    if board.is_fifty_moves():
        return ("1/2-1/2", "fifty-move rule")
    return None


async def _state(row: dict) -> GameState:
    moves = row["moves"]
    board = _board_of(row)
    bot = get_bot(row["bot_id"]) if row.get("bot_id") else None
    opening = None
    if not row.get("start_fen"):
        opening, _ = load_book().classify_game([chess.Move.from_uci(m["uci"]) for m in moves])
    return GameState(
        id=row["id"],
        fen=board.fen(),
        pgn=row.get("pgn") or _pgn(moves, row, bot.name if bot else "Opponent"),
        moves=[MoveRecord(**m) for m in moves],
        status=row["status"],
        result=row.get("result"),
        termination=row.get("termination"),
        player_color=row["player_color"],
        bot=bot_public(bot) if bot else {"id": "import", "name": row.get("black_name") or "Import", "avatar": "📄",
                                         "white_name": row.get("white_name"), "black_name": row.get("black_name")},
        coach_mode=bool(row.get("coach_mode")),
        rated=is_rated(row),
        assisted=bool(row.get("assisted")),
        rating_before=row.get("rating_before"),
        rating_after=row.get("rating_after"),
        time_control=row.get("time_control"),
        start_fen=row.get("start_fen"),
        source=row["source"],
        goal=row.get("goal"),
        opening={"eco": opening.eco, "name": opening.name} if opening else None,
        last_move=[moves[-1]["uci"][:2], moves[-1]["uci"][2:4]] if moves else None,
        in_check=board.is_check(),
        turn="w" if board.turn == chess.WHITE else "b",
        legal_moves=[m.uci() for m in board.legal_moves] if row["status"] == "active" else [],
        threats=threat_moves(board) if row["status"] == "active" else [],
    )


async def _persist(row: dict, board: chess.Board, player: str) -> None:
    """Stores the game. A rated game that has just finished moves the player's Ladder rating in the same transaction."""
    bot = get_bot(row["bot_id"])
    term = _termination(board)
    if term:
        row["status"] = "finished"
        row["result"], row["termination"] = term
    opening = None
    if not row.get("start_fen"):
        opening, _ = load_book().classify_game([chess.Move.from_uci(m["uci"]) for m in row["moves"]])
    row["opening_eco"] = opening.eco if opening else None
    row["opening_name"] = opening.name if opening else None
    row["pgn"] = _pgn(row["moves"], row, bot.name)
    rated = row["status"] == "finished" and is_rated(row)
    async with _LADDER_LOCKS[player] if rated else contextlib.nullcontext():
        player_value = None
        if rated:
            old = await ladder_rating(player)
            new = update(old, Rating(LADDER_ELO[row["bot_id"]], LADDER_RD), _player_score(row))
            row["rating_before"], row["rating_after"] = old.rating, new.rating
            player_value = (player, RATING_KEY, asdict(new))
            LOGGER.info("ladder game %s vs %s: %.0f -> %.0f", row["id"], row["bot_id"], old.rating, new.rating)
        await store.save_game(
            row["id"], moves=row["moves"], pgn=row["pgn"], status=row["status"], result=row.get("result"),
            termination=row.get("termination"), opening_eco=row["opening_eco"], opening_name=row["opening_name"],
            rating_before=row.get("rating_before"), rating_after=row.get("rating_after"), player_value=player_value,
        )


async def _bot_reply(row: dict, board: chess.Board) -> MoveRecord | None:
    if _termination(board):
        return None
    bot = get_bot(row["bot_id"])
    choice = await choose_move(board, bot, pool)
    san = board.san(choice.move)
    board.push(choice.move)
    rec = {
        "ply": board.ply(), "san": san, "uci": choice.move.uci(), "fen": board.fen(),
        "by": "bot", "source": choice.source, "eval_cp": choice.eval_cp,
    }
    row["moves"].append(rec)
    return MoveRecord(**rec)


CHAT_CHANCE = 0.45
LONG_GAME_PLY = 60


def _chat_line(row: dict, before: chess.Board, player_move: chess.Move, bot_move: chess.Move | None, rng: random.Random) -> str | None:
    """One line from the bot about what just happened, sometimes. Priority: material swings, checks, captures."""
    bot = get_bot(row["bot_id"])
    b = before.copy()
    player_captured = b.is_capture(player_move)
    b.push(player_move)
    player_checked = b.is_check()
    bot_captured = bot_move is not None and b.is_capture(bot_move)
    if bot_move is not None:
        b.push(bot_move)
    bot_checked = bot_move is not None and b.is_check()
    bot_color = not before.turn
    values = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9}
    balance = sum(v * (len(b.pieces(pt, bot_color)) - len(b.pieces(pt, not bot_color))) for pt, v in values.items())
    events: list[str] = []
    if b.ply() == LONG_GAME_PLY:
        events.append("long_game")
    if balance >= 3:
        events.append("bot_winning")
    elif balance <= -3:
        events.append("bot_losing")
    if bot_checked:
        events.append("check_given")
    if player_checked:
        events.append("check_received")
    if bot_captured:
        events.append("capture_yours")
    if player_captured:
        events.append("capture_mine")
    if not events or rng.random() > CHAT_CHANCE:
        return None
    lines = bot.chat.get(events[0]) or ()
    return rng.choice(lines) if lines else None


def _bot_comment(row: dict) -> str | None:
    bot = get_bot(row["bot_id"])
    if row["status"] != "finished":
        return None
    result = row.get("result")
    if result == "1/2-1/2":
        return bot.on_draw
    player_won = (result == "1-0") == (row["player_color"] == "white")
    return bot.on_loss if player_won else bot.on_win


def _parse_move(board: chess.Board, text: str) -> chess.Move:
    text = text.strip()
    looks_uci = len(text) in (4, 5) and text[0] in "abcdefgh" and text[1].isdigit() and text[2] in "abcdefgh"
    try:
        return board.parse_uci(text) if looks_uci else board.parse_san(text)
    except chess.IllegalMoveError:
        raise HTTPException(400, f"illegal move {text!r} in {board.fen()}")
    except ValueError:
        raise HTTPException(400, f"cannot parse move {text!r}")


async def specialist_start(bot, color: str) -> str:
    """A start position for a specialist's game, from the player's side. An endgame position is
    mirrored when the task's side is not the player's; a middlegame start must be roughly level."""
    spec = bot.specialty
    fens = list(spec.start_fens)
    random.shuffle(fens)
    if spec.kind == SPECIALTY_ENDGAME:
        board = chess.Board(fens[0])
        if (board.turn == chess.WHITE) != (color == "white"):
            board = board.mirror()
        return board.fen()
    for fen in fens:
        if fen not in _START_VERDICTS:
            infos = await pool.analyse(chess.Board(fen), depth=START_CHECK_DEPTH)
            _START_VERDICTS[fen] = cp_from_score(infos[0]["score"], chess.WHITE)
        if abs(_START_VERDICTS[fen]) <= START_MAX_EDGE_CP:
            return fen
    raise HTTPException(503, f"none of {spec.name}'s {len(fens)} start positions is within {START_MAX_EDGE_CP} cp of level")


@router.post("/games", response_model=GameState)
async def new_game(req: NewGameRequest, player: Player) -> GameState:
    bot = find_bot(req.bot_id)
    if bot is None:
        raise HTTPException(404, f"unknown bot {req.bot_id!r}")
    color = req.player_color if req.player_color != "random" else random.choice(["white", "black"])
    start_fen = req.fen
    if not start_fen and bot.specialty and bot.specialty.start_fens:
        start_fen = await specialist_start(bot, color)
    return await start_game(player, req.bot_id, color, start_fen, coach_mode=req.coach_mode, time_control=req.time_control)


async def _forfeit_abandoned(player: str) -> None:
    """One rated game at a time: a rated game left unfinished is lost when the player starts another one."""
    for g in await store.list_games(player):
        if g["status"] != "active":
            continue
        async with _GAME_LOCKS[g["id"]]:
            row = await store.read_game(player, g["id"])
            if row is None or row["status"] != "active":
                continue
            row["status"] = "finished"
            row["result"] = "0-1" if row["player_color"] == "white" else "1-0"
            row["termination"] = "abandoned"
            if is_rated(row):  # a loss: rated even after a hint or a takeback
                await _persist(row, _board_of(row), player)


async def start_game(player: str, bot_id: str, color: str, start_fen: str | None, *, coach_mode: bool = False,
                     time_control: str | None = None, source: str = "bot", goal: str | None = None) -> GameState:
    """Stores a new game from the start position (validated here) and plays the bot's first move when it is to move."""
    if start_fen:
        try:
            start_board = chess.Board(start_fen)
        except ValueError:
            raise HTTPException(400, f"bad FEN {start_fen!r}")
        if not start_board.is_valid() or start_board.is_game_over(claim_draw=True):
            raise HTTPException(400, "the start position is illegal or already finished")
        start_fen = start_board.fen()
    if is_rated({"source": source, "start_fen": start_fen, "bot_id": bot_id, "coach_mode": coach_mode, "status": "active"}):
        await _forfeit_abandoned(player)
    game_id = await store.insert_game(player, player_color=color, bot_id=bot_id, coach_mode=coach_mode,
                                      time_control=time_control, start_fen=start_fen, source=source, goal=goal)
    row = await store.read_game(player, game_id)
    assert row is not None
    board = _board_of(row)
    bot_to_move = board.turn != (chess.WHITE if color == "white" else chess.BLACK)
    if bot_to_move:
        await _bot_reply(row, board)
    await _persist(row, board, player)
    return await _state(row)


@router.get("/games")
async def games_index(player: Player) -> dict:
    rows = await store.list_games(player)
    for r in rows:
        bot = find_bot(r["bot_id"])
        r["bot_name"] = bot.name if bot else (f'{r.get("white_name")} vs {r.get("black_name")}' if r.get("source") == "import" else r["bot_id"])
        r["bot_avatar"] = bot.avatar if bot else "📄"
    return {"games": rows}


@router.get("/games/{game_id}", response_model=GameState)
async def get_game(game_id: str, player: Player) -> GameState:
    row = await store.read_game(player, game_id)
    if not row:
        raise HTTPException(404, "no such game")
    return await _state(row)


@router.post("/games/{game_id}/move", response_model=MoveResponse)
async def make_move(game_id: str, req: MoveRequest, player: Player) -> MoveResponse:
    async with _GAME_LOCKS[game_id]:
        row = await store.read_game(player, game_id)
        if not row:
            raise HTTPException(404, "no such game")
        if row["status"] != "active":
            raise HTTPException(409, "game is finished")
        board = _board_of(row)
        player_is_white = row["player_color"] == "white"
        if board.turn != (chess.WHITE if player_is_white else chess.BLACK):
            raise HTTPException(409, "not your turn")
        move = _parse_move(board, req.move)

        before = board.copy()
        san = board.san(move)
        board.push(move)
        player_rec = {"ply": board.ply(), "san": san, "uci": move.uci(), "fen": board.fen(), "by": "player", "source": None, "eval_cp": None}
        row["moves"].append(player_rec)

        bot_rec = None
        if not _termination(board):
            bot_rec = await _bot_reply(row, board)
        await _persist(row, board, player)
        says = _bot_comment(row) or _chat_line(row, before, move, chess.Move.from_uci(bot_rec.uci) if bot_rec else None, random.Random())

        eval_cp = None
        eval_text = None
        if req.want_eval and row["status"] == "active":
            infos = await pool.analyse(board, depth=LIVE_EVAL_DEPTH)
            eval_cp = cp_from_score(infos[0]["score"], chess.WHITE)
            eval_text = describe_score(infos[0]["score"], chess.WHITE)
        guide = await guide_note(get_bot(row["bot_id"]), before, move, board, row.get("start_fen"), pool) if req.want_guide else None
        return MoveResponse(
            game=await _state(row), player_move=MoveRecord(**player_rec), bot_move=bot_rec,
            bot_says=says, eval_cp=eval_cp, eval_text=eval_text, guide=guide,
        )


@router.post("/games/{game_id}/resign", response_model=GameState)
async def resign(game_id: str, player: Player) -> GameState:
    async with _GAME_LOCKS[game_id]:
        row = await store.read_game(player, game_id)
        if not row:
            raise HTTPException(404, "no such game")
        if row["status"] != "active":
            raise HTTPException(409, "game is finished")
        row["status"] = "finished"
        row["result"] = "0-1" if row["player_color"] == "white" else "1-0"
        row["termination"] = "resignation"
        await _persist(row, _board_of(row), player)
        return await _state(row)


@router.post("/games/{game_id}/flag", response_model=GameState)
async def flag(game_id: str, player: Player) -> GameState:
    """The player's clock ran out. The browser keeps the clock; the server records the result."""
    async with _GAME_LOCKS[game_id]:
        row = await store.read_game(player, game_id)
        if not row:
            raise HTTPException(404, "no such game")
        if row["status"] != "active":
            raise HTTPException(409, "game is finished")
        if not row.get("time_control"):
            raise HTTPException(409, "this game has no clock")
        board = _board_of(row)
        row["status"] = "finished"
        if board.has_insufficient_material(chess.BLACK if row["player_color"] == "white" else chess.WHITE):
            row["result"], row["termination"] = "1/2-1/2", "timeout vs insufficient material"
        else:
            row["result"] = "0-1" if row["player_color"] == "white" else "1-0"
            row["termination"] = "timeout"
        await _persist(row, board, player)
        return await _state(row)


@router.post("/games/{game_id}/takeback", response_model=GameState)
async def takeback(game_id: str, player: Player) -> GameState:
    """Undo the player's last move and the bot's reply to it."""
    async with _GAME_LOCKS[game_id]:
        row = await store.read_game(player, game_id)
        if not row:
            raise HTTPException(404, "no such game")
        if row["status"] != "active":
            raise HTTPException(409, "game is finished")
        if row["source"] == "sparring":
            raise HTTPException(409, "a second chance has no takebacks")
        moves = row["moves"]
        if not any(m["by"] == "player" for m in moves):
            raise HTTPException(409, "nothing to take back yet")
        await store.mark_assisted(player, game_id)
        row["assisted"] = 1
        while moves and moves[-1]["by"] == "bot":
            moves.pop()
        if moves and moves[-1]["by"] == "player":
            moves.pop()
        await _persist(row, _board_of(row), player)
        return await _state(row)


@router.get("/games/{game_id}/hint", response_model=HintResponse)
async def hint(game_id: str, player: Player) -> HintResponse:
    row = await store.read_game(player, game_id)
    if not row:
        raise HTTPException(404, "no such game")
    board = _board_of(row)
    if row["status"] != "active" or _termination(board):
        raise HTTPException(409, "game is finished")
    if row["source"] == "sparring":
        raise HTTPException(409, "a second chance has no hints")
    # The GET records the help: the game is no longer rated. Under the game lock, so a move in flight sees it or has finished.
    async with _GAME_LOCKS[game_id]:
        await store.mark_assisted(player, game_id)
    infos = await pool.analyse(board, depth=HINT_DEPTH)
    pv = infos[0]["pv"]
    best = pv[0]
    line_san = []
    b = board.copy()
    for mv in pv[:6]:
        line_san.append(b.san(mv))
        b.push(mv)
    return HintResponse(
        move_uci=best.uci(), move_san=board.san(best), eval_text=describe_score(infos[0]["score"], chess.WHITE),
        line_san=line_san, threats=threat_sans(board),
    )


def threat_moves(board: chess.Board) -> list[dict]:
    """What the opponent would do if it were their move: mates, then captures of undefended or
    higher-value pieces. Cheap, rules-only, no engine. Mates first, then by material."""
    b = board.copy()
    if b.is_check():
        return []
    b.push(chess.Move.null())
    out: list[tuple[int, dict]] = []
    for mv in b.legal_moves:
        san = b.san(mv)
        b.push(mv)
        mate = b.is_checkmate()
        b.pop()
        if mate:
            out.append((100, {"san": san, "uci": mv.uci(), "kind": "mate", "gain": 100}))
            continue
        if b.is_capture(mv):
            victim = b.piece_at(mv.to_square)
            attacker = b.piece_at(mv.from_square)
            if victim is None or attacker is None:
                continue
            defended = b.is_attacked_by(not b.turn, mv.to_square)
            gain = PIECE_VALUES[victim.piece_type] - (0 if not defended else PIECE_VALUES[attacker.piece_type])
            if gain > 0:
                out.append((gain, {"san": san, "uci": mv.uci(), "kind": "capture", "gain": gain}))
    out.sort(key=lambda t: -t[0])
    return [d for _, d in out[:4]]


def threat_sans(board: chess.Board) -> list[str]:
    return [t["san"] for t in threat_moves(board)]
