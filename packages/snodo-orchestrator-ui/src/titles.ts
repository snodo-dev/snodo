/** Session title helpers: placeholder detection and first-sentence titles. */

const TITLE_LIMIT = 60;

const PLACEHOLDER_TITLES = [
  /^untitled$/i,
  /^new session$/i,
  /^new chat$/i,
  /^new orchestrator chat$/i,
  /^opencode session$/i,
];

/** True when the title is empty or one of the names a new session starts with. */
export function isPlaceholderTitle(title: string): boolean {
  const trimmed = title.trim();
  return trimmed.length === 0 || PLACEHOLDER_TITLES.some((pattern) => pattern.test(trimmed));
}

/** Title for a session from its first prompt: the first sentence, trimmed. */
export function titleFromPrompt(text: string): string | null {
  const line = text
    .split(/\r?\n/)
    .map((entry) => entry.trim())
    .find((entry) => entry.length > 0);
  if (line === undefined) {
    return null;
  }
  const cleaned = line
    .replace(/^[#>*\-\s`]+/, "")
    .replace(/\s+/g, " ")
    .trim();
  if (cleaned.length === 0) {
    return null;
  }
  const sentence = /^(.+?[.!?])(\s|$)/.exec(cleaned);
  const first = (sentence !== null ? sentence[1] : cleaned).replace(/[.\s]+$/, "");
  if (first.length <= TITLE_LIMIT) {
    return first.length > 0 ? first : null;
  }
  const cut = first.slice(0, TITLE_LIMIT);
  const space = cut.lastIndexOf(" ");
  return `${(space > TITLE_LIMIT / 2 ? cut.slice(0, space) : cut).trimEnd()}…`;
}
