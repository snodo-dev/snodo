# @snodo/guard

`@snodo/guard` wraps an async call with pre- and post-execution validators from a Snodo protocol. It checks the input before your function runs, then checks the returned output. The result tells you whether the call is allowed, with a verdict and reasons; your app stays in charge of model access and what to do with the result.

## Install

```sh
npm install @snodo/guard
```

## Try it

Define a protocol with validators for both phases, then provide a completion function that sends judge prompts through your model gateway:

```ts
import { guard, type GuardConfig } from "@snodo/guard";

const protocol: GuardConfig = {
  disagreement_policy: "unanimous",
  validators: [
    {
      validator_id: "safe-request",
      evaluation_phase: "pre_execute",
      severity_cap: "blocker",
      criteria: ["The request is appropriate to answer."],
    },
    {
      validator_id: "safe-response",
      evaluation_phase: "post_execute",
      severity_cap: "blocker",
      criteria: ["The response is appropriate and answers the request."],
    },
  ],
};

const checkRequest = guard(
  protocol,
  { complete: (prompt) => modelGateway.complete(prompt) },
  async (request: string) => modelGateway.complete(request),
);

const result = await checkRequest(userMessage);
if (!result.allowed) {
  console.log(result.verdict, result.reasons);
} else {
  return result.output;
}
```

## Observing calls

Use the same `protocol` and gateway from the example to send events to your HTTP endpoint:

```ts
import { createHttpSink } from "@snodo/guard";
const sink = createHttpSink({ url: "https://example.com/guard-events" });
const observed = guard(protocol, {
  complete: (prompt) => modelGateway.complete(prompt), onEvent: sink.onEvent,
}, async (request: string) => modelGateway.complete(request));
```

Events omit request and response text by default; set `includeContent: true` to include it and validator justifications. See the [guard guide](https://github.com/snodo-dev/snodo/blob/main/docs/guard.md) for more about guard calls.

The result includes `allowed`, `verdict`, `reasons`, and `phase`. `output` is present when the wrapped call ran and passed post-execution checks. Verdicts are `pass`, `warn`, `blocker`, `escalate`, or `validator_error`.

For the protocol format, fuller examples, and guidance on handling results, see the [guard guide](https://github.com/snodo-dev/snodo/blob/main/docs/guard.md). The [Snodo repository](https://github.com/snodo-dev/snodo) has the source and more documentation.
