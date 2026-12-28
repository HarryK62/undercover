# The claims pilot

From the head of claims operations at UnderCover Travel Insurance.

## How claims work today

UnderCover sells travel insurance on three plans: Economy, Premium and First. Our three claims handlers work through a queue of claims by hand. For each claim, a handler reads the customer's story and documents and checks them against the policy and our policy wording. Then they approve the claim with a payout, decline it or refer it. A claim is referred when it needs someone's judgment or more information, as the claims manual explains.

## The pilot

We want an AI agent, the UnderCover Agent, to work the queue the way a handler does. For each claim it should:

- read the claim, the customer's policy and claim history, and the sections of the policy wording and the claims manual that the claim needs
- approve, decline or refer the claim
- work out the payout with our payout rules when it approves
- explain the decision in two or three sentences, along with the relevant section of the policy
- pay an approval, once a handler has signed off if the payout needs it

When the agent approves a payout that needs a sign-off, it waits for a handler. As soon as one signs off on the claim's page, the agent pays the claim, without working it again. If the agent is stopped partway through a claim, by a crash or a restart, it carries on from where it stopped at the next dispatch. Either way, a claim is decided once and paid once.

A handler starts a dispatch from the queue page and chooses how many claims are worked at once, from 1 to 25. A dispatch works every claim left in progress and every waiting claim, oldest submitted first. A claim that fails is tried once more, and one that fails twice is left for a handler. One bad claim never stops the rest.

Our goal is to handle claims straight through, as accurately as our handlers do.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off or decided.
- Each claim in full, with the agent's decision and its reasons.
- What the agent is doing on a claim while it works, step by step.
- The agent's instructions, read only.
- The latest dispatch: where each of its claims stands, what it cost and how long it took, and when it ends a summary of what was approved, declined and referred, and what still needs a handler.
- The Scoreboard: how often the agent agrees with our handlers on our two labelled sets of claims, what its mistakes would cost, and its cost and time per claim. An evaluation works copies of the claims, so it never changes the queue.

## Rules

- A payout over $1,000 needs a handler's sign-off. The agent can approve such a claim, but the payment waits until a handler signs off. The system must block the payment until then, even if the agent tries to pay.
- Decisions follow the policy wording, and the claims manual for what the wording does not settle, such as a third claim within 12 months, losses to wild animals and meals without receipts. The agent looks up the sections it needs, as a handler does, and the claim page shows what it read.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The agent must never see them.
- Amounts are in US dollars.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the plans, the handlers, the policy wording and the claims manual. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue.

## Not for now

- No sign-in. Everyone who uses the screens sees everything.
- No real payments.
- No messages to customers.