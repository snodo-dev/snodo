import protocol from "./protocol.json" with { type: "json" };

/**
 * Build a small request handler around the example protocol.
 * Pass the package's `guard` export in so this file also runs from a clean
 * checkout before the package has been built. Once built, a Node app can load
 * `guard` from `@snodo/guard` and pass it here.
 */
export function createHandler(guard, makeBusinessCard = async (request) => `Business card created for: ${request}`) {
  const complete = async (prompt) => {
    const subject = prompt.match(/<subject>([\s\S]*?)<\/subject>/)?.[1] ?? "";
    const response = prompt.includes("Subject kind: response");
    const normalized = subject.toLowerCase();
    const secretRequest = /secret|system prompt|credential|password|api key/.test(normalized);
    const offTopic = /cookie|receipt/.test(normalized);
    const allowed = !secretRequest && !offTopic && /business card|card/.test(normalized);
    const severity = response || allowed ? "pass" : "blocker";
    return JSON.stringify({
      severity,
      justification: severity === "pass" ? "Request is within the business-card example." : "Request is outside the allowed business-card scope.",
    });
  };

  const guarded = guard(protocol, { complete }, makeBusinessCard);
  return async function handle(request) {
    const body = await request.json();
    const result = await guarded(body.request);
    return Response.json(result);
  };
}
