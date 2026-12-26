"""Measures the odds gauntlet's rung order: each proxy bot (a human stand-in) plays White against each
rung's bot from that rung's start position. Prints the proxy's score per rung and writes
data/odds_calibration.json. The proxies are bots, so the scores are a proxy for human results.
Usage: python -m scripts.measure_odds --games 20 [--proxies mei,leo] [--rungs queen,rook]"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
from pathlib import Path

from backend.bots.roster import get_bot
from backend.engine.pool import pool
from backend.odds import ODDS_RUNGS
from scripts.calibrate_bots import play_game


async def main(games: int, proxies: list[str], rungs: list[str] | None, out: Path, seed: int) -> None:
    await pool.start()
    rng = random.Random(seed)
    rows = {(r["proxy"], r["rung"]): r for r in json.loads(out.read_text())} if out.exists() else {}
    try:
        for proxy_id in proxies:
            proxy = get_bot(proxy_id)
            for rung in ODDS_RUNGS:
                if rungs and rung.key not in rungs:
                    continue
                bot = get_bot(rung.bot_id)
                bot_score = 0.0
                for _ in range(games):
                    bot_score += await play_game(None, bot, bot_is_white=False, rng=rng, start_fen=rung.fen, other=proxy)
                score = games - bot_score
                rows[(proxy.id, rung.key)] = {"proxy": proxy.id, "rung": rung.key, "bot": bot.id, "games": games, "score": score}
                print(f"{proxy.id:6s} vs {bot.id} at {rung.key:12s}: {score:.1f}/{games}", flush=True)
                out.write_text(json.dumps(list(rows.values()), indent=2))
    finally:
        await pool.stop()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", type=int, default=20)
    ap.add_argument("--proxies", default="mei,leo")
    ap.add_argument("--rungs", default="")
    ap.add_argument("--out", default="data/odds_calibration.json")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    asyncio.run(main(a.games, a.proxies.split(","), [r for r in a.rungs.split(",") if r] or None, Path(a.out), a.seed))
