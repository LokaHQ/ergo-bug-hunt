/**
 * call_budget: tells the agent how many tool calls it has left and keeps the submission tool open at the limit.
 *
 * The runner's limit is ERGO_TOOL_LIMIT tool calls. Without this extension the runner stopped pi at the limit,
 * so an agent that reached it never submitted (pilot prereg amendment 2026-12-08).
 *
 * 1. Every tool call counts, in the order pi starts them (tool_execution_start), the same calls the runner
 *    counts from tool_execution_end. Calls another tool makes are not counted.
 * 2. Once ERGO_TOOL_WARN_FRACTION of the limit or less is left (25 of 200 by default), each tool result gets a
 *    note with the number of calls left. Nothing changes before that point.
 * 3. Past the limit, every call except the submission tool is blocked with an error result that asks for the
 *    submission. The runner allows a few more turns for it, then stops pi.
 *
 * The submission tool is ERGO_SUBMIT_TOOL, set by the runner: submit_findings in Stage 1, submit_resolution in
 * Stage 2. Loading fails without it, and pi then exits before any model call. (The pilot's version, with its own
 * wording, is call_budget.ts at commit a7d9d2f.)
 *
 * The runner recognizes blocked calls by BLOCK_MARK at the start of the error text.
 *
 * The run's spend limit (prereg amendment 3, 2026-12-10): the runner stops pi when the run has cost
 * ERGO_RUN_SPEND_LIMIT_USD, and before this note an agent that reached it never submitted. The extension cannot see
 * cost, so the runner writes the dollars left to ERGO_SPEND_LEFT_FILE after each model call once the run has cost
 * its warning amount ($8 of $10 by default). While that file holds an amount, each tool result that could carry a
 * tool-call note also gets a note with it. Nothing changes before then, and no call is blocked for spend.
 */

import { readFileSync } from "node:fs";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const SUBMIT = process.env.ERGO_SUBMIT_TOOL ?? "";
if (!SUBMIT) throw new Error("call_budget: ERGO_SUBMIT_TOOL is not set; the runner sets it to the stage's submission tool");
const LIMIT = Number(process.env.ERGO_TOOL_LIMIT ?? "200");
const WARN_FRACTION = Number(process.env.ERGO_TOOL_WARN_FRACTION ?? "0.125");
const WARN_LEFT = Math.ceil(LIMIT * WARN_FRACTION);
const NOTE_MARK = "[Tool-call budget]";
const BLOCK_MARK = "[Tool-call limit reached]";
const SPEND_LIMIT = process.env.ERGO_RUN_SPEND_LIMIT_USD ?? "";
const SPEND_LEFT_FILE = process.env.ERGO_SPEND_LEFT_FILE ?? "";
const SPEND_MARK = "[Spend budget]";

/** The spend note, or "" while the runner has written no amount (or set no file or limit). */
function spendNote(): string {
	if (!SPEND_LEFT_FILE || !SPEND_LIMIT) return "";
	let left: string;
	try {
		left = readFileSync(SPEND_LEFT_FILE, "utf8").trim();
	} catch {
		return "";
	}
	if (!/^\d+\.\d\d$/.test(left)) return "";
	return (
		`${SPEND_MARK} About $${left} of this run's $${SPEND_LIMIT} spend limit is left. When it is used up the run ` +
		`stops at once, and a report not yet submitted through ${SUBMIT} is lost.`
	);
}

let started = 0;
const indexOf = new Map<string, number>();

export default function (pi: ExtensionAPI) {
	pi.on("tool_execution_start", async (event) => {
		if (event.parentToolCallId) return;
		started += 1;
		indexOf.set(event.toolCallId, started);
	});

	pi.on("tool_call", async (event) => {
		if (event.parentToolCallId || event.toolName === SUBMIT) return;
		const index = indexOf.get(event.toolCallId) ?? started;
		if (index <= LIMIT) return;
		return {
			block: true,
			reason:
				`${BLOCK_MARK} All ${LIMIT} tool calls are used, so this call was refused. ` +
				`Call ${SUBMIT} now, in a turn with no other tool calls.`,
		};
	});

	pi.on("tool_result", async (event) => {
		if (event.parentToolCallId) return;
		const index = indexOf.get(event.toolCallId);
		indexOf.delete(event.toolCallId);
		if (index === undefined || event.toolName === SUBMIT || index > LIMIT) return;
		const left = LIMIT - index;
		const notes: string[] = [];
		if (left <= WARN_LEFT)
			notes.push(
				left > 0
					? `${NOTE_MARK} ${left} of ${LIMIT} tool calls left. After that, every tool except ${SUBMIT} is refused.`
					: `${NOTE_MARK} That was your last tool call. Every tool except ${SUBMIT} is now refused: ` +
						`call ${SUBMIT} next, in a turn with no other tool calls.`,
			);
		const spend = spendNote();
		if (spend) notes.push(spend);
		if (!notes.length) return;
		return {
			content: [...event.content, { type: "text", text: `\n\n${notes.join("\n\n")}` }],
			...(event.structuredContent === undefined ? {} : { structuredContent: event.structuredContent }),
		};
	});
}
