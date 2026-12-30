"""Stub models and scripts for the agent's tests. Tests never call a model."""

import itertools
import json
import re
from typing import Any

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from pydantic import Field

from agent import api
from agent.harness import claim_graphs
from backend.tests.decisions import calculated


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies in place of a real model.

    It raises each exception in `failures`, one a call, before it replies. On
    call number `stop_at` it raises KeyboardInterrupt, as Ctrl-C would. Before an
    approval it puts a matching calculation on a claim that has none, unless
    `calculates` is off, so that a script needn't.
    """

    failures: list[Any] = Field(default_factory=list)
    seen: list[str] = Field(default_factory=list)
    stop_at: int = 0
    calculates: bool = True

    def bind_tools(self, tools, **kwargs):
        return self

    def with_structured_output(self, schema, **kwargs):
        def answer(messages: Any) -> dict[str, Any]:
            return {"raw": self.invoke(messages)}

        return RunnableLambda(answer)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(messages[-1].text)
        if len(self.seen) == self.stop_at:
            raise KeyboardInterrupt
        if self.failures:
            raise self.failures.pop(0)
        result = super()._generate(messages, stop, run_manager, **kwargs)
        if self.calculates:
            put_calculation(messages, result.generations[0].message)
        return result


def put_calculation(messages: Any, reply: Any) -> None:
    """Have the calculation a scripted approval needs on the claim it is about."""
    for call in getattr(reply, "tool_calls", []):
        if call["args"].get("decision") == "approve":
            asked = next(m.text for m in messages if m.type == "human")
            claim_id = re.findall(r"work claim (\S+)\.", asked)[0]
            calculated(claim_id, call["args"]["payout"])


def script(*turns, reply, failures=()):
    """Script the model's messages: each turn in order, then the reply.

    A turn is a (tool name, args) call, or a text reply the agent is sent back from.
    """
    messages = [
        AIMessage(content=turn)
        if isinstance(turn, str)
        else AIMessage(
            content="",
            tool_calls=[{"name": turn[0], "args": turn[1], "id": f"{turn[0]}-{i}"}],
        )
        for i, turn in enumerate(turns)
    ]
    return [*messages, AIMessage(content=reply)], list(failures)


def calls(*tool_calls, reply, failures=(), cost=0.0):
    """A stub model that makes each tool call in turn, then replies. Each of its
    messages reports its usage as OpenRouter does."""
    messages, failures = script(*tool_calls, reply=reply, failures=failures)
    for message in messages:
        message.response_metadata = {
            "token_usage": {"prompt_tokens": 100, "completion_tokens": 10, "cost": cost}
        }
    return StubModel(messages=iter(messages), failures=failures)


def answered(text, cost=0.0):
    """A model's message, with its usage as OpenRouter reports it."""
    usage = {"prompt_tokens": 100, "completion_tokens": 10, "cost": cost}
    return AIMessage(content=text, response_metadata={"token_usage": usage})


def screening(reason=None, cost=0.0):
    """The security check's answer: why it flags a claim, or that it's fine."""
    found = {"reason": reason or "Fine.", "instructions_found": reason is not None}
    return answered(json.dumps(found), cost)


def checker(*answers, failures=()):
    """A stub for the security check's model. It passes every claim unless it is given
    answers."""
    messages = iter(answers) if answers else itertools.repeat(screening())
    return StubModel(messages=messages, failures=list(failures))


def claim_graph(llm, saver, check=None, evaluation=False):
    """The current version's claim graph for one claim run, on stub models."""
    used = api.get_current_configuration()
    return claim_graphs(
        llm, check or checker(), used, lambda: saver, evaluation=evaluation
    )()


def decision(kind, payout):
    return (
        "record_decision",
        {
            "decision": kind,
            "payout": payout,
            "reason": "The reason.",
            "section": "3. Trip Delay",
        },
    )


def timeouts(count):
    return [TimeoutError("The model timed out")] * count
