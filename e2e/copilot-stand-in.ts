// A stand-in for the Copilot, for the e2e tests: it plays a scripted turn through our
// app with the handler's sign-in, as the Copilot does. The first word of the message
// picks the script, and a claim id in it says which claim. Its arguments are the port
// and our app's address.
import type { IncomingMessage } from "node:http";
import { createServer } from "node:http";
import { setTimeout as wait } from "node:timers/promises";

const [port, app] = process.argv.slice(2);
/** Longer than the sidebar waits between looks, so it sees each card at work. */
const A_MOMENT = 1500;

interface Asked {
  operation: string;
  conversation_id: string;
  turn_id: number;
  sign_in: string;
}

interface Reply {
  ok: boolean;
  body: Record<string, unknown>;
}

const wording = {
  file: "policy_wording.md",
  system: "Policy administration",
  owner: "Head of product",
  reviewed: "2026-09-01",
};

function played(asked: Asked) {
  const { conversation_id, turn_id, sign_in } = asked;
  const turn = `/api/copilot/conversations/${conversation_id}/turns/${String(turn_id)}`;

  const call = async (
    method: string,
    path: string,
    body?: object,
  ): Promise<Reply> => {
    const reply = await fetch(`${app}${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${sign_in}`,
        "Content-Type": "application/json",
      },
      body: body && JSON.stringify(body),
    });
    return {
      ok: reply.ok,
      body: (await reply.json()) as Record<string, unknown>,
    };
  };

  /** A tool call with its card. `work` does it through our app. */
  const step = async (
    card: { tool: string; kind: string; about: string; asked: object },
    work: () => Promise<Reply>,
    sources: object[] = [],
  ) => {
    const { body } = await call("POST", `${turn}/steps`, {
      ...card,
      asked: JSON.stringify(card.asked),
    });
    await wait(A_MOMENT);
    const done = await work();
    await call("POST", `${turn}/steps/${String(body.step_id)}/end`, {
      state: done.ok ? "done" : "refused",
      result: String(
        done.ok
          ? (done.body.summary ?? done.body.text ?? "Done")
          : done.body.detail,
      ),
      sources,
    });
  };
  const finish = (answer: string) =>
    call("POST", `${turn}/finish`, { answer, model_calls: 3, cost: 0.0042 });

  const why = async (claim: string) => {
    const path = `/api/claims/${claim}`;
    const asked = { claim_id: claim };
    await step({ tool: "get_claim", kind: "claims", about: claim, asked }, () =>
      call("GET", path),
    );
    const text = "A payout over the limit needs a sign-off.";
    await step(
      {
        tool: "read_policy_section",
        kind: "context",
        about: "section 7",
        asked: { number: 7 },
      },
      () => Promise.resolve({ ok: true, body: { text } }),
      [wording],
    );
    await finish(
      `**${claim}** is held for you:\n\n- It is over the limit\n- It is covered\n\n` +
        "| Item | Amount |\n| --- | --- |\n| Payout | $1,500.00 |",
    );
  };

  const send = async (claim: string) => {
    const path = `/api/claims/${claim}/send-back`;
    const asked = { claim_id: claim, note: "Check the hospital's dates." };
    const card = {
      tool: "send_back_claim",
      kind: "action",
      about: claim,
      asked,
    };
    const work = () => call("POST", path, { note: asked.note });
    await step(card, work);
    // Our app refuses the second, as the claim no longer waits.
    await step(card, work);
    await finish(`I sent ${claim} back once.`);
  };

  const sign = async (claim: string) => {
    const { body } = await call("GET", `/api/claims/${claim}/sign-off`);
    await call("POST", `${turn}/pause`, body);
  };

  const answered = async (confirmed: boolean, claim: string) => {
    if (!confirmed) {
      await finish("I haven't signed it off. What would you like instead?");
      return;
    }
    await step(
      {
        tool: "sign_off",
        kind: "action",
        about: claim,
        asked: { claim_id: claim },
      },
      () => call("POST", `/api/claims/${claim}/sign-off`, {}),
    );
    await finish(`${claim} is signed off and paid.`);
  };

  return async () => {
    const { body } = await call("GET", `${turn}/work`);
    const message = String(body.message);
    const claim = /CLM-\d+/.exec(message)?.[0] ?? "";
    if (asked.operation === "answer_confirmation") {
      await answered(body.confirmed === true, claim);
    } else if (message.startsWith("Why")) await why(claim);
    else if (message.startsWith("Send")) await send(claim);
    else if (message.startsWith("Sign")) await sign(claim);
    else await finish("Hello.");
  };
}

async function bodyOf(request: IncomingMessage): Promise<string> {
  let body = "";
  for await (const chunk of request) body += String(chunk);
  return body;
}

createServer((request, response) => {
  const reply = (answer: object) => {
    response.writeHead(200, { "Content-Type": "application/json" });
    response.end(JSON.stringify(answer));
  };
  if (request.method === "GET") {
    reply({ status: "Healthy" });
    return;
  }
  void bodyOf(request).then((body) => {
    const play = played(JSON.parse(body) as Asked);
    reply({ accepted: true });
    play().catch((reason: unknown) => {
      console.error("The scripted turn failed", reason);
    });
  });
}).listen(Number(port), "127.0.0.1");
