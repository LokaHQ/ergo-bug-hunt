/**
 * kimi_request: caps the Kimi arm's output budget at 131,072 tokens.
 *
 * pi 1.8.0 asks Bedrock for maxTokens 1,041,964 for us.moonshotai.kimi-k3.1, about the whole context window.
 * Bedrock rejects any request whose prompt plus maxTokens overflows the window ("The task request was rejected
 * by the target"), which happened from a prompt of about 8K tokens in the access check on 2026-12-05, so a real
 * run would fail within a few turns. 131,072 matches the Ergo arm and is close to the Claude arms' 128,000.
 * pi has no setting for maxTokens, so this extension sets it in before_provider_request. Requests for any other
 * model pass through unchanged.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const KIMI = "moonshotai.kimi-k3.1";
const MAX_TOKENS = 131072;

export default function (pi: ExtensionAPI) {
	pi.on("before_provider_request", (event) => {
		const payload = event.payload as Record<string, any>;
		if (typeof payload?.modelId !== "string" || !payload.modelId.includes(KIMI)) return undefined;
		return { ...payload, inferenceConfig: { ...payload.inferenceConfig, maxTokens: MAX_TOKENS } };
	});
}
