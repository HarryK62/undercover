"""The UnderCover app as the Copilot reaches it: with the sign-in of the handler who
asked, and never the agent's key. Its connection is the claim agent's."""

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from agent import api


def at(name: str) -> str:
    """An id as part of a path. The model writes it, so it can't be let choose another
    path."""
    return quote(name, safe="")


@dataclass(frozen=True)
class App:
    """Our app, for one turn of one handler's conversation."""

    # Not shown when this is printed or logged.
    sign_in: str = field(repr=False)
    conversation_id: str
    turn_id: int

    def call(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> Any:
        headers = {"Authorization": f"Bearer {self.sign_in}"}
        return api.send(method, path, headers, body, params)

    def get_me(self) -> dict[str, Any]:
        return self.call("GET", "/me")

    def list_claims(self) -> list[dict[str, Any]]:
        return self.call("GET", "/claims")

    def get_claim(self, claim_id: str) -> dict[str, Any]:
        return self.call("GET", f"/claims/{at(claim_id)}")

    def list_steps(self, claim_id: str) -> list[dict[str, Any]]:
        return self.call("GET", f"/claims/{at(claim_id)}/steps")

    def get_policy(self, policy_id: str) -> dict[str, Any]:
        return self.call("GET", f"/policies/{at(policy_id)}")

    def find_customers(self, name: str) -> list[dict[str, Any]]:
        return self.call("GET", "/customers", params={"name": name})

    def get_customer(self, customer_id: str) -> dict[str, Any]:
        return self.call("GET", f"/customers/{at(customer_id)}")

    def get_latest_dispatch(self) -> dict[str, Any] | None:
        return self.call("GET", "/dispatches/latest")

    def list_evaluations(self) -> list[dict[str, Any]]:
        return self.call("GET", "/evaluations")

    def get_run(self, run_id: int) -> dict[str, Any]:
        return self.call("GET", f"/runs/{run_id}")

    def get_settings(self) -> dict[str, Any]:
        return self.call("GET", "/settings")["settings"]

    def get_payouts_over_limit(self) -> dict[str, int]:
        return self.call("GET", "/payouts-over-limit")

    def start_dispatch(self, agents: int) -> dict[str, Any]:
        return self.call("POST", "/dispatches", {"agents": agents})

    def start_evaluation(
        self, claim_set: str, tiny: bool, agents: int
    ) -> dict[str, Any]:
        body = {"claim_set": claim_set, "tiny": tiny, "agents": agents}
        return self.call("POST", "/evaluations", body)

    def send_back_claim(self, claim_id: str, note: str) -> dict[str, Any]:
        return self.call("POST", f"/claims/{at(claim_id)}/send-back", {"note": note})

    def check_sign_off(self, claim_id: str) -> dict[str, Any]:
        """What signing a claim off would pay, or a refusal with why they can't."""
        return self.call("GET", f"/claims/{at(claim_id)}/sign-off")

    def sign_off(self, claim_id: str) -> dict[str, Any]:
        return self.call("POST", f"/claims/{at(claim_id)}/sign-off")

    def check_amendment(self, claim_id: str, asked: dict[str, Any]) -> dict[str, Any]:
        """What an amended payout would pay, or a refusal with why they can't."""
        return self.call("POST", f"/claims/{at(claim_id)}/amendment/check", asked)

    def amend_claim(
        self, claim_id: str, asked: dict[str, Any], payout: float
    ) -> dict[str, Any]:
        body = {**asked, "payout": payout}
        return self.call("POST", f"/claims/{at(claim_id)}/amendment", body)

    def check_settlement(self, claim_id: str, asked: dict[str, Any]) -> dict[str, Any]:
        """What a decision on a referred claim would do, or a refusal with why not."""
        return self.call("POST", f"/claims/{at(claim_id)}/settlement/check", asked)

    def settle_claim(
        self, claim_id: str, asked: dict[str, Any], payout: float
    ) -> dict[str, Any]:
        body = {**asked, "payout": payout}
        return self.call("POST", f"/claims/{at(claim_id)}/settlement", body)

    @property
    def turn(self) -> str:
        return f"/copilot/conversations/{self.conversation_id}/turns/{self.turn_id}"

    def get_turn_work(self) -> dict[str, Any]:
        return self.call("GET", f"{self.turn}/work")

    def record_step(self, tool: str, kind: str, about: str, asked: str) -> int:
        body = {"tool": tool, "kind": kind, "about": about, "asked": asked}
        return self.call("POST", f"{self.turn}/steps", body)["step_id"]

    def end_step(
        self, step_id: int, state: str, result: str, sources: list[api.Source]
    ) -> None:
        body = {"state": state, "result": result, "sources": sources}
        self.call("POST", f"{self.turn}/steps/{step_id}/end", body)

    def pause_turn(self, card: dict[str, Any]) -> None:
        self.call("POST", f"{self.turn}/pause", card)

    def finish_turn(self, answer: str, model_calls: int, cost: float) -> None:
        body = {"answer": answer, "model_calls": model_calls, "cost": cost}
        self.call("POST", f"{self.turn}/finish", body)

    def fail_turn(self, error: str) -> None:
        self.call("POST", f"{self.turn}/fail", {"error": error})
