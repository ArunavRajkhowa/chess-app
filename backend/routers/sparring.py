"""Second chances API: the player's turning points with their ladder state, and a game from one of them."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from .. import sparring as core  # a module import: backend.sparring imports this package's learn router
from ..schema.play import GameState
from .account import Player
from .play import start_game

router = APIRouter(prefix="/api/sparring", tags=["sparring"])


@router.get("/positions")
async def positions(player: Player) -> dict:
    out = await core.ladder(player, await core.turning_points(player))
    return {"positions": out, "due": sum(1 for p in out if p["due"])}


@router.post("/positions/{point_id}/start", response_model=GameState)
async def start(point_id: str, player: Player) -> GameState:
    point = next((p for p in await core.turning_points(player) if p["id"] == point_id), None)
    if point is None:
        raise HTTPException(404, f"no such turning point {point_id!r}")
    return await start_game(player, point["bot"]["id"], point["player_color"], point["fen"], source="sparring", goal=point["goal"])
