# @snodo/orchestrator-ui

Source for the web dashboard's orchestrator chat view. It is a small, private
React and Vite package kept apart from the Python code; it builds the chat view
into flat static assets that the dashboard serves from `snodo/web/static`.

## Build

From the repository root:

```sh
make chat-ui
```

Or from this package directory:

```sh
npm install
npm run build
```

The build writes `chat.js` and `chat.css` directly into `snodo/web/static/`
without clearing existing files and without content hashes in the file names.
Those built files are committed and served by the dashboard at
`/static/chat.js` and `/static/chat.css`. The script registers
`window.snodoViews.chat`, the entry point the dashboard shell calls with the
view container.

## Shared dispatch-core library

The shared `@snodo/dispatch-core` library is resolved from the sibling
`packages/snodo-dispatch-core` package through a resolve alias in both
`vite.config.ts` and `tsconfig.json`, so no install step is needed.
After changing UI source, rebuilding the committed chat bundle with the
existing `make chat-ui` target is a separate manual step.
