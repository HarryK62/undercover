"""Stub models and scripts for the agent's tests. Tests never call a model."""

from typing import Any

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from pydantic import Field


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies in place of a real model.

    It raises each exception in `failures`, one a call, before it replies. On
    call number `stop_at` it raises KeyboardInterrupt, as Ctrl-C would.
    """

    failures: list[Any] = Field(default_factory=list)
    seen: list[str] = Field(default_factory=list)
    stop_at: int = 0

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(messages[-1].text)
        if len(self.seen) == self.stop_at:
            raise KeyboardInterrupt
        if self.failures:
            raise self.failures.pop(0)
        return super()._generate(messages, stop, run_manager, **kwargs)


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


def decision(kind, payout):
    return (
        "record_decision",
        {
            "decision": kind,
            "payout": payout,
            "reason": "The reason.",
            "policy_section": "3. Trip Delay",
        },
    )


def timeouts(count):
    return [TimeoutError("The model timed out")] * count
