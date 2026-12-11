"""Stub models and scripts for the agent's tests. Tests never call a model."""

from typing import Any

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from pydantic import Field


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies in place of a real model.

    It raises each exception in `failures`, one a call, before it replies.
    """

    failures: list[Any] = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.failures:
            raise self.failures.pop(0)
        return super()._generate(messages, stop, run_manager, **kwargs)


def script(*tool_calls, reply, failures=()):
    """Script the model's messages: each tool call in turn, then the reply."""
    messages = [
        AIMessage(
            content="",
            tool_calls=[{"name": name, "args": args, "id": f"{name}-{i}"}],
        )
        for i, (name, args) in enumerate(tool_calls)
    ]
    return [*messages, AIMessage(content=reply)], list(failures)


def calls(*tool_calls, reply, failures=()):
    """A stub model that makes each tool call in turn, then replies."""
    messages, failures = script(*tool_calls, reply=reply, failures=failures)
    return StubModel(messages=iter(messages), failures=failures)


def decision(kind, payout, claim_id="CLM-1001"):
    return (
        "record_decision",
        {
            "claim_id": claim_id,
            "decision": kind,
            "payout": payout,
            "reason": "The reason.",
            "policy_section": "3. Trip Delay",
        },
    )


def timeouts(count):
    return [TimeoutError("The model timed out")] * count
