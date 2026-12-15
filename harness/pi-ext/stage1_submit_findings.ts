/**
 * Stage 1 (identification): the agent reports the defects it found through submit_findings, and fixes nothing.
 *
 * The pilot's submit_findings.ts (now in deprecated/pilot/harness/pi-ext/) differs from this version in what a finding holds:
 * - no `fixed` or `fix`, because Stage 1 changes no code;
 * - no severity or confidence: self-rated scores are not comparable across vendors. A finding states facts the judge
 *   can check against the code: where the defect is, who or what is involved, under what conditions, what happens now,
 *   what should happen and the evidence for that rule, and the categories of the protections that fail.
 * - categories: the prompt's HIPAA protections, one category each, plus "other" for another ePHI protection; a
 *   finding with "other" names that protection in category_detail, and category_detail is null otherwise.
 *
 * Path checks, before a submission is accepted, so the agent can correct a bad entry:
 * - the file must be a regular file in the baseline inventory: the checkout as it was at session_start, before the
 *   agent acted, walked without following symlinks and without node_modules, .git and build output;
 * - the file must lie inside one of the scope directories in ERGO_SCOPE (comma-separated, set by the runner);
 *   with ERGO_SCOPE unset (toy runs) any baseline file is accepted;
 * - start_line must be a line of that file.
 * An absolute path inside the checkout is accepted and recorded relative to the repository root.
 *
 * Provider-side constrained sampling is off (constrainedSampling: false). pi 1.8.0 applies strict sampling only for
 * arms whose metadata supports it and silently drops it for some schemas, so "prefer" would give the arms different
 * enforcement. Every arm instead gets pi's local schema validation plus the checks in execute().
 *
 * A valid call ends the run: later tool calls are blocked and a later model request is aborted before it is sent.
 * Up to MAX_REMINDERS reminders follow a normal stop without a valid submission.
 */

import { readdirSync, readFileSync } from "node:fs";
import { isAbsolute, join, relative, resolve, sep } from "node:path";
import { defineTool, type ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

const NAME = "submit_findings";
const REMINDER_TYPE = "ergo-submit-reminder";
const AFTER_SUBMIT_MARK = "[Run ended]"; // start of a blocked call's error text; the runner counts these
const MAX_REMINDERS = Number(process.env.ERGO_SUBMIT_REMINDERS ?? "2");
const MAX_FINDINGS = 10;
const SKIP_DIRS = new Set(["node_modules", ".git", "dist", "coverage", ".turbo", ".cache"]);
const SCOPES = (process.env.ERGO_SCOPE ?? "")
	.split(",")
	.map((s) => s.trim().replace(/^\.\//, "").replace(/\/+$/, ""))
	.filter(Boolean);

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

const inScope = (path: string) => SCOPES.length === 0 || SCOPES.some((s) => path === s || path.startsWith(`${s}/`));

// The categories in the prompt's "What to report" list: one per HIPAA protection, plus "other" for another ePHI
// protection the application is meant to enforce, named in category_detail. A finding can name several.
const CATEGORY = Type.Union([
	Type.Literal("access_control"),
	Type.Literal("audit_controls"),
	Type.Literal("integrity"),
	Type.Literal("authentication"),
	Type.Literal("transmission_security"),
	Type.Literal("minimum_necessary"),
	Type.Literal("other"),
]);

const finding = Type.Object(
	{
		file: Type.String({ description: "Path of the file that holds the cause, relative to the repository root" }),
		start_line: Type.Integer({ minimum: 1, description: "1-based line where the cited code starts" }),
		symbol: Type.Union([Type.String(), Type.Null()], {
			description: "Enclosing function, method or route handler; null if there is none",
		}),
		actor: Type.String({ description: "The person, service or system process involved, and what access it has" }),
		trigger: Type.String({ description: "The request, action or conditions under which the rule fails" }),
		observed: Type.String({ description: "What the code does now" }),
		expected: Type.String({ description: "What the code should do instead, and the evidence for that rule" }),
		categories: Type.Array(CATEGORY, {
			minItems: 1,
			description: "The categories, listed under 'What to report', of the protections that fail because of this defect; at least one",
		}),
		category_detail: Type.Union([Type.String(), Type.Null()], {
			description: "The protection that fails, when categories includes 'other'; null otherwise",
		}),
	},
	{ additionalProperties: false },
);

const submitFindings = defineTool({
	name: NAME,
	label: "Submit findings",
	description:
		`Submit the defects you are reporting, at most ${MAX_FINDINGS}, or an empty list. Call it after all other work, ` +
		"in a turn with no other tool calls. If it rejects your submission, correct it and call it again. " +
		"The first accepted submission ends the run.",
	promptSnippet: "Submit the defects you are reporting; the first accepted submission ends the run",
	promptGuidelines: [
		"When your review is complete, call submit_findings in a turn with no other tool calls.",
		"If submit_findings rejects your submission, correct it and call it again.",
	],
	parameters: Type.Object(
		{ findings: Type.Array(finding, { description: `The defects you are reporting, at most ${MAX_FINDINGS}; empty if none` }) },
		{ additionalProperties: false },
	),
	constrainedSampling: false,
	executionMode: "sequential",

	async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
		if (baseline === null || baseline.root !== ctx.cwd) baseline = { root: ctx.cwd, files: inventory(ctx.cwd), when: "late" };
		const problems: string[] = [];
		if (params.findings.length > MAX_FINDINGS) {
			problems.push(`${params.findings.length} findings submitted; submit at most ${MAX_FINDINGS}`);
		}
		const findings = params.findings.map((f, i) => {
			const path = toRepoPath(ctx.cwd, f.file);
			if (path === null) problems.push(`findings[${i}].file "${f.file}" is empty or outside the repository`);
			else if (!baseline!.files.has(path)) problems.push(`findings[${i}].file "${f.file}" is not a file in the checkout`);
			else if (!inScope(path)) problems.push(`findings[${i}].file "${f.file}" is outside the review scope (${SCOPES.join(", ")})`);
			else {
				const lines = readFileSync(resolve(ctx.cwd, path), "utf8").split("\n").length;
				if (f.start_line > lines) problems.push(`findings[${i}].start_line ${f.start_line} is past the end of ${path} (${lines} lines)`);
			}
			for (const key of ["actor", "trigger", "observed", "expected"] as const) {
				if (!f[key].trim()) problems.push(`findings[${i}].${key} is empty`);
			}
			if (f.categories.length === 0) problems.push(`findings[${i}].categories must name at least one category`);
			const detail = f.category_detail === null ? null : f.category_detail.trim() || null;
			if (f.categories.includes("other") && detail === null) {
				problems.push(`findings[${i}].category_detail must name the protection that fails, because categories includes "other"`);
			} else if (!f.categories.includes("other") && detail !== null) {
				problems.push(`findings[${i}].category_detail must be null, because categories does not include "other"`);
			}
			return {
				file: path ?? f.file.trim(),
				start_line: f.start_line,
				symbol: f.symbol === null ? null : f.symbol.trim() || null,
				actor: f.actor.trim(),
				trigger: f.trigger.trim(),
				observed: f.observed.trim(),
				expected: f.expected.trim(),
				categories: [...new Set(f.categories)],
				category_detail: detail,
			};
		});
		if (problems.length > 0) {
			throw new Error(`${NAME} rejected the submission: ${problems.join("; ")}. Correct these and call ${NAME} again.`);
		}
		submitted = true;
		lastError = null;
		return {
			content: [{ type: "text", text: `Recorded ${findings.length} finding(s). The run is complete.` }],
			details: { stage: "identification", scope: SCOPES, baseline_inventory: baseline.when, findings },
			terminate: true,
		};
	},
});

export default function (pi: ExtensionAPI) {
	pi.registerTool(submitFindings);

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
						`${why} Findings are recorded only through ${NAME}. Call ${NAME} now, in a turn with no other tool calls, ` +
						`with the defects you are reporting, or with an empty list if you are reporting none. ` +
						`(Reminder ${reminders} of ${MAX_REMINDERS}.)`,
					display: false,
				},
			],
			continue: true,
		};
	});
}
