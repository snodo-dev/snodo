# Guard a model call from an app

`@snodo/guard` lets a Node.js service or Cloudflare Worker check both what a
user asks and what your app returns. Put it around any async call: the guard
runs request validators first, calls your function only if the request is
allowed, then checks the response before returning it. Your app retains control
of its UI, model gateway, and handling of escalations.

## Install

```sh
npm install @snodo/guard
```

The package is an ES module with no runtime dependencies and no Node-only APIs.
It does not make network calls or hold provider keys; supply a completion
function that routes judge prompts through your existing model gateway.

## Write a protocol

Start with [`examples/guard/protocol.yml`](https://github.com/snodo-dev/snodo/blob/main/examples/guard/protocol.yml), which
checks business-card requests and answers. The guard reads the top-level
`validators` and `disagreement_policy`; each validator must declare
`evaluation_phase` (`pre_execute` or `post_execute`), `validator_id`, `criteria`,
and `severity_cap`. Both phases need at least one validator. See the
[protocol reference](protocol.md) for the broader protocol format and
[ADR 065](decisions/065-guard-package-contract.md) for this package's contract.

Validators declaring `tools` are rejected during configuration loading. A
validator tool surface is not provided: an app guard evaluates text and has no
repository to inspect. Keep validators tool-free.

## Call `guard()`

`guard()` takes the protocol object, options with a `complete` function, and an
async function accepting the user's string. The completion function receives a
judge prompt and must return the judge's text response; it should call your own
model gateway and return the model's text, not a parsed object.

```ts
import { guard } from "@snodo/guard";
import protocol from "./protocol.json" with { type: "json" };

const checkRequest = guard(protocol, {
  complete: (prompt) => modelGateway.complete(prompt),
}, async (request: string) => modelGateway.complete(request));

const result = await checkRequest(userMessage);
```

For a Cloudflare Worker, inject a gateway backed by the Worker binding (the
binding name and SDK are application-specific):

```ts
const checkRequest = guard(protocol, {
  complete: async (prompt) => {
    const response = await env.AI.run("@cf/meta/llama-3.1-8b-instruct", {
      prompt,
    });
    return response.response;
  },
}, async (request: string) => {
  const response = await env.AI.run("@cf/meta/llama-3.1-8b-instruct", {
    prompt: request,
  });
  return response.response;
});
```

Adapt the gateway snippets to the response shape of your chosen SDK. Both
functions are asynchronous; `complete` is used for validator judgments, while
the wrapped function is your app's normal model call. Create the wrapper once
per loaded protocol, then invoke it for each request.

## Read the result

The call returns `Promise<GuardResult<Output>>`:

```ts
interface GuardResult<Output = unknown> {
  allowed: boolean;
  output?: Output;
  verdict: "pass" | "warn" | "blocker" | "escalate" | "validator_error";
  reasons: string[];
  phase: "pre_execute" | "post_execute";
}
```

`output` is present only when the wrapped function ran and its output is allowed
through post-execution checks. `reasons` contains validator justifications;
`phase` identifies the phase that produced this result. A basic caller can use
`allowed` as the serving decision and inspect `verdict` and `reasons` for
logging, UI, or escalation workflows:

```ts
if (!result.allowed) {
  return new Response("This request could not be completed.", { status: 422 });
}
return Response.json({ answer: result.output });
```

Handle each verdict according to your application:

| Verdict | Meaning and caller action |
|---|---|
| `pass` | Allowed with no warning. Return `output` to the user. |
| `warn` | Allowed with warning findings in `reasons`. The output is available; decide whether to return it and surface or log the warning. |
| `blocker` | A validator found a blocking issue. Do not serve the answer; show an appropriate refusal or fallback. |
| `escalate` | Policy did not pass and requires human judgment. The guard blocks; route the reasons to your own review flow. There is no built-in authorize/resume path. |
| `validator_error` | A judge failed, timed out, or returned an unreadable verdict. Treat it as unavailable and do not serve the answer. |

## Blocked and errored calls

The guard fails closed. A blocked or escalated pre-execution result returns
without calling your async function. A post-execution block returns no `output`,
even though your function has already run. Judge completion errors and malformed
judge responses become `validator_error` and block rather than being reduced to
a warning. The wrapped function's own rejection is not converted into a guard
result; handle application/model errors in your usual error boundary.

## Relation to the Python engine

The TypeScript package uses the same protocol configuration and disagreement
policy semantics as the Python engine. Both replay shared fixtures generated
from Python's policy evaluator, so policy differences are caught in tests
rather than maintained as separate interpretations. The package adds no
protocol or outcome vocabulary of its own; see [ADR 065](decisions/065-guard-package-contract.md).
