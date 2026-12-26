import { Check, Lock } from "lucide-react";
import { useEffect, useState, type CSSProperties } from "react";
import { useNavigate } from "react-router-dom";
import bN from "../assets/pieces/cburnett/bN.svg";
import bP from "../assets/pieces/cburnett/bP.svg";
import bQ from "../assets/pieces/cburnett/bQ.svg";
import bR from "../assets/pieces/cburnett/bR.svg";
import { BotAvatar } from "../components/art";
import { api, type OddsRung } from "../lib/api";
import "./Odds.css";

const PIECE: Record<string, string> = { Q: bQ, R: bR, N: bN, P: bP };
const NAME: Record<string, string> = { Q: "queen", R: "rook", N: "knight", P: "pawn" };
const day = (s: string) => new Date(s.replace(" ", "T") + "Z").toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });

function RungCard({ r, step, previous }: { r: OddsRung; step: number; previous: OddsRung | null }) {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const play = async () => {
    setBusy(true);
    try {
      const g = await api.startOdds(r.key);
      navigate(`/play/${g.id}`);
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); setBusy(false); }
  };
  return (
    <li className={`card odds-rung ${r.open ? "" : "locked"}`} style={{ "--step": step } as CSSProperties} data-testid={`odds-rung-${r.key}`}>
      <BotAvatar id={r.bot.id} tier={r.bot.tier} size={44} />
      <div className="grow">
        <div className="odds-title">
          <span className="num faint">{step + 1}</span>
          <h3>{r.label}</h3>
          <span className="odds-removed" aria-label={r.removed.length ? `${r.bot.name} plays without: ${r.removed.map((p) => NAME[p]).join(", ")}` : "No odds"}>
            {r.removed.map((p, i) => <img key={i} src={PIECE[p]} alt="" width={26} height={26} />)}
          </span>
        </div>
        <p className="muted odds-greeting">“{r.greeting}” <span className="faint">{r.bot.name}</span></p>
        {r.beaten_at && <p className="odds-beaten"><Check size={16} /> Beaten on {day(r.beaten_at)}</p>}
        {!r.open && previous && <p className="faint"><Lock size={14} /> Beat {previous.label.toLowerCase()} first.</p>}
        {error && <div className="chip chip-danger">{error}</div>}
      </div>
      {r.open && <button className="btn btn-primary" onClick={play} disabled={busy} data-testid={`odds-play-${r.key}`}>{r.beaten_at ? "Play again" : "Play"}</button>}
      {!r.open && <button className="btn" disabled data-testid={`odds-play-${r.key}`}>Locked</button>}
    </li>
  );
}

/** The odds gauntlet: one strong bot, six start positions with less of his material, each rung opened by beating the one below. */
export function OddsPage() {
  const [rungs, setRungs] = useState<OddsRung[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.odds().then((d) => setRungs(d.rungs)).catch((e) => setError(e instanceof Error ? e.message : String(e))); }, []);
  return (
    <div className="stack">
      <div className="page-head"><div><h1>Odds gauntlet</h1><p>Play White against a strong bot who starts without some of his pieces. Win to open the next rung, until you play him on even terms.</p></div></div>
      {error && <div className="chip chip-danger">{error}</div>}
      {!rungs && !error && <p className="faint">Loading…</p>}
      {rungs && (
        <>
          <ol className="odds-stairs" data-testid="odds-stairs">
            {rungs.map((r, i) => <RungCard key={r.key} r={r} step={i} previous={i > 0 ? rungs[i - 1] : null} />)}
          </ol>
          <p className="faint">Hints and takebacks are allowed, but a win with a hint or a takeback does not open the next rung. Odds games do not change your Ladder rating.</p>
        </>
      )}
    </div>
  );
}
