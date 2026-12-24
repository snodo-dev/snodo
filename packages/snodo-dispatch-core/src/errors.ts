export class OpencodeHttpError extends Error {
  readonly status: number;

  constructor(status: number, message?: string) {
    super(message ?? `Opencode request failed with status ${status}`);
    this.name = "OpencodeHttpError";
    this.status = status;
  }
}
