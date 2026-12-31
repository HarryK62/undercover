/** What this browser remembers of the sidebar: whether it's open, and which
 * conversation each handler had in it. */
const OPEN = "undercover-copilot";

function conversationKey(handlerId: string): string {
  return `${OPEN}-${handlerId}`;
}

export function readOpen(): boolean {
  return localStorage.getItem(OPEN) !== "closed";
}

export function saveOpen(open: boolean): void {
  localStorage.setItem(OPEN, open ? "open" : "closed");
}

export function readConversation(handlerId: string): string | null {
  return localStorage.getItem(conversationKey(handlerId));
}

export function saveConversation(handlerId: string, id: string | null): void {
  if (id === null) localStorage.removeItem(conversationKey(handlerId));
  else localStorage.setItem(conversationKey(handlerId), id);
}
