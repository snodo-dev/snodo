import { useEffect, useRef, useState } from "react";

/** Inline text field for renaming: Enter or blur saves, Escape cancels. */
export function RenameField({
  value,
  label,
  className,
  onSave,
  onCancel,
}: {
  value: string;
  label: string;
  className: string;
  onSave: (title: string) => void;
  onCancel: () => void;
}) {
  const [draft, setDraft] = useState(value);
  const done = useRef(false);
  const input = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    input.current?.focus();
    input.current?.select();
  }, []);

  const finish = (save: boolean): void => {
    if (done.current) {
      return;
    }
    done.current = true;
    const title = draft.trim();
    if (save && title.length > 0 && title !== value.trim()) {
      onSave(title);
    } else {
      onCancel();
    }
  };

  return (
    <input
      ref={input}
      type="text"
      className={className}
      value={draft}
      aria-label={label}
      maxLength={200}
      onChange={(event) => setDraft(event.target.value)}
      onBlur={() => finish(true)}
      onKeyDown={(event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          finish(true);
        } else if (event.key === "Escape") {
          event.preventDefault();
          finish(false);
        }
      }}
    />
  );
}
