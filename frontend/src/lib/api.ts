/* The one door to the backend. Every call is typed here so a renamed field fails to compile. */

export interface BotPublic {
  id: string;
  name: string;
  elo: number;
  tier: "beginner" | "intermediate" | "advanced" | "master" | "special" | "specialist";
  tagline: string;
  avatar: string;
  description: string;
  greeting: string;
  personality: { aggression: number; solidity: number; trade_when_ahead: number; favourite_openings: string[] };
  specialty: { kind: "opening" | "middlegame" | "endgame"; key: string; name: string } | null; // generated specialists only
  ladder_elo: number | null; // measured strength (backend/bots/roster.py LADDER_ELO); null: games against this bot are unrated
}

export interface MoveRecord {
  ply: number;
  san: string;
  uci: string;
  fen: string;
  by: "player" | "bot";
  source: string | null;
  eval_cp: number | null;
}

export interface GameState {
  id: string;
  fen: string;
  pgn: string;
  moves: MoveRecord[];
  status: "active" | "finished";
  result: string | null;
  termination: string | null;
  player_color: "white" | "black";
  bot: BotPublic | { id: string; name: string; avatar: string; white_name?: string; black_name?: string };
  coach_mode: boolean;
  rated: boolean; // a Ladder game: finishing it moves the Ladder rating
  assisted: boolean; // a hint or a takeback was used: a win or a draw is then unrated, a loss still counts
  rating_before: number | null; // the Ladder rating the game moved; null when it is not rated or not finished
  rating_after: number | null;
  time_control: string | null;
  start_fen: string | null;
  source: "bot" | "import" | "sparring" | "odds"; // "odds": a game of the odds gauntlet (backend/odds.py SOURCE_ODDS)
  goal: SparringGoal | null; // a sparring game's goal: mirrors GOAL_WIN and GOAL_HOLD in backend/sparring.py
  opening: { eco: string; name: string } | null;
  last_move: [string, string] | null;
  in_check: boolean;
  turn: "w" | "b";
  legal_moves: string[];
  threats: { san: string; uci: string; kind: "capture" | "mate"; gain: number }[];
}

export interface MoveResponse {
  game: GameState;
  player_move: MoveRecord;
  bot_move: MoveRecord | null;
  bot_says: string | null;
  eval_cp: number | null;
  eval_text: string | null;
  guide: string | null; // Guide me: a grounded note on the move in the bot's domain
}

export interface HintResponse {
  move_uci: string;
  move_san: string;
  eval_text: string;
  line_san: string[];
  threats: string[];
}

export type Classification =
  | "brilliant" | "great" | "best" | "excellent" | "good" | "book"
  | "inaccuracy" | "mistake" | "miss" | "blunder" | "forced";

export interface ReviewedMove {
  ply: number;
  move_number: number;
  color: "white" | "black";
  san: string;
  uci: string;
  fen_before: string;
  fen_after: string;
  classification: Classification;
  accuracy: number;
  win_before: number;
  win_after: number;
  cp_loss: number;
  eval_after_cp: number;
  eval_after_text: string;
  best_move_san: string;
  best_move_uci: string;
  best_line_san: string[];
  best_eval_text: string;
  phase: "opening" | "middlegame" | "endgame";
  is_key_moment: boolean;
  note: string;
}

export interface SideSummary {
  /** null when the side made no move: nothing to judge. */
  accuracy: number | null;
  acpl: number | null;
  estimated_rating: number | null;
  counts: Record<Classification, number>;
  phase_accuracy: Record<string, number | null>;
}

export interface GameReport {
  moves: ReviewedMove[];
  white: SideSummary;
  black: SideSummary;
  opening: { eco: string; name: string; last_book_ply: number } | null;
  depth: number;
  result: string | null;
  eval_graph: number[];
  key_moments: number[];
  phase_boundaries: { middlegame: number | null; endgame: number | null };
}

export interface ReviewJob {
  id: string;
  game_id: string;
  status: "queued" | "running" | "done" | "failed";
  progress: { done: number; total: number };
  error: string | null;
  report: GameReport | null;
}

export interface GameSummary {
  id: string;
  created_at: string;
  updated_at: string;
  player_color: "white" | "black";
  bot_id: string | null;
  bot_name: string;
  bot_avatar: string;
  time_control: string;
  status: string;
  result: string | null;
  termination: string | null;
  opening_eco: string | null;
  opening_name: string | null;
  white_name: string | null;
  black_name: string | null;
  source: string;
  goal: SparringGoal | null;
  plies: number;
}

export type SparringGoal = "win" | "hold";

/* A turning point of one of the player's games and its spaced ladder: mirrors backend/sparring.py. */
export interface SparringPosition {
  id: string;
  game_id: string;
  ply: number;
  move_number: number;
  played_san: string;
  best_move_san: string;
  fen: string;
  player_color: "white" | "black";
  goal: SparringGoal;
  win_before: number;
  bot_id: string | null; // the bot of the game it came from
  bot: { id: string; name: string; avatar: string; elo: number }; // the bot near the player's level who plays it again
  rung: number; // 0-3 spaced successes
  retired: boolean;
  attempts: number;
  due_at: string | null; // null once retired
  due: boolean;
}

/* A rung of the odds gauntlet and the player's progress on it: mirrors backend/odds.py rungs(). */
export interface OddsRung {
  key: string;
  label: string;
  fen: string | null; // null: the normal start position (the even game)
  bot: BotPublic;
  greeting: string;
  removed: string[]; // piece letters taken off the bot's side, e.g. ["N", "N"]
  beaten_at: string | null; // the first finished, unassisted win (UTC); null until then
  open: boolean;
}

/* A time capsule: one of the player's mistakes on its spaced ladder; mirrors backend/capsules.py.
   Answers go to puzzleApi.attempt(id, [uci], seconds, "mistakes"): the server judges them. */
export interface Capsule {
  id: string;
  fen: string; // the position before the mistake
  moves: string[]; // the engine's best move, as UCI
  solver_color: "white" | "black";
  game_id: string;
  ply: number;
  played_san: string; // the mistake
  best_san: string;
  win_before: number; // the player's win% before and after the mistake
  win_after: number;
  played_on: string; // the game's date (SQLite UTC text)
  sealed_at: string;
  rung: number; // 0-3 spaced solves
  opens_at: string | null; // null once fixed
  open: boolean;
  fixed: boolean;
  fixed_at: string | null;
}
/* Mirrors backend/routers/capsules.py. ledger: cumulative counts at the end of each month; [] with no capsules. */
export interface CapsulesResponse {
  capsules: Capsule[];
  open: number;
  sealed: number;
  fixed: number;
  total: number;
  next_opens_at: string | null;
  ledger: { month: string; sealed: number; fixed: number }[];
}

/* The Ladder: mirrors backend/routers/ladder.py. */
export interface LadderRung {
  bot: BotPublic;
  ladder_elo: number;
  wins: number;
  draws: number;
  losses: number;
}
export interface LadderSeason {
  month: string; // YYYY-MM, UTC
  games: number;
  wins: number;
  peak: number | null; // null: no rated game this month
  best_upset: { bot_id: string; bot_name: string; ladder_elo: number; rating: number; gap: number } | null;
}
export interface LadderResponse {
  rating: { rating: number; rd: number; provisional: boolean } | null; // null until the first rated game
  history: { at: string; rating: number }[];
  rungs: LadderRung[];
  rival: LadderRung | null; // the lowest unbeaten bot at or above the rating; null when there is none
  season: LadderSeason;
  past_seasons: LadderSeason[];
}

/* "Does it work?" contrast pairs: ContrastSide mirrors WORKS / FAILS in backend/puzzles/contrast.py,
   the shapes mirror backend/routers/contrast.py. The item never says which side is shown. */
export type ContrastSide = "works" | "fails";
export interface ContrastItem {
  id: string; // a hash: it does not name the library puzzle, which would give the side away
  fen: string;
  last_move: string; // the opponent's move, uci, already on the board
  move: string; // the key move, uci
  san: string; // without + or #, the same on both sides
  solver_color: "white" | "black";
  themes: string[]; // motif names
  rating: number;
}
export interface ContrastVerdict {
  correct: boolean;
  side: ContrastSide;
  real: { fen: string; win: number }; // the solver's win% after the key move
  twin: { fen: string; win: number };
  edit: { from: string; to: string };
  last_move: string;
  move: string;
  reasons: string[]; // board facts, then the engine's answer in the twin
  line_san: string[]; // the engine's line in the twin after the key move
  best_san: string;
}
export interface ContrastStats {
  works: { shown: number; played: number } | null; // null: no answer yet on that side
  fails: { shown: number; held: number } | null;
}

export interface Account {
  email: string | null; // null while the player is a guest
  has_password: boolean; // false for a guest or a Google-only account
  google_client_id: string | null; // null when this server has no Google sign-in
}

/* Analytics events and the properties each may carry: mirrors EVENT_PROPS in backend/routers/events.py. */
export interface EventProps {
  "app.opened": { display: "standalone" | "browser" };
  "page.viewed": { page: string };
  "app.installed": Record<string, never>;
}
export type EventName = keyof EventProps;

/* Notes a player leaves on the app: mirrors NOTE_KINDS and NOTE_STATUSES in backend/routers/notes.py. */
export type NoteKind = "bug" | "wrong" | "unclear" | "idea" | "praise";
export type NoteStatus = "open" | "done" | "declined";
export interface NewNote {
  page: string; // the route
  anchor: string; // the nearest heading
  quote: string; // the selected text
  kind: NoteKind;
  note: string;
}
export interface MyNote {
  id: number;
  created: string;
  page: string;
  kind: NoteKind;
  note: string;
  status: NoteStatus;
  resolution: string | null;
  resolved: string | null;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...init });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* no JSON body */
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

const post = <T,>(path: string, body?: unknown) => request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

export const api = {
  account: () => request<Account>("/api/account"),
  signInWithGoogle: (credential: string) => post<{ email: string }>("/api/account/google", { credential }),
  signUp: (email: string, password: string) => post<{ email: string }>("/api/account/signup", { email, password }),
  signIn: (email: string, password: string) => post<{ email: string }>("/api/account/signin", { email, password }),
  changePassword: (current: string, next: string) => post<{ ok: boolean }>("/api/account/password", { current, new: next }),
  requestReset: (email: string) => post<{ ok: boolean }>("/api/account/reset", { email }),
  confirmReset: (token: string, password: string) => post<{ email: string }>("/api/account/reset/confirm", { token, password }),
  signOut: (everywhere = false) => post<{ ok: boolean }>("/api/account/signout", { everywhere }),
  deleteAccount: () => request<{ deleted: boolean }>("/api/account", { method: "DELETE" }),
  leaveNote: (note: NewNote) => post<{ ok: boolean }>("/api/notes", note),
  myNotes: () => request<{ notes: MyNote[] }>("/api/notes/mine"),
  health:() => request<{ ok: boolean; engine: { name: string; kind: string }; openings: number | null; coach: { llm: boolean; provider: string | null; model: string; problem: string | null } }>("/api/health"),
  bots: () => request<{ bots: BotPublic[] }>("/api/bots"),
  newGame: (bot_id: string, player_color: "white" | "black" | "random", coach_mode = false, time_control: string | null = null, fen: string | null = null) =>
    post<GameState>("/api/play/games", { bot_id, player_color, coach_mode, time_control, fen }),
  flag: (id: string) => post<GameState>(`/api/play/games/${id}/flag`),
  game: (id: string) => request<GameState>(`/api/play/games/${id}`),
  games: () => request<{ games: GameSummary[] }>("/api/play/games"),
  move: (id: string, move: string, want_eval = false, want_guide = false) => post<MoveResponse>(`/api/play/games/${id}/move`, { move, want_eval, want_guide }),
  resign: (id: string) => post<GameState>(`/api/play/games/${id}/resign`),
  takeback: (id: string) => post<GameState>(`/api/play/games/${id}/takeback`),
  hint: (id: string) => request<HintResponse>(`/api/play/games/${id}/hint`),
  startReview: (id: string, mode: "quick" | "full" | "deep" = "full") => post<ReviewJob>(`/api/review/games/${id}`, { mode }),
  importPgn: (pgn: string, mode: "quick" | "full" | "deep" = "full") => post<{ game_id: string; job: ReviewJob; white: string; black: string }>("/api/review/import", { pgn, mode }),
  reviewJob: (jobId: string) => request<ReviewJob>(`/api/review/jobs/${jobId}`),
  ladder: () => request<LadderResponse>("/api/ladder"),
  capsules: () => request<CapsulesResponse>("/api/capsules"),
  sparring: () => request<{ positions: SparringPosition[]; due: number }>("/api/sparring/positions"),
  startSparring: (id: string) => post<GameState>(`/api/sparring/positions/${id}/start`),
  odds: () => request<{ rungs: OddsRung[] }>("/api/odds"),
  startOdds: (key: string) => post<GameState>(`/api/odds/${key}/start`),
  review: (gameId: string) => request<{ game_id: string; report: GameReport; game: { moves: MoveRecord[]; pgn: string; player_color: string; bot_id: string | null; white_name: string | null; black_name: string | null; result: string | null } }>(`/api/review/games/${gameId}`),
};
