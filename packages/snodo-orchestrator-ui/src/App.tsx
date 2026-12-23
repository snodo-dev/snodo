import { Component, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  AssistantRuntimeProvider,
  ComposerPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  useAuiState,
  type ReasoningMessagePartProps,
  type ToolCallMessagePartProps,
} from "@assistant-ui/react";
import { MarkdownTextPrimitive } from "@assistant-ui/react-markdown";
import remarkGfm from "remark-gfm";
import {
  ChatApiClient,
  isStaleTokenError,
  STALE_TOKEN_MESSAGE,
  sessionRole,
  type ChatEvent,
  type ChatStatus,
  type DashboardProject,
  type PermissionDecision,
  type PermissionRequest,
  type Project,
  type Session,
} from "./api";
import { AskForm, usePendingQuestions } from "./AskForm";
import { ModelPicker, useModelChoices } from "./ModelPicker";
import { RenameField } from "./RenameField";
import { isPlaceholderTitle, titleFromPrompt } from "./titles";
import { useChat, type ChatEventSubscriber } from "./useChat";
import "./chat.css";

const SESSION_REFRESH_INTERVAL_MS = 5000;
const TOOL_TEXT_LIMIT = 4000;

const SESSION_LIST_EVENT_TYPES = new Set([
  "session.created",
  "session.archived",
  "session.unarchived",
  "session.renamed",
  "session.metadata.updated",
  "session.idle",
]);

function isSessionListEvent(eventType: string): boolean {
  return (
    SESSION_LIST_EVENT_TYPES.has(eventType) ||
    eventType.startsWith("session.execution.")
  );
}

function errorMessage(caught: unknown): string {
  if (caught instanceof Error) {
    return caught.message;
  }
  if (typeof caught === "string") {
    return caught;
  }
  return "Request failed";
}

function statusWithoutToken(status: ChatStatus): ChatStatus {
  return {
    opencode: status.opencode,
    running: status.running,
    project: status.project,
    page_token: "",
  };
}

function normalizeDirectory(directory: string): string {
  let normalized = directory.replace(/\\/g, "/");
  while (normalized.length > 1 && normalized.endsWith("/")) {
    normalized = normalized.slice(0, -1);
  }
  return normalized;
}

function sessionTitle(session: Session): string {
  const title = session.title.trim();
  if (
    title.length === 0 ||
    /^untitled$/i.test(title) ||
    /^new session$/i.test(title) ||
    /^new chat$/i.test(title) ||
    /^opencode session$/i.test(title)
  ) {
    return "(untitled)";
  }
  return title;
}

function ageLabel(timestamp: number): string {
  if (!Number.isFinite(timestamp)) {
    return "";
  }
  const seconds = Math.max(0, Math.floor((Date.now() - timestamp) / 1000));
  if (seconds < 60) {
    return "just now";
  }
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) {
    return `${minutes}m ago`;
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return `${hours}h ago`;
  }
  const days = Math.floor(hours / 24);
  if (days < 30) {
    return `${days}d ago`;
  }
  const months = Math.floor(days / 30);
  return `${months}mo ago`;
}

function lastTwoDirectorySegments(directory: string): string {
  const parts = directory.split(/[\\/]+/).filter((part) => part.length > 0);
  return parts.slice(-2).join("/");
}

function truncateText(text: string): string {
  if (text.length <= TOOL_TEXT_LIMIT) {
    return text;
  }
  return `${text.slice(0, TOOL_TEXT_LIMIT)}\n… (${text.length - TOOL_TEXT_LIMIT} more characters)`;
}

function stringifyValue(value: unknown): string {
  if (typeof value === "string") {
    return value;
  }
  if (value === undefined) {
    return "";
  }
  try {
    const json = JSON.stringify(value, null, 2);
    return json ?? String(value);
  } catch {
    return String(value);
  }
}

function messageErrorText(value: unknown): string | null {
  if (value === undefined || value === null) {
    return null;
  }
  if (typeof value === "string") {
    return value.length > 0 ? value : null;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return stringifyValue(value);
}

function MarkdownImage({ alt }: { alt?: string | null }) {
  return (
    <span className="chat-markdown-label">
      {alt && alt.length > 0 ? `[image: ${alt}]` : "[image]"}
    </span>
  );
}

const MARKDOWN_COMPONENTS = {
  img: MarkdownImage,
};

function MarkdownText() {
  return (
    <MarkdownTextPrimitive
      remarkPlugins={[remarkGfm]}
      className="chat-markdown"
      components={MARKDOWN_COMPONENTS}
    />
  );
}

function ReasoningText({ text }: ReasoningMessagePartProps) {
  return <div className="chat-reasoning">{text}</div>;
}

function toolStatus(
  props: ToolCallMessagePartProps,
): "streaming" | "running" | "completed" | "error" {
  if (props.isError) {
    return "error";
  }
  if (props.status?.type === "incomplete") {
    return "error";
  }
  if (props.result !== undefined) {
    return "completed";
  }
  if (props.status?.type === "running") {
    return "running";
  }
  return "streaming";
}

function ToolCallBox(props: ToolCallMessagePartProps) {
  const status = toolStatus(props);
  const argsText =
    props.argsText.trim().length > 0
      ? props.argsText
      : stringifyValue(props.args);
  const resultText =
    props.result === undefined ? null : stringifyValue(props.result);
  return (
    <div className="chat-tool-call">
      <div className="chat-tool-header">
        <span className="chat-tool-name">{props.toolName || "tool"}</span>
        <span className={`chat-tool-status chat-tool-status-${status}`}>
          {status}
        </span>
      </div>
      <div className="chat-tool-body">
        {argsText.length > 0 ? (
          <>
            <span className="chat-tool-label">Arguments</span>
            <pre className="chat-tool-args">{truncateText(argsText)}</pre>
          </>
        ) : null}
        {resultText !== null ? (
          <>
            <span className="chat-tool-label">
              {props.isError ? "Error" : "Result"}
            </span>
            <pre
              className={props.isError ? "chat-tool-error" : "chat-tool-result"}
            >
              {truncateText(resultText)}
            </pre>
          </>
        ) : null}
      </div>
    </div>
  );
}

const MESSAGE_COMPONENTS = {
  Text: MarkdownText,
  Reasoning: ReasoningText,
  tools: { Fallback: ToolCallBox },
};

function ErrorBox({
  message,
  onDismiss,
}: {
  message: string | null;
  onDismiss: () => void;
}) {
  if (message === null || message.length === 0) {
    return null;
  }
  return (
    <div className="chat-error-box" role="alert">
      <span>
        <strong>Error:</strong> {message}
      </span>
      <button
        type="button"
        className="chat-error-dismiss"
        onClick={onDismiss}
      >
        Dismiss
      </button>
    </div>
  );
}

interface ThreadBoundaryProps {
  resetKey: string;
  children: ReactNode;
}

interface ThreadBoundaryState {
  failure: string | null;
}

/** Keeps a message the page cannot draw from blanking the whole tab. */
class ThreadBoundary extends Component<ThreadBoundaryProps, ThreadBoundaryState> {
  state: ThreadBoundaryState = { failure: null };

  static getDerivedStateFromError(error: unknown): ThreadBoundaryState {
    return { failure: error instanceof Error ? error.message : String(error) };
  }

  componentDidUpdate(previous: ThreadBoundaryProps): void {
    if (previous.resetKey !== this.props.resetKey && this.state.failure !== null) {
      this.setState({ failure: null });
    }
  }

  render(): ReactNode {
    if (this.state.failure === null) {
      return this.props.children;
    }
    return (
      <div className="chat-main">
        <div className="chat-error-box" role="alert">
          <span>
            <strong>This conversation could not be drawn:</strong> {this.state.failure}
          </span>
          <button
            type="button"
            className="chat-error-dismiss"
            onClick={() => this.setState({ failure: null })}
          >
            Try again
          </button>
        </div>
      </div>
    );
  }
}

interface StartPanelProps {
  status: ChatStatus | null;
  projects: DashboardProject[];
  selectedProject: string;
  model: string;
  starting: boolean;
  onProjectChange: (project: string) => void;
  onModelChange: (model: string) => void;
  onStart: () => void;
}

function StartPanel({
  status,
  projects,
  selectedProject,
  model,
  starting,
  onProjectChange,
  onModelChange,
  onStart,
}: StartPanelProps) {
  if (status === null) {
    return (
      <div className="chat-start-panel">
        <h1 className="chat-start-title">Dispatch</h1>
        <p className="chat-status-message">Checking opencode...</p>
      </div>
    );
  }

  const { opencode } = status;
  if (!opencode.found || !opencode.supported) {
    const message =
      opencode.message.trim().length > 0
        ? opencode.message
        : opencode.found
          ? "This opencode version is not supported."
          : "opencode was not found.";
    return (
      <div className="chat-start-panel">
        <h1 className="chat-start-title">Dispatch</h1>
        <p className="chat-start-message">{message}</p>
      </div>
    );
  }

  return (
    <div className="chat-start-panel">
      <h1 className="chat-start-title">Dispatch</h1>
      <form
        className="chat-start-form"
        onSubmit={(event) => {
          event.preventDefault();
          onStart();
        }}
      >
        <div className="chat-start-fields">
          <label className="chat-field">
            <span className="chat-label">Project</span>
            <select
              className="chat-project-select"
              value={selectedProject}
              disabled={starting || projects.length === 0}
              onChange={(event) => onProjectChange(event.target.value)}
            >
              {projects.length === 0 ? (
                <option value="">No projects found</option>
              ) : null}
              {projects.map((project) => (
                <option key={project.path} value={project.name}>
                  {project.name}
                </option>
              ))}
            </select>
          </label>
          <label className="chat-field">
            <span className="chat-label">Model (optional)</span>
            <input
              className="chat-input"
              type="text"
              value={model}
              placeholder="Use opencode's default model"
              disabled={starting}
              onChange={(event) => onModelChange(event.target.value)}
            />
          </label>
        </div>
        <p className="chat-start-notice">
          Experimental: opencode support is experimental. The server runs for
          one project and stops when you stop it or close the dashboard.
        </p>
        <div className="chat-start-actions">
          <button
            type="submit"
            className="chat-button chat-button-primary"
            disabled={starting || selectedProject.length === 0}
          >
            {starting ? "Starting..." : "Start"}
          </button>
        </div>
      </form>
    </div>
  );
}

function SessionRow({
  session,
  active,
  onSelect,
  onArchive,
  onRename,
}: {
  session: Session;
  active: boolean;
  onSelect: () => void;
  onArchive: () => void;
  onRename: (title: string) => void;
}) {
  const [renaming, setRenaming] = useState(false);
  const role = sessionRole(session);
  const age = ageLabel(session.time.updated);
  const path =
    role === "coder"
      ? lastTwoDirectorySegments(session.location.directory)
      : null;
  return (
    <div className={`chat-session${active ? " chat-session-active" : ""}`}>
      {renaming ? (
        <RenameField
          className="chat-rename-input"
          label="Session name"
          value={session.title}
          onSave={(title) => {
            setRenaming(false);
            onRename(title);
          }}
          onCancel={() => setRenaming(false)}
        />
      ) : (
      <button
        type="button"
        className="chat-session-main"
        aria-current={active ? "true" : undefined}
        onClick={onSelect}
        onDoubleClick={role !== "coder" ? () => setRenaming(true) : undefined}
      >
        <span className="chat-session-title">{sessionTitle(session)}</span>
        <span className="chat-session-meta">
          <span className="chat-session-age">{age}</span>
          {path !== null && path.length > 0 ? (
            <span className="chat-session-path">{path}</span>
          ) : null}
        </span>
      </button>
      )}
      {role !== "coder" && !renaming ? (
        <button
          type="button"
          className="chat-session-rename"
          title="Rename session"
          onClick={() => setRenaming(true)}
        >
          Rename
        </button>
      ) : null}
      {role !== "coder" ? (
        <button
          type="button"
          className="chat-session-archive"
          title="Archive session"
          onClick={onArchive}
        >
          Archive
        </button>
      ) : null}
    </div>
  );
}

function SessionGroup({
  title,
  sessions,
  selectedSessionID,
  onSelectSession,
  onArchiveSession,
  onRenameSession,
  showEmpty,
}: {
  title: string;
  sessions: Session[];
  selectedSessionID: string | null;
  onSelectSession: (sessionID: string) => void;
  onArchiveSession: (session: Session) => void;
  onRenameSession: (session: Session, title: string) => void;
  showEmpty: boolean;
}) {
  return (
    <section className="chat-session-group">
      <h3 className="chat-session-group-title">{title}</h3>
      {sessions.length === 0 && showEmpty ? (
        <p className="chat-session-empty">No sessions.</p>
      ) : null}
      {sessions.map((session) => (
        <SessionRow
          key={session.id}
          session={session}
          active={session.id === selectedSessionID}
          onSelect={() => onSelectSession(session.id)}
          onArchive={() => onArchiveSession(session)}
          onRename={(title) => onRenameSession(session, title)}
        />
      ))}
    </section>
  );
}

interface SessionSidebarProps {
  projects: Project[];
  selectedProjectID: string | null;
  onSelectProject: (projectID: string) => void;
  onNewSession: () => void;
  creating: boolean;
  sessions: Session[];
  selectedSessionID: string | null;
  onSelectSession: (sessionID: string) => void;
  onArchiveSession: (session: Session) => void;
  onRenameSession: (session: Session, title: string) => void;
  version: string;
  onStop: () => void;
  stopping: boolean;
  notice: string | null;
}

function SessionSidebar({
  projects,
  selectedProjectID,
  onSelectProject,
  onNewSession,
  creating,
  sessions,
  selectedSessionID,
  onSelectSession,
  onArchiveSession,
  onRenameSession,
  version,
  onStop,
  stopping,
  notice,
}: SessionSidebarProps) {
  const groups = useMemo(() => {
    const orchestrator: Session[] = [];
    const coder: Session[] = [];
    const other: Session[] = [];
    for (const session of sessions) {
      const role = sessionRole(session);
      if (role === "orchestrator") {
        orchestrator.push(session);
      } else if (role === "coder") {
        coder.push(session);
      } else {
        other.push(session);
      }
    }
    return { orchestrator, coder, other };
  }, [sessions]);

  return (
    <aside className="chat-sidebar">
      <div className="chat-sidebar-header">
        <h2 className="chat-sidebar-title">Dispatch</h2>
        <div className="chat-sidebar-controls">
          <label className="chat-field">
            <span className="chat-label">Project</span>
            <select
              className="chat-project-select"
              value={selectedProjectID ?? ""}
              disabled={projects.length === 0}
              onChange={(event) => onSelectProject(event.target.value)}
            >
              {projects.length === 0 ? (
                <option value="">No opencode projects</option>
              ) : null}
              {selectedProjectID === null && projects.length > 0 ? (
                <option value="">Select a project</option>
              ) : null}
              {projects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.canonical}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="chat-new-button"
            disabled={creating || selectedProjectID === null}
            onClick={onNewSession}
          >
            {creating ? "Creating..." : "New orchestrator chat"}
          </button>
        </div>
        {notice !== null ? (
          <p className="chat-start-message">{notice}</p>
        ) : null}
        <div className="chat-sidebar-actions">
          <span className="chat-version">
            {version.length > 0 ? `opencode ${version}` : "opencode"}
          </span>
          <button
            type="button"
            className="chat-stop"
            disabled={stopping}
            onClick={onStop}
          >
            {stopping ? "Stopping..." : "Stop"}
          </button>
        </div>
      </div>
      <div className="chat-session-list">
        <SessionGroup
          title="Orchestrator sessions"
          sessions={groups.orchestrator}
          selectedSessionID={selectedSessionID}
          onSelectSession={onSelectSession}
          onArchiveSession={onArchiveSession}
          onRenameSession={onRenameSession}
          showEmpty
        />
        <SessionGroup
          title="Coder sessions"
          sessions={groups.coder}
          selectedSessionID={selectedSessionID}
          onSelectSession={onSelectSession}
          onArchiveSession={onArchiveSession}
          onRenameSession={onRenameSession}
          showEmpty
        />
        {groups.other.length > 0 ? (
          <SessionGroup
            title="Other opencode sessions"
            sessions={groups.other}
            selectedSessionID={selectedSessionID}
            onSelectSession={onSelectSession}
            onArchiveSession={onArchiveSession}
            onRenameSession={onRenameSession}
            showEmpty={false}
          />
        ) : null}
      </div>
    </aside>
  );
}

function PermissionBox({
  permission,
  onReply,
}: {
  permission: PermissionRequest;
  onReply: (decision: PermissionDecision) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);

  const reply = (decision: PermissionDecision): void => {
    if (busy) {
      return;
    }
    setBusy(true);
    void onReply(decision).finally(() => {
      setBusy(false);
    });
  };

  const question =
    permission.message && permission.message.trim().length > 0
      ? permission.message
      : permission.action;
  return (
    <div className="chat-permission" role="group" aria-label="Permission request">
      <p className="chat-permission-question">{question}</p>
      {permission.message && permission.message !== permission.action ? (
        <p className="chat-permission-details">{permission.action}</p>
      ) : null}
      {permission.resources.length > 0 ? (
        <p className="chat-permission-resources">
          {permission.resources.join("\n")}
        </p>
      ) : null}
      <div className="chat-permission-actions">
        <button
          type="button"
          className="chat-permission-allow"
          disabled={busy}
          onClick={() => reply("once")}
        >
          Allow once
        </button>
        <button
          type="button"
          className="chat-permission-always"
          title="Persists for later actions in the project."
          disabled={busy}
          onClick={() => reply("always")}
        >
          Always allow (remembered)
        </button>
        <button
          type="button"
          className="chat-permission-deny"
          disabled={busy}
          onClick={() => reply("reject")}
        >
          Deny
        </button>
      </div>
    </div>
  );
}

function ChatComposer({ readOnly }: { readOnly: boolean }) {
  if (readOnly) {
    return (
      <div className="chat-readonly">
        Coder sessions open read-only. Select an orchestrator session to send
        messages.
      </div>
    );
  }
  return (
    <ComposerPrimitive.Root className="chat-composer">
      <ComposerPrimitive.Input
        className="chat-composer-textarea"
        placeholder="Message the orchestrator..."
      />
      <div className="chat-composer-actions">
        <span className="chat-composer-hint">
          Enter sends, Shift+Enter adds a line.
        </span>
        <ComposerPrimitive.Send className="chat-send">Send</ComposerPrimitive.Send>
        <ComposerPrimitive.Cancel className="chat-stop">Stop</ComposerPrimitive.Cancel>
      </div>
    </ComposerPrimitive.Root>
  );
}

interface PartGroup {
  groupKey: string | undefined;
  indices: number[];
}

const ACTIVITY_KEY = "agent-activity";

/** Fold reasoning, tool calls and earlier narration into one group; the closing text stays outside it. */
function groupAgentParts(parts: readonly { type: string }[]): PartGroup[] {
  let lastTool = -1;
  parts.forEach((part, index) => {
    if (part.type === "tool-call") {
      lastTool = index;
    }
  });
  const activity: number[] = [];
  const reply: number[] = [];
  parts.forEach((part, index) => {
    if (part.type === "text" && index > lastTool) {
      reply.push(index);
    } else {
      activity.push(index);
    }
  });
  if (reply.length === 0) {
    // The newest thing the agent said stays in view, even while it is still working.
    for (let index = activity.length - 1; index >= 0; index -= 1) {
      if (parts[activity[index]]?.type === "text") {
        reply.push(activity.splice(index, 1)[0]);
        break;
      }
    }
  }
  const groups: PartGroup[] = [];
  if (activity.length > 0) {
    groups.push({ groupKey: ACTIVITY_KEY, indices: activity });
  }
  for (const index of reply) {
    groups.push({ groupKey: undefined, indices: [index] });
  }
  return groups;
}

function AgentActivityGroup({
  groupKey,
  indices,
  children,
}: {
  groupKey: string | undefined;
  indices: number[];
  children?: ReactNode;
}) {
  const content = useAuiState((state) => state.message.content);
  const status = useAuiState((state) => state.message.status);
  if (groupKey !== ACTIVITY_KEY) {
    return <>{children}</>;
  }
  let tools = 0;
  let thinking = false;
  let notes = 0;
  for (const index of indices) {
    const part = content[index];
    if (part === undefined) {
      continue;
    }
    if (part.type === "tool-call") {
      tools += 1;
    } else if (part.type === "reasoning") {
      thinking = true;
    } else if (part.type === "text") {
      notes += 1;
    }
  }
  const working = status?.type === "running";
  const bits: string[] = [];
  if (tools > 0) {
    bits.push(`${tools} tool call${tools === 1 ? "" : "s"}`);
  }
  if (thinking) {
    bits.push("reasoning");
  }
  if (notes > 0) {
    bits.push(`${notes} note${notes === 1 ? "" : "s"}`);
  }
  return (
    <details className="chat-activity">
      <summary className="chat-activity-summary">
        <span className="chat-activity-title">Agent activity</span>
        <span className="chat-activity-detail">{bits.join(" · ")}</span>
        {working ? <span className="chat-activity-live">working</span> : null}
      </summary>
      <div className="chat-activity-body">{children}</div>
    </details>
  );
}

function ChatMessage() {
  const role = useAuiState((state) => state.message.role);
  const messageStatus = useAuiState((state) => state.message.status);
  const errorText =
    messageStatus?.type === "incomplete"
      ? messageErrorText(messageStatus.error)
      : null;
  const classes = [
    "chat-message",
    role === "user" ? "chat-message-user" : "chat-message-assistant",
  ];
  if (messageStatus?.type === "incomplete") {
    classes.push("chat-message-incomplete");
  }
  return (
    <MessagePrimitive.Root className={classes.join(" ")}>
      <div className="chat-message-bubble">
        {role === "user" ? (
          <MessagePrimitive.Parts components={MESSAGE_COMPONENTS} />
        ) : (
          <MessagePrimitive.Unstable_PartsGrouped
            groupingFunction={groupAgentParts}
            components={{ ...MESSAGE_COMPONENTS, Group: AgentActivityGroup }}
          />
        )}
      </div>
      {errorText !== null ? (
        <div className="chat-message-error" role="alert">
          {errorText}
        </div>
      ) : null}
    </MessagePrimitive.Root>
  );
}

function roleDescription(session: Session): string {
  const role = sessionRole(session);
  if (role === "orchestrator") {
    return "Orchestrator session";
  }
  if (role === "coder") {
    return "Coder session · read-only";
  }
  return "Other opencode session";
}

function ChatThread({
  client,
  session,
  subscribe,
  projectName,
  onRename,
  staleToken,
  onStaleToken,
}: {
  client: ChatApiClient;
  session: Session | null;
  subscribe: ChatEventSubscriber;
  projectName: string | null;
  onRename: (session: Session, title: string) => void;
  staleToken: boolean;
  onStaleToken: () => void;
}) {
  const [renaming, setRenaming] = useState(false);
  const readOnly = session !== null && sessionRole(session) === "coder";
  const interactive = session !== null && !readOnly;
  const { pending, remove } = usePendingQuestions(client, projectName, interactive && !staleToken, onStaleToken);
  const modelChoices = useModelChoices(client, interactive);
  const { runtime, permissions, reply, error, agentInfo } = useChat(
    session?.id ?? null,
    subscribe,
    readOnly,
    client,
    (text) => {
      if (session !== null && isPlaceholderTitle(session.title)) {
        const title = titleFromPrompt(text);
        if (title !== null) {
          onRename(session, title);
        }
      }
    },
  );
  const [dismissedError, setDismissedError] = useState<string | null>(null);

  useEffect(() => {
    setDismissedError(null);
  }, [error, session?.id]);

  useEffect(() => {
    setRenaming(false);
  }, [session?.id]);

  if (session === null) {
    return (
      <div className="chat-main">
        <div className="chat-thread">
          <div className="chat-thread-empty">
            Select a session or create a new orchestrator chat.
          </div>
        </div>
      </div>
    );
  }

  const visibleError = error !== null && error !== dismissedError ? error : null;
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <div className="chat-main">
        <ThreadPrimitive.Root className="chat-thread">
          <div className="chat-thread-header">
            <div className="chat-thread-title-row">
              {renaming && session !== null ? (
                <RenameField
                  className="chat-rename-input chat-thread-title-input"
                  label="Session name"
                  value={session.title}
                  onSave={(title) => {
                    setRenaming(false);
                    onRename(session, title);
                  }}
                  onCancel={() => setRenaming(false)}
                />
              ) : (
                <h2
                  className="chat-thread-title"
                  title={interactive ? "Double-click to rename" : undefined}
                  onDoubleClick={interactive ? () => setRenaming(true) : undefined}
                >
                  {sessionTitle(session)}
                </h2>
              )}
              {interactive && !renaming ? (
                <button
                  type="button"
                  className="chat-thread-rename"
                  title="Rename session"
                  aria-label="Rename session"
                  onClick={() => setRenaming(true)}
                >
                  <svg
                    viewBox="0 0 16 16"
                    width="14"
                    height="14"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.4"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d="M11 2.5l2.5 2.5L5.5 13H3v-2.5L11 2.5z" />
                    <path d="M9.5 4l2.5 2.5" />
                  </svg>
                </button>
              ) : null}
            </div>
            <span className="chat-thread-meta">
              {roleDescription(session)}
              {agentInfo !== null && agentInfo.agent.length > 0
                ? ` · agent ${agentInfo.agent}`
                : ""}
              {modelChoices.length === 0 && agentInfo !== null && agentInfo.model.length > 0
                ? ` · ${agentInfo.model}`
                : ""}
            </span>
            {interactive ? (
              <ModelPicker
                client={client}
                sessionID={session.id}
                choices={modelChoices}
                current={agentInfo !== null ? agentInfo.model : ""}
              />
            ) : null}
          </div>
          <ThreadPrimitive.Viewport className="chat-thread-viewport">
            <ErrorBox
              message={visibleError}
              onDismiss={() => setDismissedError(error)}
            />
            <ThreadPrimitive.Empty>
              <div className="chat-thread-empty">
                No messages yet. Send a message to the orchestrator.
              </div>
            </ThreadPrimitive.Empty>
            <ThreadPrimitive.Messages>
              {() => <ChatMessage />}
            </ThreadPrimitive.Messages>
            {pending.map((entry) => (
              <AskForm
                key={entry.id}
                entry={entry}
                onSubmit={async (answers, declined) => {
                  await client.answerQuestion(projectName ?? "", entry.id, answers, declined);
                  remove(entry.id);
                }}
              />
            ))}
            {permissions.map((permission) => (
              <PermissionBox
                key={permission.id}
                permission={permission}
                onReply={(decision) => reply(permission.id, decision)}
              />
            ))}
          </ThreadPrimitive.Viewport>
          <ChatComposer readOnly={readOnly} />
        </ThreadPrimitive.Root>
      </div>
    </AssistantRuntimeProvider>
  );
}

interface WorkspaceProps {
  client: ChatApiClient;
  status: ChatStatus;
  dashboardProjects: DashboardProject[];
  reportError: (message: string) => void;
  onStop: () => void;
  stopping: boolean;
}

function Workspace({
  client,
  status,
  dashboardProjects,
  reportError,
  onStop,
  stopping,
}: WorkspaceProps) {
  const [staleToken, setStaleToken] = useState(false);
  const staleTokenRef = useRef(false);
  const onStaleToken = useCallback(() => {
    if (!staleTokenRef.current) {
      staleTokenRef.current = true;
      setStaleToken(true);
      reportError(STALE_TOKEN_MESSAGE);
    }
  }, [reportError]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [chosenProjectID, setChosenProjectID] = useState<string | null>(null);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [selectedSessionID, setSelectedSessionID] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const listenersRef = useRef<Set<(event: ChatEvent) => void>>(new Set());
  const refreshSessionsRef = useRef<(() => void) | null>(null);

  const startedProjectPath = useMemo(() => {
    const match = dashboardProjects.find(
      (project) => project.name === status.project,
    );
    return match ? match.path : null;
  }, [dashboardProjects, status.project]);

  const matchedProjectID = useMemo(() => {
    if (startedProjectPath === null) {
      return null;
    }
    const target = normalizeDirectory(startedProjectPath);
    const match = projects.find(
      (project) => normalizeDirectory(project.canonical) === target,
    );
    return match ? match.id : null;
  }, [projects, startedProjectPath]);

  const selectedProjectID =
    chosenProjectID !== null &&
    projects.some((project) => project.id === chosenProjectID)
      ? chosenProjectID
      : matchedProjectID;
  const selectedProject =
    projects.find((project) => project.id === selectedProjectID) ?? null;

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const loaded = await client.listProjects();
        if (active) {
          setProjects(loaded);
        }
      } catch (caught) {
        if (active) {
          reportError(errorMessage(caught));
        }
      }
    })();
    return () => {
      active = false;
    };
  }, [client, reportError]);

  useEffect(() => {
    setSelectedSessionID(null);
    if (selectedProjectID === null || staleToken) {
      setSessions([]);
      refreshSessionsRef.current = null;
      return;
    }
    let active = true;
    const refresh = (): void => {
      if (staleTokenRef.current) return;
      void (async () => {
        try {
          const loaded = await client.listSessions(selectedProjectID);
          if (active) {
            setSessions(loaded);
          }
        } catch (caught) {
          if (active) {
            if (isStaleTokenError(caught)) onStaleToken();
            else if (!staleTokenRef.current) reportError(errorMessage(caught));
          }
        }
      })();
    };
    refreshSessionsRef.current = refresh;
    refresh();
    const timer = setInterval(refresh, SESSION_REFRESH_INTERVAL_MS);
    return () => {
      active = false;
      clearInterval(timer);
      if (refreshSessionsRef.current === refresh) {
        refreshSessionsRef.current = null;
      }
    };
  }, [client, selectedProjectID, reportError, staleToken, onStaleToken]);

  useEffect(() => {
    if (staleToken) return;
    const listeners = listenersRef.current;
    let stop: (() => void) | null = null;
    try {
      stop = client.openEvents(
        (event) => {
          for (const listener of Array.from(listeners)) {
            listener(event);
          }
          if (isSessionListEvent(event.type)) {
            refreshSessionsRef.current?.();
          }
        },
        (_state, error) => {
          if (isStaleTokenError(error)) onStaleToken();
        },
      );
    } catch (caught) {
      reportError(errorMessage(caught));
    }
    return () => {
      if (stop !== null) {
        stop();
      }
    };
  }, [client, reportError, staleToken, onStaleToken]);

  const subscribe: ChatEventSubscriber = useCallback((onEvent) => {
    const listeners = listenersRef.current;
    listeners.add(onEvent);
    return () => {
      listeners.delete(onEvent);
    };
  }, []);

  const handleNewSession = async (): Promise<void> => {
    if (selectedProject === null) {
      return;
    }
    setCreating(true);
    try {
      const created = await client.createSession({
        title: "New orchestrator chat",
        metadata: { snodoRole: "orchestrator" },
        location: { directory: selectedProject.canonical },
      });
      setSessions((previous) => [
        created,
        ...previous.filter((session) => session.id !== created.id),
      ]);
      setSelectedSessionID(created.id);
      try {
        const loaded = await client.listSessions(selectedProject.id);
        setSessions(
          loaded.some((session) => session.id === created.id)
            ? loaded
            : [created, ...loaded],
        );
      } catch (caught) {
        reportError(errorMessage(caught));
      }
    } catch (caught) {
      reportError(errorMessage(caught));
    } finally {
      setCreating(false);
    }
  };

  const handleArchiveSession = async (session: Session): Promise<void> => {
    try {
      await client.archiveSession(session.id);
      if (selectedSessionID === session.id) {
        setSelectedSessionID(null);
      }
      refreshSessionsRef.current?.();
    } catch (caught) {
      reportError(errorMessage(caught));
    }
  };

  const handleRenameSession = async (session: Session, title: string): Promise<void> => {
    const previous = session.title;
    setSessions((current) =>
      current.map((entry) => (entry.id === session.id ? { ...entry, title } : entry)),
    );
    try {
      await client.renameSession(session.id, title);
    } catch (caught) {
      setSessions((current) =>
        current.map((entry) =>
          entry.id === session.id ? { ...entry, title: previous } : entry,
        ),
      );
      reportError(errorMessage(caught));
    }
  };

  const visibleSessions = useMemo(
    () =>
      sessions.filter(
        (session) =>
          session.time.archived === undefined ||
          session.time.archived === null,
      ),
    [sessions],
  );
  const selectedSession =
    visibleSessions.find((session) => session.id === selectedSessionID) ?? null;

  const notice =
    status.project !== null &&
    dashboardProjects.length > 0 &&
    projects.length > 0 &&
    chosenProjectID === null &&
    selectedProject === null
      ? `No opencode project matches ${status.project}.`
      : null;

  return (
    <div className="chat-workspace">
      <SessionSidebar
        projects={projects}
        selectedProjectID={selectedProjectID}
        onSelectProject={(projectID) => setChosenProjectID(projectID)}
        onNewSession={() => {
          void handleNewSession();
        }}
        creating={creating}
        sessions={visibleSessions}
        selectedSessionID={selectedSessionID}
        onSelectSession={(sessionID) => setSelectedSessionID(sessionID)}
        onArchiveSession={(session) => {
          void handleArchiveSession(session);
        }}
        onRenameSession={(session, title) => {
          void handleRenameSession(session, title);
        }}
        version={status.opencode.version}
        onStop={onStop}
        stopping={stopping}
        notice={notice}
      />
      <ThreadBoundary resetKey={selectedSession?.id ?? ""}>
        <ChatThread
          client={client}
          session={selectedSession}
          subscribe={subscribe}
          projectName={status.project}
          staleToken={staleToken}
          onStaleToken={onStaleToken}
          onRename={(session, title) => {
            void handleRenameSession(session, title);
          }}
        />
      </ThreadBoundary>
    </div>
  );
}

export default function App() {
  const [client] = useState(() => new ChatApiClient());
  const [status, setStatus] = useState<ChatStatus | null>(null);
  const [dashboardProjects, setDashboardProjects] = useState<
    DashboardProject[]
  >([]);
  const [selectedProject, setSelectedProject] = useState("");
  const [model, setModel] = useState("");
  const [starting, setStarting] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const reportError = useCallback((message: string): void => {
    setError(message);
  }, []);
  const clearError = useCallback((): void => {
    setError(null);
  }, []);

  const refreshStatus = useCallback(async (): Promise<ChatStatus | null> => {
    try {
      const next = await client.status();
      const safe = statusWithoutToken(next);
      setStatus(safe);
      return safe;
    } catch (caught) {
      reportError(errorMessage(caught));
      return null;
    }
  }, [client, reportError]);

  useEffect(() => {
    void refreshStatus();
    void (async () => {
      try {
        const loaded = await client.listDashboardProjects();
        setDashboardProjects(loaded);
        setSelectedProject((previous) => {
          if (
            previous.length > 0 &&
            loaded.some((project) => project.name === previous)
          ) {
            return previous;
          }
          return loaded[0]?.name ?? "";
        });
      } catch (caught) {
        reportError(errorMessage(caught));
      }
    })();
  }, [client, refreshStatus, reportError]);

  const handleStart = async (): Promise<void> => {
    const project = selectedProject.trim();
    if (project.length === 0) {
      reportError("Choose a project before starting.");
      return;
    }
    setStarting(true);
    try {
      const started = await client.start(
        project,
        model.trim().length > 0 ? model.trim() : null,
      );
      setStatus((previous) =>
        previous === null
          ? previous
          : {
              ...previous,
              running: started.running,
              project: started.project,
            },
      );
      clearError();
      await refreshStatus();
    } catch (caught) {
      reportError(errorMessage(caught));
    } finally {
      setStarting(false);
    }
  };

  const handleStop = async (): Promise<void> => {
    setStopping(true);
    try {
      await client.stop();
      clearError();
      await refreshStatus();
    } catch (caught) {
      reportError(errorMessage(caught));
    } finally {
      setStopping(false);
    }
  };

  let content;
  if (status !== null && status.running) {
    content = (
      <Workspace
        client={client}
        status={status}
        dashboardProjects={dashboardProjects}
        reportError={reportError}
        onStop={() => {
          void handleStop();
        }}
        stopping={stopping}
      />
    );
  } else {
    content = (
      <StartPanel
        status={status}
        projects={dashboardProjects}
        selectedProject={selectedProject}
        model={model}
        starting={starting}
        onProjectChange={setSelectedProject}
        onModelChange={setModel}
        onStart={() => {
          void handleStart();
        }}
      />
    );
  }

  return (
    <>
      <ErrorBox message={error} onDismiss={clearError} />
      {content}
    </>
  );
}
