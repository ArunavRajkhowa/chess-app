"""Typed shapes for the play API: what the browser sends and what a game looks like on the wire."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

PlayerColor = Literal["white", "black"]
GameStatus = Literal["active", "finished"]


class NewGameRequest(BaseModel):
    bot_id: str
    player_color: Literal["white", "black", "random"] = "white"
    coach_mode: bool = False
    time_control: str | None = Field(None, pattern=r"^\d+\+\d+$", description="minutes+increment seconds, e.g. 10+0")
    fen: str | None = Field(None, description="start from this position instead of the initial one")


class MoveRequest(BaseModel):
    move: str = Field(description="UCI (e2e4, e7e8q) or SAN (Nf3, O-O)")
    want_eval: bool = False
    want_guide: bool = False  # Guide me: a grounded note on the move in the bot's domain (backend/bots/guide.py)


class MoveRecord(BaseModel):
    ply: int
    san: str
    uci: str
    fen: str
    by: Literal["player", "bot"]
    source: str | None = None
    eval_cp: int | None = None


class GameState(BaseModel):
    id: str
    fen: str
    pgn: str
    moves: list[MoveRecord]
    status: GameStatus
    result: str | None
    termination: str | None
    player_color: PlayerColor
    bot: dict
    coach_mode: bool
    rated: bool  # a Ladder game (routers/play.py is_rated): finishing it moves the Ladder rating
    assisted: bool  # a hint or a takeback was used: a win or a draw is then unrated, a loss still counts
    rating_before: float | None  # the Ladder rating the game moved; None when it is not rated or not finished
    rating_after: float | None
    time_control: str | None
    start_fen: str | None
    source: Literal["bot", "import", "sparring", "odds"] = "bot"  # "sparring": a second chance (backend/sparring.py); "odds": the odds gauntlet (backend/odds.py)
    goal: Literal["win", "hold"] | None = None  # a sparring game's goal (backend/sparring.py)
    opening: dict | None
    last_move: list[str] | None
    in_check: bool
    turn: Literal["w", "b"]
    legal_moves: list[str]
    threats: list[dict] = []


class MoveResponse(BaseModel):
    game: GameState
    player_move: MoveRecord
    bot_move: MoveRecord | None
    bot_says: str | None = None
    eval_cp: int | None = None
    eval_text: str | None = None
    guide: str | None = None


class HintResponse(BaseModel):
    move_uci: str
    move_san: str
    eval_text: str
    line_san: list[str]
    threats: list[str]
