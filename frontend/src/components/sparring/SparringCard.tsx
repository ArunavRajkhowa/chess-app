import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, type SparringPosition } from "../../lib/api";
import { GOAL_LABEL } from "../../lib/sparring";
import { Board } from "../board/Board";
import "./Sparring.css";

const RUNGS = 3; // spaced successes that retire a position: RETIRE_AFTER in backend/sparring.py
const DAY_MS = 86_400_000;
const VIEW_ONLY = { color: "none" as const, dests: new Map() };

function dueText(p: SparringPosition): string {
  if (p.retired) return "Retired";
  if (p.due || !p.due_at) return "Due";
  const days = Math.ceil((Date.parse(p.due_at) - Date.now()) / DAY_MS);
  return days <= 1 ? "Next tomorrow" : `Next in ${days} days`;
}

/** One turning point: the board before the drop, what is asked, the ladder, and a Play button. */
export function SparringCard({ p, showSource = true }: { p: SparringPosition; showSource?: boolean }) {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const play = async () => {
    try {
      const g = await api.startSparring(p.id);
      navigate(`/play/${g.id}`);
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  };
  return (
    <section className={`card sparring-card ${p.retired ? "retired" : ""}`} data-testid="sparring-card">
      <div className="sparring-board"><Board fen={p.fen} orientation={p.player_color} movable={VIEW_ONLY} showCoordinates={false} animate={false} /></div>
      <div className="sparring-text">
        <div className="row"><span className={`chip ${p.goal === "win" ? "chip-ok" : "chip-info"}`}>{GOAL_LABEL[p.goal]}</span><span className="faint">{dueText(p)}</span></div>
        <p>Move {p.move_number}: you were {p.goal === "win" ? "winning" : "level"} ({p.win_before}% win chance) and played <b>{p.played_san}</b>. Better was <b>{p.best_move_san}</b>.</p>
        <div className="row" title={`${p.rung} of ${RUNGS} spaced successes`} aria-label={`${p.rung} of ${RUNGS}`}>
          {Array.from({ length: RUNGS }, (_, i) => <i key={i} className={`sparring-dot ${i < p.rung ? "on" : ""}`} />)}
          <span className="faint">{p.attempts} attempt{p.attempts === 1 ? "" : "s"}</span>
        </div>
        {showSource && <Link to={`/review/${p.game_id}`} className="faint">The game it came from</Link>}
        {!p.retired && <button className="btn btn-primary btn-sm sparring-play" onClick={play} data-testid="sparring-play">Play it again against {p.bot.name} ({p.bot.elo})</button>}
        {error && <span className="chip chip-danger">{error}</span>}
      </div>
    </section>
  );
}
