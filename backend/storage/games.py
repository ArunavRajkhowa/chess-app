"""Game rows: the stored form of a bot game. The move list is the record; the PGN is derived.
Every read is scoped to one player: another player's game id reads as no game."""
from __future__ import annotations

import json
import uuid
from typing import Any

from .db import PLAYER_VALUE_UPSERT, database


async def insert_game(player_id: str, *, player_color: str, bot_id: str, coach_mode: bool, time_control: str | None = None,
                      start_fen: str | None = None, source: str = "bot", goal: str | None = None) -> str:
    game_id = uuid.uuid4().hex[:12]
    await database.execute(
        "INSERT INTO games(id, player_id, player_color, bot_id, time_control, status, moves_json, coach_mode, start_fen, source, goal) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (game_id, player_id, player_color, bot_id, time_control, "active", "[]", int(coach_mode), start_fen, source, goal),
    )
    return game_id


async def read_game(player_id: str, game_id: str) -> dict[str, Any] | None:
    row = await database.fetch_one("SELECT * FROM games WHERE id = ? AND player_id = ?", (game_id, player_id))
    if row:
        del row["player_id"]  # the cookie's secret never travels in a response
        row["moves"] = json.loads(row.pop("moves_json"))
    return row


async def save_game(game_id: str, *, moves: list[dict], pgn: str, status: str, result: str | None,
                    termination: str | None, opening_eco: str | None, opening_name: str | None,
                    rating_before: float | None = None, rating_after: float | None = None,
                    player_value: tuple[str, str, Any] | None = None) -> None:
    """player_value (player id, key, value) is written in the same transaction: a rated game and the
    rating it moved are stored together or not at all."""
    statements = [(
        "UPDATE games SET moves_json=?, pgn=?, status=?, result=?, termination=?, opening_eco=?, "
        "opening_name=?, rating_before=?, rating_after=?, updated_at=datetime('now') WHERE id=?",
        (json.dumps(moves), pgn, status, result, termination, opening_eco, opening_name, rating_before, rating_after, game_id),
    )]
    if player_value:
        player_id, key, value = player_value
        statements.append((PLAYER_VALUE_UPSERT, (player_id, key, json.dumps(value))))
    await database.transaction(statements)


async def mark_assisted(player_id: str, game_id: str) -> None:
    """A hint or a takeback was used: a win or a draw is not rated. A finished game is not changed."""
    await database.execute("UPDATE games SET assisted = 1 WHERE id = ? AND player_id = ? AND status = 'active'", (game_id, player_id))


async def list_games(player_id: str, limit: int = 50) -> list[dict[str, Any]]:
    return await database.fetch_all(
        "SELECT id, created_at, updated_at, player_color, bot_id, time_control, status, result, termination, "
        "opening_eco, opening_name, white_name, black_name, source, goal, coach_mode, start_fen, json_array_length(moves_json) AS plies "
        "FROM games WHERE player_id = ? ORDER BY updated_at DESC LIMIT ?",
        (player_id, limit),
    )
