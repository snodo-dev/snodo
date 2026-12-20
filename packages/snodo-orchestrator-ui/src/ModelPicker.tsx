import { useEffect, useRef, useState } from "react";
import type { ChatApiClient, ModelChoice } from "./api";

/** Merge the configured coder models with every model opencode offers.
 *
 * Configured models come first in configuration order; the remaining opencode
 * models follow, sorted by provider and model name.
 */
export function mergeModelChoices(
  configured: ModelChoice[],
  available: ModelChoice[],
): ModelChoice[] {
  const byRef = new Map(available.map((choice) => [choice.ref, choice]));
  const head = configured.map((choice) => {
    const known = byRef.get(choice.ref);
    return {
      ...choice,
      configured: true,
      ...(known?.name !== undefined ? { name: known.name } : {}),
    };
  });
  const taken = new Set(head.map((choice) => choice.ref));
  const tail = available
    .filter((choice) => !taken.has(choice.ref))
    .sort(
      (a, b) =>
        a.providerID.localeCompare(b.providerID) || a.modelID.localeCompare(b.modelID),
    );
  return [...head, ...tail];
}

/** Model choices: the coder configuration first, then all opencode models. */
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
    const configured = clientRef.current
      .listModelChoices()
      .then((result) => result.models)
      .catch((): ModelChoice[] => []);
    const available = clientRef.current
      .listOpencodeModels()
      .catch((): ModelChoice[] => []);
    void Promise.all([configured, available]).then(([head, tail]) => {
      if (!cancelled) {
        setChoices(mergeModelChoices(head, tail));
      }
    });
    return () => {
      cancelled = true;
    };
  }, [enabled]);
  return choices;
}

const CONFIGURED_LABEL = "Configured coders";

/** Group choices: configured coders first, then one group per provider. */
function groupChoices(choices: ModelChoice[]): { label: string; models: ModelChoice[] }[] {
  const groups: { label: string; models: ModelChoice[] }[] = [];
  const configured = choices.filter((choice) => choice.configured === true);
  if (configured.length > 0) {
    groups.push({ label: CONFIGURED_LABEL, models: configured });
  }
  const byProvider = new Map<string, ModelChoice[]>();
  for (const choice of choices) {
    if (choice.configured === true) {
      continue;
    }
    const bucket = byProvider.get(choice.providerID);
    if (bucket === undefined) {
      byProvider.set(choice.providerID, [choice]);
    } else {
      bucket.push(choice);
    }
  }
  for (const [provider, models] of byProvider) {
    groups.push({ label: provider, models });
  }
  return groups;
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
  const groups = groupChoices(choices);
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
        {groups.map((group) => (
          <optgroup key={group.label} label={group.label}>
            {group.models.map((choice) => (
              <option key={choice.ref} value={choice.ref} title={choice.note ?? choice.name}>
                {group.label === CONFIGURED_LABEL ? choice.ref : choice.modelID}
              </option>
            ))}
          </optgroup>
        ))}
      </select>
      {failed ? <span className="chat-model-picker-failed">Could not switch</span> : null}
    </label>
  );
}
