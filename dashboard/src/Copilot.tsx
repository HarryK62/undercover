import { useEffect, useRef, useState } from "react";
import type { Conversation, ConversationSummary } from "./copilotApi";
import { CONVERSATIONS } from "./copilotApi";
import { CopilotTurn, UnsavedTurn } from "./CopilotTurn";
import { when } from "./format";
import { useHandler } from "./handler";
import { Icon } from "./Icon";
import { MessageBox } from "./MessageBox";
import { Pending } from "./Page";
import { useConversation } from "./useConversation";
import { useResource } from "./useResource";

const SUGGESTED = [
  "Work the queue and tell me what needs me.",
  "Which payouts are held for sign-off, and why?",
  "Are we meeting the success criteria we agreed?",
];
/** How close to the end, in pixels, still counts as reading the newest. */
const NEAR = 120;

function Greeting({
  busy,
  onAsk,
}: Readonly<{ busy: boolean; onAsk: (question: string) => void }>) {
  const [firstName] = useHandler().name.split(" ");
  return (
    <div className="greeting">
      <p className="greeting-hello">Hello, {firstName}.</p>
      <p className="muted">
        I can look things up, start the agent&apos;s work, and send back or sign
        off its decisions for you.
      </p>
      <ul>
        {SUGGESTED.map((question) => (
          <li key={question}>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                onAsk(question);
              }}
            >
              {question}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Earlier({
  current,
  onOpen,
}: Readonly<{ current: string | null; onOpen: (id: string) => void }>) {
  const { data, error } = useResource<ConversationSummary[]>(
    CONVERSATIONS,
    null,
  );
  if (data === null) return <Pending error={error} />;
  if (data.length === 0) {
    return <p className="muted">You have no earlier conversations.</p>;
  }
  return (
    <ul className="earlier" aria-label="Earlier conversations">
      {data.map((each) => (
        <li key={each.conversation_id}>
          <button
            type="button"
            aria-current={each.conversation_id === current ? "true" : undefined}
            onClick={() => {
              onOpen(each.conversation_id);
            }}
          >
            <span className="earlier-title">{each.title}</span>
            <span className="muted small">{when(each.created_at)}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** Keep the newest of a conversation in view, unless the handler has scrolled up. */
function useNewest(conversation: Conversation | null, unsaved: string | null) {
  const log = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const turns = conversation?.turns.length;
  useEffect(() => {
    following.current = true;
  }, [turns, unsaved]);
  useEffect(() => {
    const element = log.current;
    if (element && following.current) element.scrollTop = element.scrollHeight;
  }, [conversation, unsaved]);
  const onScroll = () => {
    const element = log.current;
    if (!element) return;
    const below =
      element.scrollHeight - element.scrollTop - element.clientHeight;
    following.current = below < NEAR;
  };
  return { log, onScroll };
}

function blockedBy(
  conversation: Conversation | null,
  opening: boolean,
  sending: boolean,
): string | null {
  const state = conversation?.turns.at(-1)?.state;
  if (state === "waiting") return "Answer the confirmation above first.";
  if (state === "working" || sending) return "The Copilot is working on it…";
  return opening ? "Opening the conversation…" : null;
}

/** The Copilot, beside every page. */
export function Copilot({ onClose }: Readonly<{ onClose: () => void }>) {
  const handler = useHandler();
  const { id, conversation, error, sending, unsaved, open, send, answer } =
    useConversation(handler.handler_id);
  const [listing, setListing] = useState(false);
  const { log, onScroll } = useNewest(conversation, unsaved);
  const opening = id !== null && conversation === null;
  const change = (next: string | null) => {
    open(next);
    setListing(false);
  };

  return (
    <aside className="copilot" aria-label="Copilot">
      <header className="copilot-top">
        <span className="copilot-mark">
          <Icon name="copilot" />
        </span>
        <h2>Copilot</h2>
        <button
          type="button"
          className="quiet"
          aria-label="New conversation"
          title="New conversation"
          disabled={sending}
          onClick={() => {
            change(null);
          }}
        >
          <Icon name="new" />
        </button>
        <button
          type="button"
          className="quiet"
          aria-label="Earlier conversations"
          title="Earlier conversations"
          aria-expanded={listing}
          disabled={sending}
          onClick={() => {
            setListing(!listing);
          }}
        >
          <Icon name="earlier" />
        </button>
        <button
          type="button"
          className="quiet"
          aria-label="Close the Copilot"
          title="Close the Copilot"
          onClick={onClose}
        >
          <Icon name="close" />
        </button>
      </header>
      <div className="copilot-log" ref={log} onScroll={onScroll}>
        {listing && <Earlier current={id} onOpen={change} />}
        {!listing && id === null && unsaved === null && (
          <Greeting
            busy={sending}
            onAsk={(question) => {
              void send(question);
            }}
          />
        )}
        {!listing && opening && <p className="muted">Loading…</p>}
        {!listing && (conversation !== null || unsaved !== null) && (
          <div role="log" aria-label="Conversation">
            {conversation?.turns.map((turn) => (
              <CopilotTurn
                key={turn.turn_id}
                turn={turn}
                busy={sending}
                onAnswer={(turnId, confirmed) => {
                  void answer(turnId, confirmed);
                }}
              />
            ))}
            {unsaved !== null && <UnsavedTurn message={unsaved} />}
          </div>
        )}
      </div>
      <footer className="copilot-foot">
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <MessageBox
          blocked={blockedBy(conversation, opening, sending)}
          onSend={(message) => {
            setListing(false);
            return send(message);
          }}
        />
        <p className="muted small">Signed in as {handler.name}</p>
      </footer>
    </aside>
  );
}

/** What stands in for the Copilot while it's closed. */
export function CopilotTab({ onOpen }: Readonly<{ onOpen: () => void }>) {
  return (
    <div className="copilot-tab">
      <button
        type="button"
        aria-label="Open the Copilot"
        title="Open the Copilot"
        onClick={onOpen}
      >
        <Icon name="copilot" />
      </button>
    </div>
  );
}
