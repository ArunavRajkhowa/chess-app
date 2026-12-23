"""Every API router is registered here, in one place, so app.py stays a factory."""
from __future__ import annotations

from fastapi import FastAPI

from . import account, awards, bots, coach, endgames, events, games, health, insights, learn, narration, notes, openings, plans, play, puzzles, review, sparring, study, vision


def register_routers(app: FastAPI) -> None:
    for module in (health, account, events, bots, play, review, puzzles, coach, openings, learn, games, insights, endgames, vision, awards, study, narration, plans, notes, sparring):
        app.include_router(module.router)
