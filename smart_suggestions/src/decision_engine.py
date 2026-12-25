"""One model call per decision, returning a validated `Decision`."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import anthropic

from card_schema import Decision

_LOGGER = logging.getLogger(__name__)

MAX_TOKENS = 4000
# USD per million tokens: (input, output, cache read). Used only for the
# spend estimate shown in the panel and the budget stop.
# These are also the only models the panel offers: each takes the request
# this engine sends (effort, structured output, one-hour cache).
PRICES = {
    "claude-fable-5-2": (8.00, 40.00, 0.20),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5": (2.00, 10.00, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
MODEL_NOTES = {
    "claude-fable-5-2": "Most capable, and the most expensive.",
    "claude-opus-5-5": "Best judgment for the price.",
    "claude-opus-5": "Older Opus; costs more than Opus 5.5.",
    "claude-sonnet-5-5": "Half the cost of Opus 5.5; good for everyday use.",
    "claude-sonnet-5": "Older Sonnet.",
    "claude-haiku-5-5": "Very cheap; more likely to miss context.",
}
CACHE_WRITE_1H = 2.0   # multiplier on the input price
# Models whose safety classifiers can decline a request and that support a
# server-side fallback to another model.
_FALLBACK_MODELS = {"claude-fable-5-2", "claude-opus-5-5", "claude-opus-5",
                    "claude-sonnet-5-5"}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class EngineResult:
    decision: object | None = None   # parsed output (a Decision for decide())
    stop_reason: str = ""
    error: str = ""
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    latency_ms: int = 0

    @property
    def est_cost(self) -> float:
        return estimate_cost(self.model, self.input_tokens, self.output_tokens,
                             self.cache_read_tokens, self.cache_write_tokens)


def estimate_cost(model: str, input_tokens: int, output_tokens: int,
                  cache_read: int = 0, cache_write: int = 0) -> float:
    price = PRICES.get(model)
    if price is None:
        return 0.0
    p_in, p_out, p_read = price
    return (input_tokens * p_in + output_tokens * p_out + cache_read * p_read
            + cache_write * p_in * CACHE_WRITE_1H) / 1_000_000


class DecisionEngine:
    def __init__(self, client, model: str = "claude-opus-5-5", effort: str = "low"):
        self._client = client
        self.model = model
        self.effort = effort

    @property
    def available(self) -> bool:
        return self._client is not None

    async def list_models(self) -> tuple[list[dict], str]:
        """(models this API key can use, error). Each: id, name, usable, and
        for usable ones the price per million tokens and a short note."""
        if self._client is None:
            return [], "no API key configured"
        try:
            page = await self._client.models.list(limit=100)
        except anthropic.AuthenticationError:
            return [], "API key rejected"
        except anthropic.APIError as e:
            return [], f"could not list models: {type(e).__name__}"
        out = []
        for m in page.data:
            price = PRICES.get(m.id)
            out.append({
                "id": m.id, "name": getattr(m, "display_name", "") or m.id,
                "usable": price is not None,
                "price_in": price[0] if price else None,
                "price_out": price[1] if price else None,
                "note": MODEL_NOTES.get(m.id, ""),
            })
        out.sort(key=lambda m: (not m["usable"], -(m["price_in"] or 0), m["id"]))
        return out, ""

    async def decide(self, prefix: str, snapshot: str, model: str | None = None) -> EngineResult:
        return await self.ask(prefix, snapshot, Decision, model)

    async def ask(self, prefix: str, snapshot: str, output_format,
                  model: str | None = None) -> EngineResult:
        """One structured-output call. `result.decision` holds the parsed
        `output_format` instance."""
        model = model or self.model
        result = EngineResult(model=model)
        if self._client is None:
            result.error = "no API key configured"
            return result
        kwargs = dict(
            model=model,
            max_tokens=MAX_TOKENS,
            # The prefix is identical all day; decisions are usually more than
            # five minutes apart, hence the one-hour cache entry.
            system=[{"type": "text", "text": prefix,
                     "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
            messages=[{"role": "user", "content": snapshot}],
            output_config={"effort": self.effort},
            output_format=output_format,
        )
        started = time.monotonic()
        try:
            if model in _FALLBACK_MODELS:
                msg = await self._client.beta.messages.parse(
                    betas=[_FALLBACK_BETA], fallbacks="default", **kwargs)
            else:
                msg = await self._client.messages.parse(**kwargs)
        except anthropic.AuthenticationError:
            result.error = "API key rejected"
        except anthropic.RateLimitError:
            result.error = "rate limited"
        except anthropic.APIStatusError as e:
            result.error = f"API error {e.status_code}: {e.message}"
        except anthropic.APIConnectionError:
            result.error = "could not reach the API"
        except Exception as e:  # schema/validation problems from parse()
            result.error = f"{type(e).__name__}: {e}"
        result.latency_ms = int((time.monotonic() - started) * 1000)
        if result.error:
            _LOGGER.warning("decision failed: %s", result.error)
            return result

        usage = msg.usage
        result.input_tokens = usage.input_tokens or 0
        result.output_tokens = usage.output_tokens or 0
        result.cache_read_tokens = getattr(usage, "cache_read_input_tokens", 0) or 0
        result.cache_write_tokens = getattr(usage, "cache_creation_input_tokens", 0) or 0
        result.stop_reason = msg.stop_reason or ""
        if msg.stop_reason != "end_turn":
            # refusal or max_tokens: treat as "no cards this time".
            result.error = f"stopped early: {msg.stop_reason}"
            return result
        result.decision = msg.parsed_output
        if result.decision is None:
            result.error = "no parsed output"
        return result
