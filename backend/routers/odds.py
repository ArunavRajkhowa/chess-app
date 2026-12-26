"""Odds gauntlet API: the six rungs with the player's progress, and a game on an open rung."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from .. import odds as core
from ..schema.play import GameState
from .account import Player
from .play import start_game

router = APIRouter(prefix="/api/odds", tags=["odds"])


@router.get("")
async def rungs(player: Player) -> dict:
    return {"rungs": await core.rungs(player)}


@router.post("/{key}/start", response_model=GameState)
async def start(key: str, player: Player) -> GameState:
    rung = core.RUNGS_BY_KEY.get(key)
    if rung is None:
        raise HTTPException(404, f"no such rung {key!r}; known: {list(core.RUNGS_BY_KEY)}")
    i = core.ODDS_RUNGS.index(rung)
    if i > 0 and core.ODDS_RUNGS[i - 1].key not in await core.beaten(player):
        raise HTTPException(409, f"rung {key!r} is locked: beat {core.ODDS_RUNGS[i - 1].key!r} first")
    return await start_game(player, rung.bot_id, "white", rung.fen, source=core.SOURCE_ODDS)
