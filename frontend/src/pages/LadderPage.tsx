import { Check } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { BotAvatar, EmptyArt } from "../components/art";
import { api, type LadderResponse, type LadderRung, type LadderSeason } from "../lib/api";
import "./Ladder.css";

const monthName = (month: string) => {
  const [y, m] = month.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(undefined, { month: "long", year: "numeric", timeZone: "UTC" });
};
const record = (r: LadderRung) => `+${r.wins} =${r.draws} −${r.losses}`;

/** The rating after each rated game, as a line: a small inline SVG like the review's EvalGraph. */
function RatingChart({ points }: { points: number[] }) {
  const w = 600, h = 120, pad = 8;
  const lo = Math.min(...points), hi = Math.max(...points);
  const span = Math.max(hi - lo, 1);
  const x = (i: number) => (i / (points.length - 1)) * w;
  const y = (r: number) => h - pad - ((r - lo) / span) * (h - 2 * pad);
  return (
    <svg className="ladder-chart" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" role="img" aria-label={`Ladder rating over ${points.length} rated games, from ${Math.round(points[0])} to ${Math.round(points[points.length - 1])}`} data-testid="ladder-chart">
      <polyline points={points.map((r, i) => `${x(i).toFixed(1)},${y(r).toFixed(1)}`).join(" ")} className="ladder-chart-line" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

function SeasonCard({ s, current }: { s: LadderSeason; current: boolean }) {
  return (
    <section className="card" data-testid={current ? "ladder-season" : "ladder-past-season"}>
      <div className="card-title"><h3>{monthName(s.month)}</h3><span className="faint">{current ? "This season" : "Season"}</span></div>
      {s.games === 0 ? <p className="faint">No rated games yet this month.</p> : (
        <>
          <p><span className="num">{s.games}</span> rated game{s.games === 1 ? "" : "s"}, <span className="num">{s.wins}</span> win{s.wins === 1 ? "" : "s"}. Peak <span className="num">{Math.round(s.peak!)}</span>.</p>
          {s.best_upset && <p className="muted">Best upset: beat {s.best_upset.bot_name} ({s.best_upset.ladder_elo}) at <span className="num">{Math.round(s.best_upset.rating)}</span>, +{Math.round(s.best_upset.gap)}.</p>}
        </>
      )}
    </section>
  );
}

/** The Ladder: a playing rating from unassisted games against the calibrated bots, the bots as rungs, a rival and monthly seasons. */
export function LadderPage() {
  const [data, setData] = useState<LadderResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.ladder().then(setData).catch((e) => setError(e instanceof Error ? e.message : String(e))); }, []);

  const rating = data?.rating;
  const rival = data?.rival;
  return (
    <div className="stack">
      <div className="page-head"><div><h1>Ladder</h1><p>Every finished game against a rated bot, without hints or takebacks, moves your Ladder rating. Climb the bots one rung at a time.</p></div></div>
      {error && <div className="chip chip-danger">{error}</div>}
      {!data && !error && <p className="faint">Loading…</p>}
      {data && (
        <>
          <section className="card" data-testid="ladder-rating">
            {rating ? (
              <>
                <div className="ladder-headline"><span className="ladder-number num">{Math.round(rating.rating)}{rating.provisional ? "?" : ""}</span><span className="muted">Ladder rating{rating.provisional ? ", provisional" : ""}</span></div>
                {data.history.length > 1 && <RatingChart points={data.history.map((h) => h.rating)} />}
              </>
            ) : (
              <div className="empty"><EmptyArt kind="games" size={56} /><p>Finish a game against a rated bot to get a Ladder rating.</p></div>
            )}
            <p className="faint">Measured against Stockfish at set strengths (12 to 20 games per bot). Not a chess.com or FIDE rating.</p>
          </section>
          {rival && (
            <section className="card row ladder-rival" data-testid="ladder-rival">
              <BotAvatar id={rival.bot.id} tier={rival.bot.tier} size={48} />
              <div className="grow">
                <h3>Your rival: {rival.bot.name} ({rival.ladder_elo})</h3>
                <p className="muted">{rival.wins + rival.draws + rival.losses === 0 ? `You have not played ${rival.bot.name} yet.` : `Your record against ${rival.bot.name}: ${record(rival)}.`} Beat {rival.bot.name} to climb.</p>
              </div>
              <Link to={`/play?bot=${rival.bot.id}`} className="btn btn-primary" data-testid="ladder-rival-play">Play {rival.bot.name}</Link>
            </section>
          )}
          <div className="cards">
            <SeasonCard s={data.season} current />
            {data.past_seasons.map((s) => <SeasonCard key={s.month} s={s} current={false} />)}
          </div>
          <section className="card">
            <div className="card-title"><h3>Rungs</h3><span className="faint">wins, draws, losses</span></div>
            <ul className="ladder-rungs" data-testid="ladder-rungs">
              {data.rungs.map((r) => (
                <li key={r.bot.id} className={rival?.bot.id === r.bot.id ? "rival" : ""}>
                  <BotAvatar id={r.bot.id} tier={r.bot.tier} size={28} />
                  <Link to={`/play?bot=${r.bot.id}`} className="grow"><strong>{r.bot.name}</strong></Link>
                  <span className="num faint">{r.ladder_elo}</span>
                  <span className="num ladder-record">{record(r)}</span>
                  <span className="ladder-beaten" aria-label={r.wins > 0 ? "Beaten" : "Not beaten yet"}>{r.wins > 0 && <Check size={16} />}</span>
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}
