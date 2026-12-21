"""Time capsule API: the player's capsules, the ledger of mistakes fixed, and the ones open today.
Answers go to POST /api/puzzles/{id}/attempt with mode 'mistakes', where the server judges them."""
from __future__ import annotations

from fastapi import APIRouter

from .. import capsules as core  # a module import: backend.capsules imports this package's routers
from .account import Player

router = APIRouter(prefix="/api/capsules", tags=["capsules"])


@router.get("")
async def capsules(player: Player) -> dict:
    out = await core.capsule_state(player)
    sealed = [c for c in out if not c["open"] and not c["fixed"]]
    return {
        "capsules": sorted(out, key=lambda c: (c["fixed"], c["opens_at"] or "")),
        "open": sum(1 for c in out if c["open"]), "sealed": len(sealed), "fixed": sum(1 for c in out if c["fixed"]),
        "total": len(out), "next_opens_at": min((c["opens_at"] for c in sealed), default=None), "ledger": core.ledger(out),
    }
