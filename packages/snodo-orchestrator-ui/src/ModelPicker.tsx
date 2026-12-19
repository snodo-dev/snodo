import { useEffect, useRef, useState } from "react";
import type { ChatApiClient, ModelChoice } from "./api";

/** Model choices from the coder configuration, loaded once per mount. */
export function useModelChoices(client: ChatApiClient, enabled: boolean): ModelChoice[] {
  const [choices, setChoices] = useState<ModelChoice[]>([]);
  const clientRef = useRef(client);
  clientRef.current = client;
  useEffect(() => {
    if (!enabled) {
      setChoices([]);
      return undefined;
    }
    let cancelled = false;
    void clientRef.current
      .listModelChoices()
      .then((result) => {
        if (!cancelled) {
          setChoices(result.models);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setChoices([]);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [enabled]);
  return choices;
}

/** Drop-down that switches the model of the open session. */
export function ModelPicker({
  client,
  sessionID,
  choices,
  current,
}: {
  client: ChatApiClient;
  sessionID: string;
  choices: ModelChoice[];
  current: string;
}) {
  const [chosen, setChosen] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setChosen(null);
    setFailed(false);
  }, [sessionID, current]);

  if (choices.length === 0) {
    return null;
  }
  const known = choices.some((choice) => choice.ref === current);
  const value = chosen ?? (known ? current : "");

  const change = (ref: string): void => {
    const choice = choices.find((entry) => entry.ref === ref);
    if (!choice || busy) {
      return;
    }
    setBusy(true);
    setFailed(false);
    setChosen(ref);
    void client
      .switchSessionModel(sessionID, choice.providerID, choice.modelID)
      .catch(() => {
        setFailed(true);
        setChosen(null);
      })
      .finally(() => setBusy(false));
  };

  return (
    <label className="chat-model-picker">
      <span className="chat-model-picker-label">Model</span>
      <select
        value={value}
        disabled={busy}
        onChange={(event) => change(event.target.value)}
        aria-label="Chat model"
      >
        {value === "" ? (
          <option value="" disabled>
            {current.length > 0 ? current : "Choose a model"}
          </option>
        ) : null}
        {choices.map((choice) => (
          <option key={choice.ref} value={choice.ref} title={choice.note}>
            {choice.ref}
          </option>
        ))}
      </select>
      {failed ? <span className="chat-model-picker-failed">Could not switch</span> : null}
    </label>
  );
}
