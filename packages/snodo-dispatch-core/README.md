# @snodo/dispatch-core

Private, framework-free TypeScript library for the Dispatch chat. It will hold
the wire types, the event stream reader, normalisers, the pure chat reducer and
the client factory shared by the orchestrator UI and the snodo-cloud app.

The package has zero runtime dependencies and is private for now; publishing it
is not part of this package's current contract.

## Tests

Tests use the Node.js built-in test runner directly on the TypeScript test files
(Node.js 22.18 or newer, which strips types by default), with no build step:

```sh
npm test
```

Type-checking:

```sh
npm run typecheck
```
