import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { EmptyArt } from "../components/art";
import { SparringCard } from "../components/sparring/SparringCard";
import { api, type SparringPosition } from "../lib/api";

/** Second chances: the turning point of every reviewed game you lost or drew, to play again until it holds. */
export function SparringPage() {
  const [positions, setPositions] = useState<SparringPosition[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.sparring().then((r) => setPositions(r.positions)).catch((e) => setError(e instanceof Error ? e.message : String(e))); }, []);

  return (
    <div className="stack">
      <div className="page-head"><div><h1>Second chances</h1><p>The moment each reviewed game slipped away. Win the positions you were winning, hold the level ones, against a bot near your level. Three successes on different days retire a position.</p></div></div>
      {error && <div className="chip chip-danger">{error}</div>}
      {positions === null && !error && <p className="faint">Loading…</p>}
      {positions?.length === 0 && (
        <div className="card empty"><EmptyArt kind="games" size={56} /><p>Review a game you lost. Its turning point appears here.</p><Link to="/review" className="btn">Game review</Link></div>
      )}
      {positions && positions.length > 0 && <div className="cards">{positions.map((p) => <SparringCard key={p.id} p={p} />)}</div>}
    </div>
  );
}
