"""The shared language model used by both specialists.

The model gets no tools: it reads text and returns JSON that matches a schema.
It cannot send email, change a ticket, or post an expense. Those happen only
in app/guards, after a manager decision.

To use another provider, implement LanguageModel.generate_json.
"""

from __future__ import annotations

import json
import os
from typing import Any, Protocol

from app.config import settings


class ModelError(RuntimeError):
    """The model could not produce a usable answer. The workflow escalates to a person."""


class ModelRefused(ModelError):
    pass


class StepLimitExceeded(ModelError):
    pass


class LanguageModel(Protocol):
    def generate_json(self, *, task: str, system: str, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        """Return a JSON object matching `schema`. `task` names the call for traces and tests."""
        ...


def strict_object(properties: dict[str, Any]) -> dict[str, Any]:
    """A JSON schema object where every field is required and no others are allowed."""
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def key_status() -> str:
    """'set', 'missing' or 'unrecognized'. Never returns or logs the key itself."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        return "missing"
    return "set" if key.startswith("sk-ant-") else "unrecognized"


def _key_problem() -> str | None:
    # An unrecognized key is refused before any request, so another service's key
    # (for example a Google key pasted by mistake) is never sent to Anthropic.
    if key_status() == "unrecognized":
        return "ANTHROPIC_API_KEY is not an Anthropic key (those start with sk-ant-)"
    return None


class ClaudeModel:
    """Claude via the Anthropic SDK, with structured JSON output."""

    def __init__(self, model: str | None = None, effort: str = "medium", max_tokens: int = 16000,
                 client: Any = None):
        import anthropic

        self.model = model or settings.llm_model or "claude-opus-5-5"
        self.effort = effort
        self.max_tokens = max_tokens
        # Credentials come from ANTHROPIC_API_KEY or an `ant auth login` profile.
        self.client = client or anthropic.Anthropic(timeout=float(settings.run_timeout_seconds))
        self._errors = anthropic

    def check_access(self) -> None:
        """Confirm credentials and the model ID with a free metadata call (no tokens used)."""
        if problem := _key_problem():
            raise ModelError(problem)
        try:
            self.client.models.retrieve(self.model)
        except TypeError as exc:  # the SDK found no credentials at all
            raise ModelError(
                "No Anthropic credentials. Run `ant auth login`, or set ANTHROPIC_API_KEY in .env"
            ) from exc
        except self._errors.AuthenticationError as exc:
            raise ModelError(f"Anthropic credentials were rejected: {exc}") from exc
        except self._errors.NotFoundError as exc:
            raise ModelError(f"Model {self.model!r} is not available to this account") from exc
        except self._errors.APIError as exc:
            raise ModelError(f"Could not reach the Anthropic API: {exc}") from exc

    def generate_json(self, *, task: str, system: str, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        if problem := _key_problem():
            raise ModelError(f"{task}: {problem}")
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                messages=[{"role": "user", "content": prompt}],
                output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
                cache_control={"type": "ephemeral"},
            )
        except self._errors.APIError as exc:
            raise ModelError(f"{task}: model call failed: {exc}") from exc
        except TypeError as exc:  # the SDK found no credentials at all
            raise ModelError(f"{task}: no Anthropic credentials (set ANTHROPIC_API_KEY in .env)") from exc

        if response.stop_reason == "refusal":
            raise ModelRefused(f"{task}: model declined")
        if response.stop_reason == "max_tokens":
            raise ModelError(f"{task}: response was cut off")
        text = next((b.text for b in response.content if b.type == "text"), None)
        if text is None:
            raise ModelError(f"{task}: no text in response")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ModelError(f"{task}: invalid JSON") from exc


class BudgetedModel:
    """Caps model calls per workflow run (proposal §8: bound model steps)."""

    def __init__(self, inner: LanguageModel, max_calls: int | None = None):
        self.inner = inner
        self.max_calls = max_calls if max_calls is not None else settings.max_model_steps
        self.calls: list[str] = []

    def generate_json(self, *, task: str, system: str, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        if len(self.calls) >= self.max_calls:
            raise StepLimitExceeded(f"more than {self.max_calls} model calls in one run")
        self.calls.append(task)
        return self.inner.generate_json(task=task, system=system, prompt=prompt, schema=schema)


def default_model() -> LanguageModel:
    provider = settings.llm_provider or "anthropic"
    if provider != "anthropic":
        raise ModelError(f"LLM_PROVIDER={provider!r} is not implemented; add a LanguageModel for it")
    return ClaudeModel()
