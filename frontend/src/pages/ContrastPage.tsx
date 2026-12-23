import { Chess } from "chess.js";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Board } from "../components/board/Board";
import type { ContrastItem, ContrastStats, ContrastVerdict } from "../lib/api";
import { checkSquare } from "../lib/chess/game";
import { START_FEN } from "../lib/chess/types";
import { play as playSound } from "../lib/sound";
import { puzzleApi } from "../lib/puzzleApi";
import "./Contrast.css";

const SET_LENGTH = 20;
const VIEW_ONLY = { color: "none" as const, dests: new Map<string, string[]>() };
const NO_COUNTS = { worksShown: 0, worksPlayed: 0, failsShown: 0, failsHeld: 0 };

const squares = (uci: string): [string, string] => [uci.slice(0, 2), uci.slice(2, 4)];
const keyArrow = (uci: string) => [{ orig: uci.slice(0, 2), dest: uci.slice(2, 4), brush: "green" as const }];
const ratio = (n: number, of: number) => (of ? `${n} of ${of}` : "none shown");

/** "Does it work?": a forcing move is shown; the player says whether to play it, then sees its twin. */
export function ContrastPage() {
  const [item, setItem] = useState<ContrastItem | null>(null);
  const [verdict, setVerdict] = useState<ContrastVerdict | null>(null);
  const [pending, setPending] = useState(false); // an answer is on its way: a second tap must not send another
  const [counts, setCounts] = useState(NO_COUNTS);
  const [answered, setAnswered] = useState(0);
  const [summary, setSummary] = useState<ContrastStats | null>(null);
  const [error, setError] = useState<string | null>(null);
  const shownAt = useRef(0);

  const next = useCallback(() => {
    puzzleApi.contrastNext().then((it) => {
      setItem(it);
      setVerdict(null);
      setError(null);
      shownAt.current = performance.now();
    }).catch((e: Error) => setError(e.message));
  }, []);
  useEffect(next, [next]);

  const answer = (playIt: boolean) => {
    if (!item || verdict || pending) return;
    setPending(true);
    puzzleApi.contrastAnswer(item.id, item.fen, playIt, (performance.now() - shownAt.current) / 1000).then((v) => {
      setVerdict(v);
      setAnswered((n) => n + 1);
      setCounts((c) => v.side === "works"
        ? { ...c, worksShown: c.worksShown + 1, worksPlayed: c.worksPlayed + (playIt ? 1 : 0) }
        : { ...c, failsShown: c.failsShown + 1, failsHeld: c.failsHeld + (playIt ? 0 : 1) });
      playSound(v.correct ? "correct" : "wrong");
    }).catch((e: Error) => setError(e.message)).finally(() => setPending(false));
  };

  const onNext = () => {
    if (answered < SET_LENGTH) return next();
    puzzleApi.contrastStats().then(setSummary).catch((e: Error) => setError(e.message));
  };
  const again = () => { setSummary(null); setCounts(NO_COUNTS); setAnswered(0); next(); };

  const highlights = verdict ? [{ square: verdict.edit.from, brush: "yellow" as const }, { square: verdict.edit.to, brush: "blue" as const }] : [];
  const side = (fen: string, works: boolean, win: number) => (
    <figure className={`contrast-side ${works ? "works" : "fails"}`}>
      <Board fen={fen} orientation={item!.solver_color} movable={VIEW_ONLY} lastMove={squares(verdict!.last_move)}
        check={checkSquare(new Chess(fen))} shapes={keyArrow(verdict!.move)} highlights={highlights} />
      <figcaption><strong>{works ? "It works" : "It fails"}</strong> <span className="num">win chance {Math.round(win)}%</span></figcaption>
    </figure>
  );

  return (
    <div className="board-page contrast" data-testid="contrast">
      <div className="board-col">
        {verdict && item ? (
          <div className="contrast-reveal" data-testid="contrast-reveal">
            {side(verdict.real.fen, true, verdict.real.win)}
            {side(verdict.twin.fen, false, verdict.twin.win)}
          </div>
        ) : item ? (
          <Board fen={item.fen} orientation={item.solver_color} movable={VIEW_ONLY} lastMove={squares(item.last_move)}
            check={checkSquare(new Chess(item.fen))} shapes={keyArrow(item.move)} />
        ) : <Board fen={START_FEN} />}
      </div>

      <aside className="side-col">
        <div className="card contrast-card">
          <h2>Does it work?</h2>
          {summary ? (
            <div data-testid="contrast-summary">
              <p>Played it when it works: <b className="num">{ratio(counts.worksPlayed, counts.worksShown)}</b></p>
              <p>Held back when it fails: <b className="num">{ratio(counts.failsHeld, counts.failsShown)}</b></p>
              <p className="faint">Your last 200 answers: {summary.works || summary.fails
                ? `played ${ratio(summary.works?.played ?? 0, summary.works?.shown ?? 0)} that work, held back ${ratio(summary.fails?.held ?? 0, summary.fails?.shown ?? 0)} that fail.`
                : "no answers yet."}</p>
              <div className="row">
                <button className="btn btn-primary" onClick={again}>Another set</button>
                <Link className="btn" to="/puzzles">Back to puzzles</Link>
              </div>
            </div>
          ) : item && (
            <>
              <p className="muted">{item.solver_color === "white" ? "White" : "Black"} to play. Does <b>{item.san}</b> win here? <span className="faint num">{Math.min(answered + (verdict ? 0 : 1), SET_LENGTH)}/{SET_LENGTH}</span></p>
              {item.themes.length > 0 && <div className="row">{item.themes.map((t) => <span key={t} className="chip">{t}</span>)}</div>}
              {verdict ? (
                <>
                  <p className={`contrast-verdict ${verdict.correct ? "right" : "wrong"}`}><strong>{verdict.correct ? "Right." : "Not quite."}</strong> This was the position where it {verdict.side === "works" ? "works" : "fails"}.</p>
                  <ul className="contrast-reasons">{verdict.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
                  {verdict.line_san.length > 0 && <p className="faint">Line in the twin after {item.san}: {verdict.line_san.join(" ")}</p>}
                  <button className="btn btn-primary btn-lg" onClick={onNext} data-testid="contrast-next">{answered < SET_LENGTH ? "Next" : "See the set"}</button>
                </>
              ) : (
                <div className="contrast-answers">
                  <button className="btn btn-primary btn-lg" onClick={() => answer(true)} disabled={pending} data-testid="contrast-play">Play it</button>
                  <button className="btn btn-lg" onClick={() => answer(false)} disabled={pending} data-testid="contrast-skip">Don’t</button>
                </div>
              )}
            </>
          )}
          {error && <span className="chip chip-danger">{error}</span>}
        </div>
      </aside>
    </div>
  );
}
