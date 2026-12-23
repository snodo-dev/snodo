import { useEffect, useRef, useState } from "react";
import { isStaleTokenError, type AskQuestion, type ChatApiClient, type PendingQuestion } from "./api";

const POLL_INTERVAL_MS = 2000;

/** Poll the dashboard for questions the agent is waiting on. */
export function usePendingQuestions(
  client: ChatApiClient,
  project: string | null,
  enabled: boolean,
  onStaleToken: () => void,
): { pending: PendingQuestion[]; remove: (id: string) => void } {
  const [pending, setPending] = useState<PendingQuestion[]>([]);
  const clientRef = useRef(client);
  clientRef.current = client;

  useEffect(() => {
    if (!enabled || project === null) {
      setPending([]);
      return undefined;
    }
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const tick = async (): Promise<void> => {
      if (document.visibilityState === "visible") {
        try {
          const next = await clientRef.current.listQuestions(project);
          if (!cancelled) {
            setPending(next);
          }
        } catch (error) {
          if (!cancelled && isStaleTokenError(error)) {
            onStaleToken();
            return;
          }
          // Keep the last list; the next poll tries again.
        }
      }
      if (!cancelled) {
        timer = setTimeout(() => void tick(), POLL_INTERVAL_MS);
      }
    };
    void tick();
    return () => {
      cancelled = true;
      if (timer !== null) {
        clearTimeout(timer);
      }
    };
  }, [enabled, project, onStaleToken]);

  const remove = (id: string): void => {
    setPending((current) => current.filter((entry) => entry.id !== id));
  };
  return { pending, remove };
}

interface AnswerState {
  chosen: string[];
  text: string;
}

function emptyState(): AnswerState {
  return { chosen: [], text: "" };
}

function answerFor(question: AskQuestion, state: AnswerState): string[] {
  const typed = state.text.trim();
  const picked = [...state.chosen];
  if (typed.length > 0) {
    picked.push(typed);
  }
  return question.multiple ? picked : picked.slice(-1);
}

function QuestionFields({
  index,
  question,
  state,
  disabled,
  onChange,
}: {
  index: number;
  question: AskQuestion;
  state: AnswerState;
  disabled: boolean;
  onChange: (next: AnswerState) => void;
}) {
  const name = `ask-${index}`;
  const toggle = (label: string): void => {
    if (question.multiple) {
      const has = state.chosen.includes(label);
      onChange({
        ...state,
        chosen: has ? state.chosen.filter((item) => item !== label) : [...state.chosen, label],
      });
    } else {
      onChange({ chosen: [label], text: "" });
    }
  };
  return (
    <fieldset className="chat-ask-question" disabled={disabled}>
      {question.header ? <legend className="chat-ask-header">{question.header}</legend> : null}
      <p className="chat-ask-text">{question.question}</p>
      {question.options.map((option) => (
        <label key={option.label} className="chat-ask-option">
          <input
            type={question.multiple ? "checkbox" : "radio"}
            name={name}
            checked={state.chosen.includes(option.label)}
            onChange={() => toggle(option.label)}
          />
          <span className="chat-ask-option-label">{option.label}</span>
          {option.description ? (
            <span className="chat-ask-option-description">{option.description}</span>
          ) : null}
        </label>
      ))}
      <input
        type="text"
        className="chat-ask-other"
        placeholder={question.options.length > 0 ? "Or type your own answer" : "Type your answer"}
        value={state.text}
        onChange={(event) =>
          onChange({
            chosen: question.multiple ? state.chosen : [],
            text: event.target.value,
          })
        }
      />
    </fieldset>
  );
}

/** One pending ask: a form per question, with Send and Decline. */
export function AskForm({
  entry,
  onSubmit,
}: {
  entry: PendingQuestion;
  onSubmit: (answers: string[][], declined: boolean) => Promise<void>;
}) {
  const [states, setStates] = useState<AnswerState[]>(() => entry.questions.map(emptyState));
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setStates(entry.questions.map(emptyState));
  }, [entry.id, entry.questions.length]);

  const answers = entry.questions.map((question, index) =>
    answerFor(question, states[index] ?? emptyState()),
  );
  const complete = answers.every((answer) => answer.length > 0);

  const submit = (declined: boolean): void => {
    if (busy) {
      return;
    }
    setBusy(true);
    setFailed(false);
    void onSubmit(answers, declined)
      .catch(() => setFailed(true))
      .finally(() => setBusy(false));
  };

  return (
    <div className="chat-ask" role="group" aria-label="Question from the agent">
      <p className="chat-ask-title">The agent has a question</p>
      {entry.questions.map((question, index) => (
        <QuestionFields
          key={`${entry.id}-${index}`}
          index={index}
          question={question}
          state={states[index] ?? emptyState()}
          disabled={busy}
          onChange={(next) =>
            setStates((current) => current.map((item, at) => (at === index ? next : item)))
          }
        />
      ))}
      {failed ? <p className="chat-ask-failed">The answer could not be sent. Try again.</p> : null}
      <div className="chat-ask-actions">
        <button
          type="button"
          className="chat-ask-send"
          disabled={busy || !complete}
          onClick={() => submit(false)}
        >
          Send answer
        </button>
        <button
          type="button"
          className="chat-ask-decline"
          disabled={busy}
          onClick={() => submit(true)}
        >
          Decline
        </button>
      </div>
    </div>
  );
}
