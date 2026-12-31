import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, get, post } from "./api";
import { renewSignIn } from "./auth";
import type { Conversation } from "./copilotApi";
import { CONVERSATIONS } from "./copilotApi";
import { errorText } from "./errors";
import { readConversation, saveConversation } from "./remember";
import { refreshPage } from "./useResource";

const POLL_MS = 1000;
const NOT_FOUND = 404;

/** How many steps that change something have ended. */
function changes(conversation: Conversation): number {
  return conversation.turns
    .flatMap((turn) => turn.steps)
    .filter((step) => step.kind === "action" && step.state !== "working")
    .length;
}

/** The conversation in the sidebar: it is read when it's opened, and again a second
 * after each answer while the Copilot works on a turn. */
export function useConversation(handlerId: string) {
  const [id, setId] = useState(() => readConversation(handlerId));
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [unsaved, setUnsaved] = useState<string | null>(null);
  const seen = useRef<Conversation | null>(null);

  const open = useCallback(
    (next: string | null) => {
      saveConversation(handlerId, next);
      seen.current = null;
      setId(next);
      setConversation(null);
      setError(null);
    },
    [handlerId],
  );

  const show = useCallback(
    (next: Conversation) => {
      const before = seen.current;
      seen.current = next;
      saveConversation(handlerId, next.conversation_id);
      setId(next.conversation_id);
      setConversation(next);
      setError(null);
      if (before !== null && changes(next) > changes(before)) refreshPage();
    },
    [handlerId],
  );

  const loaded = conversation !== null;
  const working = conversation?.turns.at(-1)?.state === "working";
  useEffect(() => {
    if (id === null || (loaded && !working)) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = () => {
      get<Conversation>(`${CONVERSATIONS}/${id}`)
        .then(
          (next) => {
            if (live) show(next);
          },
          (reason: unknown) => {
            if (!live) return;
            // A reseed deletes the conversations.
            if (reason instanceof ApiError && reason.status === NOT_FOUND) {
              open(null);
            } else {
              setError(errorText(reason));
            }
          },
        )
        .finally(() => {
          if (live) timer = setTimeout(load, POLL_MS);
        });
    };
    if (loaded) timer = setTimeout(load, POLL_MS);
    else load();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [id, loaded, working, open, show]);

  /** Send a message or an answer. Returns whether our app took it. */
  const ask = async (path: string, body: object): Promise<boolean> => {
    setSending(true);
    setError(null);
    try {
      await renewSignIn();
      show(await post<Conversation>(path, body));
      return true;
    } catch (reason) {
      setError(errorText(reason));
      return false;
    } finally {
      setSending(false);
      setUnsaved(null);
    }
  };

  return {
    id,
    conversation,
    error,
    sending,
    /** A message on its way to our app, which can take a few seconds to save it. */
    unsaved,
    open,
    send: (message: string) => {
      setUnsaved(message);
      return ask(id === null ? CONVERSATIONS : `${CONVERSATIONS}/${id}/turns`, {
        message,
      });
    },
    answer: (turnId: number, confirmed: boolean) =>
      ask(`${CONVERSATIONS}/${id ?? ""}/turns/${String(turnId)}/answer`, {
        confirmed,
      }),
  };
}
