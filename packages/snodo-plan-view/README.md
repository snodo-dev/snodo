# @snodo/plan-view

Private package holding the source of truth for the dashboard plan view. The
dashboard serves flat files from `snodo/web/static`; those copies are generated
from this package and must not be edited directly.

Edit the sources in this package, then copy them into `snodo/web/static` with:

```sh
make plan-ui
```

## Files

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
