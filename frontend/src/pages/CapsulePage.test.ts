import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Capsule, CapsulesResponse } from "../lib/api";

const capsules = vi.fn<() => Promise<CapsulesResponse>>();
const attempt = vi.fn();
vi.mock("../lib/api", () => ({ api: { capsules: () => capsules() } }));
vi.mock("../lib/puzzleApi", () => ({ puzzleApi: { attempt: (...a: unknown[]) => attempt(...a) } }));
vi.mock("../lib/sound", () => ({ play: () => undefined }));
// The board stands in as one button that plays Qc3-c4.
vi.mock("../components/board/Board", () => ({
  Board: (p: { onMove: (from: string, to: string) => void }) => createElement("button", { "data-testid": "fake-move", onClick: () => p.onMove("c3", "c4") }),
}));

const { CapsulePage } = await import("./CapsulePage");

const NOW = new Date(2026, 11, 21, 9, 0); // 09:00 local time
const at = (hours: number) => new Date(NOW.getTime() + hours * 3_600_000).toISOString();

function capsule(over: Partial<Capsule>): Capsule {
  return {
    id: "mistake-g1-1", fen: "3r2k1/5ppp/8/8/8/2Q5/5PPP/6K1 w - - 0 30", moves: ["c3c7"], solver_color: "white", game_id: "g1", ply: 1,
    played_san: "Qc8", best_san: "Qc7", win_before: 70, win_after: 20, played_on: "2026-12-01 10:00:00", sealed_at: at(-72),
    rung: 0, opens_at: at(9), open: false, fixed: false, fixed_at: null, ...over,
  };
}

function response(c: Capsule): CapsulesResponse {
  return { capsules: [c], open: c.open ? 1 : 0, sealed: c.open || c.fixed ? 0 : 1, fixed: c.fixed ? 1 : 0, total: 1,
    next_opens_at: c.open || c.fixed ? null : c.opens_at, ledger: [] };
}

const show = () => render(createElement(MemoryRouter, null, createElement(CapsulePage)));

describe("CapsulePage", () => {
  beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"] }); vi.setSystemTime(NOW); });
  afterEach(() => { cleanup(); vi.useRealTimers(); capsules.mockReset(); attempt.mockReset(); });

  it("gives the time when the next capsule opens later today", async () => {
    capsules.mockResolvedValue(response(capsule({ opens_at: at(9) })));
    show();
    const open = await screen.findByTestId("capsule-open");
    expect(open.textContent).not.toContain("Nothing opens today");
    expect(open.textContent).toContain("Next capsule opens today at");
    expect(screen.getByTestId("capsule-sealed").textContent).toContain("next opens today at");
  });

  it("says nothing opens today when the next capsule opens on a later day", async () => {
    capsules.mockResolvedValue(response(capsule({ opens_at: at(48) })));
    show();
    expect((await screen.findByTestId("capsule-open")).textContent).toContain("Nothing opens today. Next capsule opens on");
  });

  it("does not give a number of points kept for a move that is not the engine's", async () => {
    const c = capsule({ opens_at: at(-1), open: true });
    capsules.mockResolvedValueOnce(response(c)).mockResolvedValueOnce(response({ ...c, rung: 1, opens_at: at(7 * 24), open: false }));
    attempt.mockResolvedValue({ solved: true });
    show();
    fireEvent.click(await screen.findByTestId("capsule-start"));
    fireEvent.click(screen.getByTestId("fake-move"));
    const verdict = await screen.findByTestId("capsule-verdict");
    expect(verdict.textContent).not.toContain("50 win% points");
    expect(verdict.textContent).toContain("Qc7");
    expect(screen.getByTestId("capsule-rung").textContent).toContain("1 of 3");
  });

  it("shows no rung when the capsules do not load again after an answer", async () => {
    const c = capsule({ opens_at: at(-1), open: true });
    capsules.mockResolvedValueOnce(response(c)).mockRejectedValueOnce(new Error("offline"));
    attempt.mockResolvedValue({ solved: true });
    show();
    fireEvent.click(await screen.findByTestId("capsule-start"));
    fireEvent.click(screen.getByTestId("fake-move"));
    await screen.findByTestId("capsule-verdict");
    await waitFor(() => expect(screen.getByTestId("capsule-play").textContent).toContain("did not load again"));
    expect(screen.queryByTestId("capsule-rung")).toBeNull();
  });
});
