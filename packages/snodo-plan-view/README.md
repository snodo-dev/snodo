# @snodo/plan-view

Private package holding the source of truth for the dashboard plan view. The
dashboard serves flat files from `snodo/web/static`; those copies are generated
from this package and must not be edited directly.

The detail shape and cloud contract are described in the
[plan detail specification](../../docs/specs/plan-detail.md).

Edit the sources in this package, then copy them into `snodo/web/static` with:

```sh
make plan-ui
```

## Files

- `src/index.ts`
- `src/types.ts`
- `src/plan.js`
- `src/plan-d3.js`
- `src/plan-d3.LICENSE.txt`
- `src/plan-layout.js`
- `src/plan-timeline.js`
- `src/plan-render.js`
- `src/plan-legend.js`
- `src/plan-controls.js`
- `src/plan-modal.js`
- `src/plan-live-modal.js`
- `src/plan-facts.js`
- `src/plan-duration.js`
- `src/plan-strip.js`
- `src/plan-now.js`
- `src/plan.css`

The plans list view (`plans.js`, `plans.css`) is not part of this package.

## Host guide

The package has no build step and zero runtime dependencies. Its `main`,
`types` and `exports["."]` all point at `src/index.ts`, so a Vite or Svelte
host can import it directly. Install it by workspace link (for example a
`file:` dependency on `packages/snodo-plan-view`) or by vendoring the package
directory into the host.

Import the module and stylesheet, then mount the view into a container with a
data source the host owns:

```ts
import { mountPlanView } from "@snodo/plan-view";
import "@snodo/plan-view/plan.css";

const handle = mountPlanView(container, {
  project: "example",
  plan: "my-plan",
  source: {
    detail: () => fetchDetail(),
    links: () => fetchLinks(), // optional, used when withLinks is true
    stage: (stage) => fetchStage(stage), // optional, for stage modals
  },
  onSelectPlan: (plan, project) => {
    // optional; defaults to updating location.hash
  },
  withLinks: true,
  autoplay: false,
});

await handle.refresh();
handle.destroy();
```

For an already-loaded payload, `mountDetail` is a convenience that wires a
source returning the current detail and lets the host swap it in place:

```ts
import { mountDetail } from "@snodo/plan-view";

const view = mountDetail(container, detail, { project: "example", plan: "my-plan" });
await view.update(nextDetail);
view.destroy();
```

The optional `stage(stage)` reader receives an object with `kind`, `ref`, and,
for agent stages, `agent`, and returns the stage detail shown in the modal. For
`kind: "agent"` the answer may include an `agent_detail` object with `role`
(`coder` or `validator`), `model`, `runs`, and `duration_seconds`. Each run has
`t`, `phase`, and `outcome`; validator runs also carry `severity`,
`severity_original`, `justification`, `reused`, and `justification_truncated`.
Every value may be null, and a host may leave `agent_detail` out, in which case
the modal shows the stage's events and log. `duration_seconds` is the task's
recorded time for its latest run. Verdict text is not part of the plan detail
payload.

The detail shape is `PlanDetail` from `src/types.ts`: known keys are optional
and extra keys are preserved. It carries the plan name, intent, waves, tasks,
events and related plan state. The optional `recons` key lists reconciled
commits inferred from timing. When `now` is absent the live blocks are omitted. The classic-script modules attach themselves to `window.snodoPlan`;
`src/index.ts` loads them in `plan.js` order and exposes the typed mount
functions. `plan-live-modal.js` is only used by the dashboard Now page and is
not imported by the entry.

## How d3 reaches the page

The package needs no d3 dependency. The entry loads `src/plan-d3.js` first, and
that file sets the global d3 (`globalThis.d3`) that the plan view reads when
it renders. Keep
`src/plan-d3.js` a plain script with no CommonJS or AMD branches so bundlers
keep loading it that way.

## Tests and typecheck

Tests use the Node.js built-in test runner directly on the TypeScript test
files (Node.js 22.18 or newer), with no build step:

```sh
npm test
```

Type-checking:

```sh
npm run typecheck
```
