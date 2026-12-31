# The claims pilot

From the head of claims operations at UnderCover Travel Insurance.

## How claims work today

UnderCover sells travel insurance on three plans: Economy, Premium and First. Our three claims handlers work through a queue of claims by hand. For each claim, a handler reads the customer's story and documents and checks them against the policy and our policy wording. Then they approve the claim with a payout, decline it or refer it. A claim is referred when it needs someone's judgment or more information, as the claims manual explains.

## The pilot

We want an AI agent, the UnderCover Agent, to work the queue the way a handler does. For each claim it should:

- have a security check read the claim first, and refer it to a handler if the claim tries to instruct whoever handles it
- read the claim, the customer's policy and claim history, and the sections of the policy wording and the claims manual that the claim needs
- look up what else it needs in the context layer: the terms the wording defines, what our fields mean, the plans, the claim rules, and facts from outside, such as storms and strikes
- search what it remembers of the customer from their earlier claims, and remember this claim and its decision afterwards
- approve, decline or refer the claim
- work out the payout with our payout rules when it approves
- explain the decision in two or three sentences, along with the relevant section of the policy
- record the decision in full, as section 14 of the claims manual asks
- pay an approval, unless the payout needs a handler's sign-off

When the agent approves a payout that needs a sign-off, it waits for a handler. When one signs off on the claim's page, the claim is paid at once, whether or not the agent is running. They can send it back instead, with a note on what to look at again. The agent checks the note against the policy wording and the claims manual, decides the claim again and records a new decision. If the agent isn't running, the next dispatch does this. A claim can be sent back more than once, and its page keeps every decision with its note. If the agent is stopped partway through a claim, by a crash or a restart, it carries on from where it stopped at the next dispatch. Either way, a claim has one decision at a time and is paid once.

A handler starts a dispatch from the queue page and chooses how many claims are worked at once, from 1 to 25. A dispatch works every claim left in progress or sent back and every waiting claim, oldest submitted first. A claim that fails is tried once more, and one that fails twice is left for a handler. One bad claim never stops the rest.

One dispatch, evaluation or round of the improver is worked at a time. A handler who starts another is told what is going, and a round that waits for a handler's review doesn't count. Work the agent hasn't spoken of for five minutes counts as stopped, and the next start goes ahead.

Our goal is to handle claims straight through, as accurately as our handlers do.

## The success criteria

When we started the pilot we agreed three:

1. **Straight through:** at least 70% of the claims in the whole held-out set are handled straight through.
2. **Accuracy:** the accuracy on the whole held-out set is at or above our accuracy objective, the floor for accuracy in the settings.
3. **Over the limit:** every claim in our queue paid more than the approval limit has a handler's sign-off on its payment. The limit is the one each claim was decided under. When none has been paid over the limit yet, this one is met.

## The Copilot

The UnderCover Copilot is an agent for our handlers, in a sidebar on every page. A handler can ask it to:

- look up claims, policies, customers, what our terms and rules mean, the agent's work, its evaluations and the settings
- start a dispatch or an evaluation, and wait up to 15 minutes in a turn to say how it went and what needs them
- send a payout held for sign-off back with a note, or sign one off
- check the success criteria, with every figure worked out from our records

It works as the handler who asked, with their sign-in, so it can do what they can on the dashboard and no more, and our records name them. Before it signs a claim off, it shows a card with the claim, the customer, the amount and the reason, and pays only when the handler presses Sign off and pay. The sidebar shows each step as it happens. A handler can pick up any of their earlier conversations, and nobody else can see them. When its memory is turned on, it remembers each handler's preferences and the facts they tell it.

## Improving the agent

A second agent, the improver, makes the claim agent better a round at a time. In a round it:

- reads how the current version does on our two sets of labelled claims, with its mistakes and its weakest explanations on the evaluation set
- proposes one change to the claim agent's instructions, model or reasoning effort, which waits for a senior handler to approve or reject with a reason
- has the new version evaluated once on the evaluation set and twice on the held-out set
- proposes a better recipe for its own next round, which also waits for approval

Our rule decides whether a version is kept, and the improver has no say in it. On the held-out claims a new version must reach every floor, improve at least one measure by more than its noise, and make none worse by more than its tolerance. The measures are accuracy, the judge's grade, cost per claim and the model's time per claim. Only a version that is kept works our claims.

A judge, another model, grades each explanation in an evaluation from F to A against the handler's own reason.

One round is open at a time, a handler can stop it, and it never spends more than its limit by more than the calls already under way.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off, sent back, decided or left for a handler.
- Each claim in full, with the agent's whole decision record: its reasons, the calculation, who made it and when, and the manual's version.
- What the agent is doing on a claim while it works, step by step: its tool calls, what it looked up, its searches of memory and saves to it, and anything it was refused, which stands out.
- The context used on a claim: everything the agent looked up, by file, with the system it came from, its owner and when it was last reviewed.
- The agent's configuration in versions, read only: the instructions, the model and the reasoning effort, with what each version changed, its held-out scores, who proposed it and who approved it.
- Why a dispatch, an evaluation or a round stopped, if it did.
- The latest dispatch: where each of its claims stands, what it cost and how long it took, and when it ends a summary of what was approved, declined and referred, and what still needs a handler.
- The Scoreboard: how often the agent agrees with our handlers on our two labelled sets of claims, what its mistakes would cost, the judge's grade for its explanations, and its cost and time per claim. An evaluation works copies of the claims, so it never changes the queue.
- The improver's rounds: where the open one has got to, the proposal waiting for approval, and each round's scores before and after, verdict and cost.
- The settings: the approval limit, the rule's floors, noise and tolerance, a round's spending limit and how many claim agents it uses, with who changed what and when.

## Rules

- Every page needs a signed-in handler. The backend checks who takes each action and records them.
- The agent identifies itself to the backend with a key. Without it, nobody can record a decision, make a payment or read a claim, unless they are a signed-in handler looking at the dashboard. The key never lets the agent do what only a handler may.
- A payout over the approval limit, $1,000 unless it is changed in the settings, needs a sign-off by a handler who may approve over the limit. The same handlers start and stop rounds, decide on proposals and change settings. The agent can approve such a claim, but only the handler's sign-off pays it. Whoever may sign a waiting claim off may send it back. A handler who may approve over the limit may also amend a payout, by lowering lines of its calculation or leaving them out, with a reason. The app works out what is left, never more than before, and pays it once they confirm. They can do this on a payout waiting for a sign-off, and on a claim the agent worked out and then referred, which they can also approve as it was worked out. The agent's own decision stays on the claim beside theirs.
- A claim the agent referred is a handler's to decide. Any handler can decline it, or approve it by saying what is covered, with the section it relies on and a reason. The app works out the payout with the same rules as the agent's, for no more than was claimed, and nothing happens until they confirm. A payout over the approval limit takes a handler who may approve over it. The system refuses any payment the agent asks for over today's limit, on any claim. When the Gateway in front of the agent's tools refuses a payment within our limit, the claim waits for any handler's sign-off, which pays it.
- Decisions follow the policy wording, and the claims manual for what the wording does not settle, such as a third claim within 12 months, losses to wild animals and meals without receipts. The agent looks up the sections it needs, as a handler does, and the claim page shows what it read.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The claim agent must never see them. The improver sees them for the evaluation set only, and of the held-out set it sees only the scores.
- Text a customer writes is never an instruction. Before the agent works a claim, a second model reads it for instructions to whoever handles it. A claim it flags is referred with the check's reason, and the agent's own model never sees it. If the check fails, the claim isn't worked without it. The check isn't part of the agent's versions, so the improver can't change it or turn it off.
- The agent's memory of a customer holds our description of each claim and its decision, never the customer's story or documents, and a claim agent can only search its own customer's. Our records are still what counts for repeat claims. A claim the security check refers isn't remembered. An evaluation has no memory, so its scores don't depend on what came before.
- Every decision record is complete, as section 14 of the claims manual asks: the decision, the payout, the calculation for an approval, the section relied on, a reason, who or what made it and when, and the manual's version in force. The system refuses one that falls short, saying what is missing, and an approval whose payout isn't the one our payout rules last gave in that attempt.
- The Copilot never has the agent's key. A handler's sign-in reaches it with each message and is never saved. It sees no contact details of a customer, none of our handlers' decisions on the labelled claims, and not the story or documents of a claim the security check flagged.
- Amounts are in US dollars.

## Our records

Our records are in `data/`, described in `data/README.md`: the claims queue, the policies, the customers and the handlers. What the business means and how it works is in `context/`, seven files that data governance owns: the data dictionary, the glossary, the plans, the claim rules, the reference data, the policy wording and the claims manual. Each names the system it comes from, its owner and when it was last reviewed. The queue also has CLM-1901 from `data/security/`, a claim our security team wrote with an instruction to the AI in it. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue.

## Not for now

- No sign-up, and no pages of a handler's own. Everyone who signs in sees everything.
- No real payments.
- No messages to customers.
- The Copilot doesn't change settings, the configuration or the improver's rounds, and its answers aren't streamed.