import { Chess } from "chess.js";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { EmptyArt } from "../components/art";
import { Board } from "../components/board/Board";
import { api, type Capsule, type CapsulesResponse } from "../lib/api";
import { checkSquare, destsFor, safeMove, soundForMove } from "../lib/chess/game";
import type { Color, PromotionPiece, Square } from "../lib/chess/types";
import { puzzleApi } from "../lib/puzzleApi";
import { play as playSound } from "../lib/sound";
import "./Capsule.css";

const FIX_AFTER = 3; // spaced solves that fix a capsule: RETIRE_AFTER in backend/sparring.py
const DAY_MS = 86_400_000;
// The server sends SQLite UTC text ("2026-12-02 10:00:00") or ISO with an offset.
const when = (s: string) => new Date(s.includes("T") ? s : `${s.replace(" ", "T")}Z`);
const day = (s: string) => when(s).toLocaleDateString(undefined, { day: "numeric", month: "long" });
// Openings are exact times: one later today is named by its time, not by today's date.
const isToday = (s: string) => when(s).toDateString() === new Date().toDateString();
const opensWhen = (s: string) => (isToday(s) ? `today at ${when(s).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}` : day(s));
const daysUntil = (s: string) => Math.max(1, Math.round((when(s).getTime() - Date.now()) / DAY_MS));
const monthName = (month: string) => {
  const [y, m] = month.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(undefined, { month: "short", year: "numeric", timeZone: "UTC" });
};
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** Sealed and fixed capsules at the end of each month: a small inline SVG like the Ladder's rating line. */
function LedgerChart({ ledger }: { ledger: CapsulesResponse["ledger"] }) {
  const w = 600, h = 110, pad = 8;
  const top = Math.max(...ledger.map((r) => r.sealed), 1);
  const x = (i: number) => (i / (ledger.length - 1)) * w;
  const y = (n: number) => h - pad - (n / top) * (h - 2 * pad);
  const line = (key: "sealed" | "fixed") => ledger.map((r, i) => `${x(i).toFixed(1)},${y(r[key]).toFixed(1)}`).join(" ");
  const last = ledger[ledger.length - 1];
  return (
    <figure className="capsule-chart">
      <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" role="img" data-testid="capsule-chart"
        aria-label={`From ${monthName(ledger[0].month)} to ${monthName(last.month)}: ${last.sealed} sealed, ${last.fixed} fixed`}>
        <polyline points={line("sealed")} className="capsule-chart-sealed" vectorEffect="non-scaling-stroke" />
        <polyline points={line("fixed")} className="capsule-chart-fixed" vectorEffect="non-scaling-stroke" />
      </svg>
      <figcaption className="faint"><span className="capsule-key sealed" /> sealed <span className="capsule-key fixed" /> fixed, by month from {monthName(ledger[0].month)}</figcaption>
    </figure>
  );
}

interface Answer { fen: string; uci: string; san: string; last: [Square, Square]; solved: boolean | null }

/** One open capsule on the board: one move, judged by the server, then then-and-now. */
function OpenCapsule({ c, after, onAnswered, onBack }: { c: Capsule; after: Capsule | undefined; onAnswered: () => Promise<boolean>; onBack: () => void }) {
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const shownAt = useRef(0);
  useEffect(() => { shownAt.current = performance.now(); }, []);
  const chess = new Chess(answer?.fen ?? c.fen);
  const toMove = c.solver_color === "white" ? "White" : "Black";

  const onMove = (from: Square, to: Square, promotion?: PromotionPiece) => {
    if (answer) return;
    const board = new Chess(c.fen);
    const mv = safeMove(board, { from, to, promotion });
    if (!mv) return;
    const uci = `${mv.from}${mv.to}${mv.promotion ?? ""}`;
    setAnswer({ fen: board.fen(), uci, san: mv.san, last: [mv.from, mv.to], solved: null });
    playSound(soundForMove(mv, board));
    // The verdict shows once the capsules are read again, so the rung and the next opening are the server's.
    puzzleApi.attempt(c.id, [uci], (performance.now() - shownAt.current) / 1000, "mistakes").then((v) => onAnswered().then((loaded) => {
      setAnswer((a) => a && { ...a, solved: v.solved });
      if (!loaded) setError("The capsules did not load again, so the next opening is not shown.");
      playSound(v.solved ? "correct" : "wrong");
    })).catch((e: Error) => setError(e.message));
  };

  const lost = Math.round(c.win_before - c.win_after);
  const next = after?.opens_at ? `It opens again in ${plural(daysUntil(after.opens_at), "day")}.` : "";
  return (
    <div className="board-page capsule-play" data-testid="capsule-play">
      <div className="board-col">
        <Board fen={chess.fen()} orientation={c.solver_color} lastMove={answer?.last ?? null} check={checkSquare(chess)}
          movable={answer ? { color: "none", dests: new Map() } : { color: c.solver_color[0] as Color, dests: destsFor(chess) }} onMove={onMove} />
      </div>
      <aside className="side-col">
        <div className="card">
          <h2>Time capsule</h2>
          <p className="muted">You played here on {day(c.played_on)}. {toMove} to move: find the move you missed.</p>
          {answer?.solved === null && !error && <p className="faint">Checking {answer.san}…</p>}
          {answer && answer.solved !== null && (
            <div className={`capsule-verdict ${answer.solved ? "solved" : "missed"}`} data-testid="capsule-verdict">
              <p><strong>{answer.solved ? "Found it." : "Not this time."}</strong></p>
              <p>Then ({day(c.played_on)}): <b>{c.played_san}</b>, <span className="num">{Math.round(c.win_before)}%</span> to <span className="num">{Math.round(c.win_after)}%</span>.</p>
              {answer.solved ? (
                <>
                  {answer.uci === c.moves[0]
                    ? <p>Today: <b>{answer.san}</b>, which keeps the <span className="num">{lost}</span> win% points {c.played_san} lost.</p>
                    : <p>Today: <b>{answer.san}</b>, which the engine rates within a few win% points of its own move, <b>{c.best_san}</b>.</p>}
                </>
              ) : <p>You played {answer.san}. The move was <b>{c.best_san}</b>.</p>}
              {after && !error && (after.fixed
                ? <p className="chip chip-ok" data-testid="capsule-rung">Fixed for good</p>
                : <p data-testid="capsule-rung"><span className="num">{after.rung} of {FIX_AFTER}</span> spaced solves. {next}</p>)}
            </div>
          )}
          {error && <span className="chip chip-danger">{error}</span>}
          <button className="btn" onClick={onBack} data-testid="capsule-back">Back to capsules</button>
        </div>
      </aside>
    </div>
  );
}

/** Time capsule: each mistake from a reviewed game comes back 3, 7 and 35 days later; three spaced solves fix it. */
export function CapsulePage() {
  const [data, setData] = useState<CapsulesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [active, setActive] = useState<Capsule | null>(null);
  // Resolves to false when the read failed: an open capsule then does not show its rung from before the answer.
  const load = useCallback(() => api.capsules().then((d) => { setData(d); return true; })
    .catch((e) => { setError(e instanceof Error ? e.message : String(e)); return false; }), []);
  useEffect(() => { load(); }, [load]);

  if (active) {
    return <OpenCapsule key={active.id} c={active} after={data?.capsules.find((c) => c.id === active.id)} onAnswered={load} onBack={() => setActive(null)} />;
  }
  const open = data?.capsules.filter((c) => c.open) ?? [];
  const fixed = data?.capsules.filter((c) => c.fixed) ?? [];
  return (
    <div className="stack">
      <div className="page-head"><div><h1>Time capsule</h1><p>Each mistake from your last 100 reviewed bot games is sealed on the day of the review and opens again 3, 7 and 35 days later. Find the move you missed each time it opens: three solves fix it for good. A miss, here or in My mistakes, seals it again for 3 days; a solve before it opens does not count.</p></div></div>
      {error && <div className="chip chip-danger">{error}</div>}
      {!data && !error && <p className="faint">Loading…</p>}
      {data?.total === 0 && (
        <div className="card empty" data-testid="capsule-empty"><EmptyArt kind="games" size={56} /><p>Review a game to seal your first capsule.</p><Link to="/review" className="btn">Game review</Link></div>
      )}
      {data && data.total > 0 && (
        <>
          <section className="card" data-testid="capsule-ledger">
            <div className="capsule-headline"><span className="capsule-number">Mistakes fixed: <span className="num">{data.fixed}</span> of <span className="num">{data.total}</span></span></div>
            {data.ledger.length > 1 && <LedgerChart ledger={data.ledger} />}
          </section>
          <section className="card" data-testid="capsule-open">
            <div className="card-title"><h3>Open today</h3><span className="faint">{data.open}</span></div>
            {open.length === 0 ? (
              <p className="muted">{data.next_opens_at && isToday(data.next_opens_at)
                ? `Next capsule opens ${opensWhen(data.next_opens_at)}.`
                : `Nothing opens today.${data.next_opens_at ? ` Next capsule opens on ${day(data.next_opens_at)}.` : ""}`}</p>
            ) : (
              <ul className="capsule-list">
                {open.map((c) => (
                  <li key={c.id}>
                    <span className="grow">You played here on {day(c.played_on)}. <span className="faint">{c.solver_color === "white" ? "White" : "Black"} to move.</span></span>
                    <button className="btn btn-primary" onClick={() => setActive(c)} data-testid="capsule-start">Open</button>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="card" data-testid="capsule-sealed">
            <div className="card-title"><h3>Sealed</h3><span className="faint">{data.sealed}</span></div>
            <p className="muted">{data.sealed === 0 ? "None sealed." : `${plural(data.sealed, "capsule")} sealed${data.next_opens_at ? `, next opens ${opensWhen(data.next_opens_at)}` : ""}.`}</p>
          </section>
          <section className="card" data-testid="capsule-fixed">
            <div className="card-title"><h3>Fixed for good</h3><span className="faint">{data.fixed}</span></div>
            {fixed.length === 0 ? <p className="muted">None yet. Three solves on time fix a capsule.</p> : (
              <ul className="capsule-list">
                {fixed.map((c) => (
                  <li key={c.id}>
                    <span className="grow"><b>{c.played_san}</b> on {day(c.played_on)}, now <b>{c.best_san}</b>. <span className="faint">Fixed {day(c.fixed_at!)}.</span></span>
                    <Link to={`/review/${c.game_id}`} className="muted">The game</Link>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}
    </div>
  );
}
