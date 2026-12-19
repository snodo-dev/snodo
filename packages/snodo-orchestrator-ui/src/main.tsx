import { createRoot, type Root } from "react-dom/client";
import App from "./App";

declare global {
  interface Window {
    snodoViews?: Record<string, (container: HTMLElement) => void | Promise<void>>;
  }
}

const roots = new WeakMap<HTMLElement, Root>();

function chat(container: HTMLElement): void {
  if (roots.has(container)) return;
  const root = createRoot(container);
  roots.set(container, root);
  root.render(<App />);
}

window.snodoViews = window.snodoViews ?? {};
window.snodoViews.chat = chat;
