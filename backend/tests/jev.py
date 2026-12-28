"""A stand-in for the judge, so the tests never reach OpenRouter."""

from collections.abc import Awaitable, Callable
from typing import Any

from openrouter.components import DecisionsResponse

COST = 0.00004


def answers(*likely: float, grounds=0.9, section=0.2) -> DecisionsResponse:
    """The judge's reply, from how likely it finds F, C, B and A."""
    grade: dict[str, Any] = {
        "type": "score",
        "score": sum(i * p for i, p in enumerate(likely)),
    }
    if likely:
        grade["probabilities"] = {str(i): p for i, p in enumerate(likely)}
    return DecisionsResponse.model_validate(
        {
            "model": "typesafe/jev-1.13",
            "usage": {"input_tokens": 400, "output_tokens": 3, "cost": COST},
            "answers": {
                "grade": grade,
                "same_grounds": {"type": "noul", "noul": grounds},
                "same_section": {"type": "noul", "noul": section},
            },
        }
    )


async def always_b(**call: Any) -> DecisionsResponse:
    return answers(0, 0, 1, 0)


class Judge:
    """What the judge was asked, and how it replies."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.reply: Callable[..., Awaitable[DecisionsResponse]] = always_b

    async def create_async(self, **call: Any) -> DecisionsResponse:
        self.calls.append(call)
        return await self.reply(**call)
