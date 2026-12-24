export interface SessionLocation {
  directory: string;
}

export interface SessionTime {
  created: number;
  updated: number;
  archived?: number | null;
}

export type SessionMetadata = Record<string, unknown>;

export interface Session {
  id: string;
  projectID: string;
  title: string;
  metadata: SessionMetadata;
  location: SessionLocation;
  time: SessionTime;
}

export interface SessionCreateRequest {
  title: string;
  metadata: SessionMetadata;
  location: SessionLocation;
}

export interface SessionUpdateRequest {
  title?: string;
  metadata?: SessionMetadata;
  archived?: boolean;
}

export interface MessageTime {
  created: number;
  completed?: number;
}

export interface MessageError {
  message: string;
  name?: string;
  [key: string]: unknown;
}

export interface MessageRetry {
  attempt: number;
  error: string;
}

export interface TextPart {
  type: "text";
  text: string;
}

export interface ReasoningPart {
  type: "reasoning";
  text: string;
}

export type ToolStatus = "streaming" | "running" | "completed" | "error";

export interface ToolContent {
  type: "text";
  text: string;
}

export interface ToolState {
  status: ToolStatus;
  input: unknown;
  content: ToolContent[];
  error?: MessageError | null;
}

export interface ToolPart {
  type: "tool";
  id: string;
  name: string;
  state: ToolState;
}

export type Part = TextPart | ReasoningPart | ToolPart;

export interface UserMessage {
  id: string;
  type: "user";
  text: string;
  time: MessageTime;
}

export interface ModelRef {
  id: string;
  providerID: string;
  variant?: string;
}

export interface AssistantMessage {
  id: string;
  type: "assistant";
  agent?: string;
  model?: ModelRef;
  content: Part[];
  time: MessageTime;
  error?: MessageError | string | null;
  retry?: MessageRetry | null;
  finish?: string | null;
}

export type Message = UserMessage | AssistantMessage;

export interface PermissionRequest {
  id: string;
  sessionID: string;
  action: string;
  resources: string[];
  message?: string;
}

export type PermissionDecision = "once" | "always" | "reject";

export interface OpencodeEvent<
  TType extends string = string,
  TData = unknown,
> {
  type: TType;
  data: TData;
  sessionId?: string;
  delta?: string;
}

export type OpencodeMessage = Message;
export type OpencodeSession = Session;

export interface SessionDeltaData {
  sessionID: string;
  assistantMessageID: string;
  ordinal: number;
  delta: string;
}

export interface PermissionRepliedData {
  sessionID: string;
  requestID: string;
}

export type ConnectionState = "connecting" | "open" | "reconnecting" | "closed";

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export type HeadersProvider = () =>
  | Record<string, string>
  | Promise<Record<string, string>>;
