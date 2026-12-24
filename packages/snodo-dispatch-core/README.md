# @snodo/dispatch-core

Private, framework-free TypeScript library for the Dispatch chat: wire types,
the event stream reader, normalisers, the pure chat reducer and the client
factory shared by the orchestrator UI and the snodo-cloud app.

The package has zero runtime dependencies and is private for now; publishing
it is a later decision.

## Browser host with a dashboard proxy

Create a client with the dashboard's base path and a headers function that
returns the page token header. Pass your own `fetch` when the host needs to
wrap it. Then subscribe and feed every event into `reduceEvent` with the
current session id, reloading history when `refresh` is true.

```ts
import { createChatState, createOpencodeClient, reduceEvent } from "@snodo/dispatch-core";

const client = createOpencodeClient({
  basePath: "/api/opencode",
  headers: () => ({ "x-page-token": pageToken }),
  // fetch: (input, init) => hostFetch(input, init),
});

let state = createChatState();
const stop = client.subscribe(
  (event) => {
    const result = reduceEvent(state, event, sessionId);
    state = result.state;
    if (result.refresh) {
      void reloadHistory();
    }
  },
  (connection) => {
    // update the connection badge
  },
);
```

## Host with its own thread routes

When the host serves its own path scheme, pass `routes` built from that scheme
and a headers function that returns an empty record.

```ts
import { createOpencodeClient } from "@snodo/dispatch-core";

const client = createOpencodeClient({
  basePath: "",
  routes: {
    sessions: (projectId, limit) => `/threads?project=${projectId}&limit=${limit}`,
    createSession: () => "/threads",
    session: (sessionId) => `/threads/${sessionId}`,
    messages: (sessionId, limit) => `/threads/${sessionId}/messages?limit=${limit}`,
    prompt: (sessionId) => `/threads/${sessionId}/prompt`,
    interrupt: (sessionId) => `/threads/${sessionId}/interrupt`,
    permissions: (sessionId) => `/threads/${sessionId}/permissions`,
    permissionReply: (sessionId, requestId) =>
      `/threads/${sessionId}/permissions/${requestId}/reply`,
    events: () => "/threads/events",
  },
  headers: () => ({}),
});
```

## Wire facts

Each stream frame is one `data:` line holding a JSON object with `type`,
`data`, and optionally top-level `sessionId` and `delta`. There is no `event:`
line.

The terminal events are `session.execution.succeeded`,
`session.execution.failed`, `session.execution.interrupted`, `session.idle`
and `complete`. A failed run ends with `session.step.failed` followed by
`complete`, whose `data` holds an `error`.

The reducer's `running` flag turns `true` only on `session.execution.started`.
A host whose server never sends that event should set the flag itself when it
sends a prompt.

## Tests and typecheck

Tests use the Node.js built-in test runner directly on the TypeScript test files
(Node.js 22.18 or newer, which strips types by default), with no build step:

```sh
npm test
```

Type-checking:

```sh
npm run typecheck
```
