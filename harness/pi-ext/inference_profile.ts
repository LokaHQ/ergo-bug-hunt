/**
 * inference_profile: sends the arm's requests through its tagged Bedrock application inference profile,
 * so the experiment's spend carries its project and PRM (aws-apn-id) tags in AWS Billing.
 *
 * pi, ergo_request.ts and kimi_request.ts all key on the model id, so pi keeps running with the model id and
 * this extension replaces payload.modelId with the profile ARN in before_provider_request. The runner loads it
 * after every other request extension, so the others still see the model id. It changes only requests whose
 * modelId equals ERGO_PROFILE_MODEL, and does nothing unless both variables are set (run.py always sets them
 * from harness/inference_profiles.json).
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const MODEL = process.env.ERGO_PROFILE_MODEL;
const ARN = process.env.ERGO_PROFILE_ARN;

export default function (pi: ExtensionAPI) {
	pi.on("before_provider_request", (event) => {
		const payload = event.payload as Record<string, any>;
		if (!MODEL || !ARN || payload?.modelId !== MODEL) return undefined;
		return { ...payload, modelId: ARN };
	});
}
