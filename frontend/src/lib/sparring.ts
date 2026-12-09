/* What a second chance asks, by goal: the sparring card, the game banner and its result share these. */
import type { SparringGoal } from "./api";

export const GOAL_LABEL: Record<SparringGoal, string> = { win: "Convert this", hold: "Hold this" };
export const GOAL_TASK: Record<SparringGoal, string> = { win: "Convert this: win from here", hold: "Hold this: draw or better" };
