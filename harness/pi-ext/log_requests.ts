/**
 * log_requests: records the shape of every Bedrock Converse request pi sends, without changing it.
 *
 * Loaded only by `run.py --toy --log-requests`, after every other extension, so it sees the final payload.
 * Appends one line per request to /tmp/ergo-requests.jsonl in the agent container: model, the fields the arm
 * extensions set, and per message the role and block types, with the size of any reasoning block. It shows
 * whether pi sends a model's reasoning (plain or redacted) back on later turns.
 */
import { appendFileSync } from "node:fs";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

function block(b: Record<string, any>): string {
	if (b.reasoningContent) {
		const r = b.reasoningContent;
		if (r.redactedContent) return `reasoning:redacted(${Object.keys(r.redactedContent).length || r.redactedContent.length})`;
		return `reasoning:text(${r.reasoningText?.text?.length ?? 0}${r.reasoningText?.signature ? ",signed" : ""})`;
	}
	return Object.keys(b)[0] ?? "empty";
}

export default function (pi: ExtensionAPI) {
	let n = 0;
	pi.on("before_provider_request", (event) => {
		const p = event.payload as Record<string, any>;
		const line = {
			request: ++n,
			modelId: p?.modelId,
			inferenceConfig: p?.inferenceConfig,
			additionalModelRequestFields: p?.additionalModelRequestFields,
			messages: (p?.messages ?? []).map((m: any) => `${m.role}: ${(m.content ?? []).map(block).join(", ")}`),
		};
		appendFileSync("/tmp/ergo-requests.jsonl", JSON.stringify(line) + "\n");
		return undefined;
	});
}
