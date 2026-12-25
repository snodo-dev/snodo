import "./plan-d3.js";
import "./plan-timeline.js";
import "./plan-layout.js";
import "./plan-modal.js";
import "./plan-duration.js";
import "./plan-strip.js";
import "./plan-render.js";
import "./plan-legend.js";
import "./plan-controls.js";
import "./plan-now.js";
import "./plan-facts.js";
import "./plan.js";

import type {
  PlanDetail,
  PlanViewHandle,
  PlanViewOptions,
  PlanViewSource,
} from "./types.ts";

export type * from "./types.ts";

interface SnodoWindow extends Window {
  snodoPlan: {
    mount(container: Element, options?: PlanViewOptions): PlanViewHandle;
  };
}

function snodoWindow(): SnodoWindow {
  if (typeof window === "undefined") {
    throw new Error("The plan view requires a browser window.");
  }
  return window as SnodoWindow;
}

/** Mount the plan view from a host-provided data source. */
export function mountPlanView(
  container: Element,
  options: PlanViewOptions = {},
): PlanViewHandle {
  return snodoWindow().snodoPlan.mount(container, options);
}

/** Mount the plan view around a single detail, with in-place updates. */
export function mountDetail(
  container: Element,
  detail: PlanDetail,
  options: Omit<PlanViewOptions, "source"> = {},
): { update(detail: PlanDetail): Promise<void>; destroy(): void } {
  let current = detail;
  const source: PlanViewSource = {
    detail: () => current,
  };
  const handle = mountPlanView(container, {
    ...options,
    source,
  });
  return {
    update(next: PlanDetail): Promise<void> {
      current = next;
      return handle.refresh();
    },
    destroy(): void {
      handle.destroy();
    },
  };
}
