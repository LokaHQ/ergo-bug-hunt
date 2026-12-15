/**
 * ergo_request: adds the plan's reasoning effort to every Bedrock Converse request for the Ergo arm.
 *
 * pi 1.8.0 sends Ergo no reasoning effort (its catalog entry has no thinkingLevelMap, so `--thinking high`
 * adds nothing). EXPERIMENT_PLAN.md's arm table asks for effort high, so this extension adds it in
 * before_provider_request. Requests for any other model pass through unchanged.
 *
 * The field is the nested OpenAI Responses form, `reasoning: {effort}`. Bedrock's Converse API reads it:
 * an invalid value or "none" returns a ValidationException. It ignores the flat `reasoning_effort` field that
 * the model card's Chat Completions sample uses (access check, 2026-12-05).
 * The Hugging Face card's temperature 1.0 and top_p 0.99 are not set: Bedrock rejects both fields for Ergo.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const ERGO = "amazon.ergo-1.0";

export default function (pi: ExtensionAPI) {
	pi.on("before_provider_request", (event) => {
		const payload = event.payload as Record<string, any>;
		if (typeof payload?.modelId !== "string" || !payload.modelId.includes(ERGO)) return undefined;
		return {
			...payload,
			additionalModelRequestFields: { ...payload.additionalModelRequestFields, reasoning: { effort: "high" } },
		};
	});
}
