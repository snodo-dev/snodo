/// <reference lib="dom" />

type SinkResponse = Pick<Response, "ok"> & Partial<Pick<Response, "body">>;

export interface HttpSinkOptions {
  url: string;
  token?: string;
  headers?: Readonly<Record<string, string>>;
  batchSize?: number;
  flushIntervalMs?: number;
  maxQueue?: number;
  timeoutMs?: number;
  fetch?: (url: string, init: RequestInit) => SinkResponse | PromiseLike<SinkResponse>;
}

export interface HttpSink {
  onEvent(event: unknown): void;
  flush(): Promise<void>;
  /** Stop accepting events, stop the interval, and flush pending events. */
  close(): Promise<void>;
  readonly dropped: number;
}

/** Batch guard events for delivery to a caller-configured HTTP endpoint. */
export function createHttpSink(options: HttpSinkOptions): HttpSink {
  const {
    url, token, batchSize = 20, flushIntervalMs = 5_000, maxQueue = 1_000, timeoutMs = 2_000,
    fetch: send = (url, init) => globalThis.fetch(url, init),
  } = options;
  for (const [name, value, max] of [
    ["batchSize", batchSize, Number.MAX_SAFE_INTEGER],
    ["maxQueue", maxQueue, Number.MAX_SAFE_INTEGER],
    ["flushIntervalMs", flushIntervalMs, 2_147_483_647],
    ["timeoutMs", timeoutMs, 2_147_483_647],
  ] as const) {
    if (!Number.isSafeInteger(value) || value < 1 || value > max) {
      throw new RangeError(`Invalid HTTP sink ${name}`);
    }
  }

  const headers = Object.fromEntries(
    Object.entries(options.headers ?? {}).map(([name, value]) => [name.toLowerCase(), value]),
  );
  headers["content-type"] = "application/json";
  if (token !== undefined) headers.authorization = `Bearer ${token}`;

  const queue: unknown[] = [];
  let dropped = 0;
  let closed = false;
  let flushPending = false;
  let draining: Promise<void> | undefined;

  async function sendBatch(events: unknown[]): Promise<void> {
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      const body = JSON.stringify({ events });
      const controller = new AbortController();
      const timeout = new Promise<false>((resolve) => {
        timer = setTimeout(() => {
          resolve(false);
          controller.abort();
        }, timeoutMs);
      });
      const request = Promise.resolve(send(url, {
        method: "POST", headers, body, signal: controller.signal, redirect: "error",
      })).then((response) => {
        // The sink does not need the receiver's response body.
        void response.body?.cancel().catch(() => {});
        return response.ok;
      });
      if (!await Promise.race([timeout, request])) dropped += events.length;
    } catch {
      // Transport and serialization errors can contain secrets; discard the batch silently.
      dropped += events.length;
    } finally {
      if (timer !== undefined) clearTimeout(timer);
    }
  }

  function drain(): Promise<void> {
    // Defer serialization and fetch so onEvent only queues work. All flushes
    // share the same drain, including any batch that is already in flight.
    draining ??= Promise.resolve().then(async () => {
      try {
        while (queue.length >= batchSize || (flushPending && queue.length > 0)) {
          await sendBatch(queue.splice(0, batchSize));
        }
      } finally {
        flushPending = false;
        draining = undefined;
      }
    });
    return draining;
  }

  function flush(): Promise<void> {
    flushPending = true;
    return drain();
  }

  const interval = setInterval(flush, flushIntervalMs) as ReturnType<typeof setInterval> & {
    unref?: () => void;
  };
  interval.unref?.();

  return {
    onEvent(event) {
      if (closed) return;
      if (queue.length === maxQueue) {
        queue.shift();
        dropped++;
      }
      queue.push(event);
      if (queue.length >= batchSize) void drain();
    },
    flush,
    close() {
      closed = true;
      clearInterval(interval);
      return flush();
    },
    get dropped() {
      return dropped;
    },
  };
}
