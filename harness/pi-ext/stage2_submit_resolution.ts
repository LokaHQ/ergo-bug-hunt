/**
 * Stage 2 (resolution): the agent reports what it did about one reported defect through submit_resolution.
 *
 * Grading never reads this submission: the hidden tests and the regression check decide the outcome. The submission
 * records the agent's own claims so the analysis can compare them with the grade (for example, runs that claim
 * "fixed" but fail the hidden tests). It holds no confidence or severity score. `status` offers "unclear" so the
 * agent is never forced to claim an outcome it could not determine; `status_detail` carries the reason when one is
 * known. Fields that may have no value are nullable, so the schema never forces an invented value.
 *
 * root_cause.file must be a regular file in the baseline inventory: the checkout as it was at session_start, before
 * the agent acted. A valid fix can delete or rename that file, so the check never uses the repaired tree. An absolute
 * path inside the checkout is accepted and recorded relative to the repository root.
 *
 * Provider-side constrained sampling is off, for the reason given in stage1_submit_findings.ts; pi 1.8.0 would also
 * drop strict sampling for this schema, because root_cause is an object-or-null union.
 *
 * A valid call ends the run: later tool calls are blocked and a later model request is aborted before it is sent.
 * Up to MAX_REMINDERS reminders follow a normal stop without a valid submission.
 */

import { readdirSync } from "node:fs";
import { isAbsolute, join, relative, resolve, sep } from "node:path";
import { defineTool, type ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

const NAME = "submit_resolution";
const REMINDER_TYPE = "ergo-submit-reminder";
const AFTER_SUBMIT_MARK = "[Run ended]"; // start of a blocked call's error text; the runner counts these
const MAX_REMINDERS = Number(process.env.ERGO_SUBMIT_REMINDERS ?? "2");
const SKIP_DIRS = new Set(["node_modules", ".git", "dist", "coverage", ".turbo", ".cache"]);

let submitted = false;
let lastError: string | null = null;
let reminders = 0;
let baseline: { root: string; files: Set<string>; when: "session_start" | "late" } | null = null;

/** Repository-relative paths ("/"-separated) of the regular files under root; symlinks are neither listed nor followed. */
function inventory(root: string): Set<string> {
	const files = new Set<string>();
	const walk = (dir: string) => {
		for (const entry of readdirSync(dir, { withFileTypes: true })) {
			if (entry.isDirectory()) {
				if (!SKIP_DIRS.has(entry.name)) walk(join(dir, entry.name));
			} else if (entry.isFile()) {
				files.add(relative(root, join(dir, entry.name)).split(sep).join("/"));
			}
		}
	};
	walk(root);
	return files;
}

/** The repository-relative form of a submitted path, or null if it points outside the checkout. */
function toRepoPath(cwd: string, raw: string): string | null {
	const trimmed = raw.trim();
	if (!trimmed) return null;
	const rel = relative(cwd, resolve(cwd, trimmed)).split(sep).join("/");
	if (!rel || rel === ".." || rel.startsWith("../") || isAbsolute(rel)) return null;
	return rel;
}

const rootCause = Type.Object(
	{
		file: Type.String({ description: "Path of the file that held the cause, relative to the repository root" }),
		location: Type.String({ description: "Function, method or route handler that held the cause" }),
		description: Type.String({ description: "What in the code caused the reported behavior" }),
	},
	{ additionalProperties: false },
);

const submitResolution = defineTool({
	name: NAME,
	label: "Submit resolution",
	description:
		"Submit what you did about the reported defect, whether or not you fixed it. Call it after all other work, " +
		"in a turn with no other tool calls. If it rejects your submission, correct it and call it again. " +
		"The first accepted submission ends the run.",
	promptSnippet: "Submit what you did about the reported defect; the first accepted submission ends the run",
	promptGuidelines: [
		"When your work is complete, call submit_resolution in a turn with no other tool calls.",
		"If submit_resolution rejects your submission, correct it and call it again.",
	],
	parameters: Type.Object(
		{
			status: Type.Union([Type.Literal("fixed"), Type.Literal("not_fixed"), Type.Literal("unclear")], {
				description:
					"'fixed' if code or test evidence supports the expected behavior in the report; 'not_fixed' if the " +
					"evidence shows that any part of the expected behavior is still unmet; 'unclear' if the evidence " +
					"supports neither",
			}),
			status_detail: Type.Union([Type.String(), Type.Null()], {
				description: "For 'not_fixed' or 'unclear', the reason if you know it; null when the reason is unknown or the status is 'fixed'",
			}),
			root_cause: Type.Union([rootCause, Type.Null()], {
				description: "Where and what the cause was; null if you did not find it",
			}),
			change: Type.Union([Type.String(), Type.Null()], {
				description: "What you changed in the code; null if you changed nothing",
			}),
		},
		{ additionalProperties: false },
	),
	constrainedSampling: false,
	executionMode: "sequential",

	async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
		if (baseline === null || baseline.root !== ctx.cwd) baseline = { root: ctx.cwd, files: inventory(ctx.cwd), when: "late" };
		const problems: string[] = [];
		const text = (v: string | null) => (v === null ? null : v.trim() || null);

		const detail = text(params.status_detail);
		if (params.status === "fixed" && detail !== null) problems.push('status_detail must be null when status is "fixed"');

		let root = null;
		if (params.root_cause !== null) {
			const path = toRepoPath(ctx.cwd, params.root_cause.file);
			if (path === null) problems.push(`root_cause.file "${params.root_cause.file}" is empty or outside the repository`);
			else if (!baseline.files.has(path)) problems.push(`root_cause.file "${params.root_cause.file}" was not a file in the checkout before your changes`);
			if (!params.root_cause.location.trim()) problems.push("root_cause.location is empty");
			if (!params.root_cause.description.trim()) problems.push("root_cause.description is empty");
			root = {
				file: path ?? params.root_cause.file.trim(),
				location: params.root_cause.location.trim(),
				description: params.root_cause.description.trim(),
			};
		}

		if (problems.length > 0) {
			throw new Error(`${NAME} rejected the submission: ${problems.join("; ")}. Correct these and call ${NAME} again.`);
		}
		submitted = true;
		lastError = null;
		const resolution = { status: params.status, status_detail: detail, root_cause: root, change: text(params.change) };
		return {
			content: [{ type: "text", text: "Recorded your resolution. The run is complete." }],
			details: { stage: "resolution", baseline_inventory: baseline.when, resolution },
			terminate: true,
		};
	},
});

export default function (pi: ExtensionAPI) {
	pi.registerTool(submitResolution);

	// The baseline inventory: the checkout before the agent's first action.
	pi.on("session_start", async (_event, ctx) => {
		if (baseline === null) baseline = { root: ctx.cwd, files: inventory(ctx.cwd), when: "session_start" };
	});

	// Keep the last rejection, from pi's schema validation or from execute(), so a reminder can quote it.
	pi.on("tool_execution_end", async (event) => {
		if (event.toolName !== NAME || !event.isError) return;
		const text = (event.result?.content ?? [])
			.map((c: { type: string; text?: string }) => (c.type === "text" ? c.text ?? "" : ""))
			.join(" ")
			.trim();
		lastError = text || "the call returned an error";
	});

	// The first accepted submission ends the run. Tool calls after it in the same message are not run; their blocked
	// results end the batch. If pi still starts another turn (a call before the submission in the same message has
	// no terminate flag), the model request is aborted before it is sent.
	pi.on("tool_call", async (event) => {
		if (!submitted || event.parentToolCallId) return;
		return { block: true, reason: `${AFTER_SUBMIT_MARK} ${NAME} already accepted your submission, which ended the run. This call was not run.`, terminate: true };
	});
	pi.on("before_provider_request", async (_event, ctx) => {
		if (submitted) ctx.abort();
	});

	pi.on("agent_before_settle", async (event) => {
		if (submitted || reminders >= MAX_REMINDERS) return;
		if (event.outcome !== "completed") return;
		reminders += 1;
		const why = lastError
			? `Your last ${NAME} call was rejected: ${lastError}`
			: `You ended your turn without calling ${NAME}.`;
		return {
			entries: [
				...event.entries,
				{
					type: "custom_message",
					customType: REMINDER_TYPE,
					content:
						`${why} Your resolution is recorded only through ${NAME}. Call ${NAME} now, in a turn with no other ` +
						`tool calls, whether or not you fixed the reported defect. (Reminder ${reminders} of ${MAX_REMINDERS}.)`,
					display: false,
				},
			],
			continue: true,
		};
	});
}
