"""OpenRouter chat models that stay inside the free limits.

Every attempt, retries included, passes through one shared RequestMeter, because OpenRouter counts requests
across all free models together (20 a minute, 50 a day without purchased credits).

When OpenRouter has none left for the day, the same call goes to Groq if GROQ_API_KEY is set, trying each model in
GROQ_MODELS until its own daily limit is used up. Outages and per-minute limits do not switch provider.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import deque

import httpx
import openai
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from pydantic import Field

BASE_URL = "https://openrouter.ai/api/v1"
TRIAGE_MODEL = "nvidia/nemotron-3.5-super-vl:free"
SPECIALIST_MODEL = "nvidia/nemotron-3.5-lightning:free"

GROQ_BASE_URL = "https://api.groq.com/openai/v1"
# Free tier, per model: 8,000 tokens a minute and a daily cap, so each one adds to the day's total.
GROQ_MODELS = ("openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b")
GROQ_ATTEMPTS = 6

MAX_PER_MINUTE = 18  # the limit is 20; leave a margin
MAX_PER_TICKET = 12  # stops one looping ticket from using up the day
RETRY_WAITS = (10, 30)  # seconds before the 2nd and 3rd attempts


class DailyLimitReached(RuntimeError):
    """No free requests left today. Resume tomorrow."""


class TicketLimitReached(RuntimeError):
    """One ticket used more model requests than allowed."""


class RequestMeter:
    def __init__(self, per_minute: int = MAX_PER_MINUTE, per_ticket: int = MAX_PER_TICKET) -> None:
        self.per_minute, self.per_ticket = per_minute, per_ticket
        self.remaining_today: int | None = None  # None = unknown
        self.ticket_count = 0
        self.ticket_models: list[str] = []  # which provider and model answered on this ticket
        self.exhausted: set[str] = set()  # Groq models with nothing left today
        self._sent: deque[float] = deque()
        self._lock = asyncio.Lock()

    def start_ticket(self) -> None:
        self.ticket_count = 0
        self.ticket_models = []

    def used(self, model: str) -> None:
        if model not in self.ticket_models:
            self.ticket_models.append(model)

    def count_ticket_request(self) -> None:
        if self.ticket_count >= self.per_ticket:
            raise TicketLimitReached(f"more than {self.per_ticket} model requests on one ticket")
        self.ticket_count += 1

    async def acquire(self) -> None:
        async with self._lock:
            if self.remaining_today is not None and self.remaining_today <= 0:
                raise DailyLimitReached("no free model requests left today")
            self.count_ticket_request()
            now = time.monotonic()
            while self._sent and now - self._sent[0] >= 60:
                self._sent.popleft()
            if len(self._sent) >= self.per_minute:
                await asyncio.sleep(60 - (now - self._sent[0]))
                self._sent.popleft()
            self._sent.append(time.monotonic())
            if self.remaining_today is not None:
                self.remaining_today -= 1


class OpenRouterChat(ChatOpenAI):
    """ChatOpenAI with the shared meter around every attempt."""

    meter: RequestMeter = Field(exclude=True)
    fallback: list[ChatOpenAI] = Field(default_factory=list, exclude=True)
    model_config = {"arbitrary_types_allowed": True}

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        try:
            result = await self._openrouter(messages, stop=stop, run_manager=run_manager, **kwargs)
        except DailyLimitReached:
            if not self.fallback:
                raise
            return await self._groq(messages, stop=stop, run_manager=run_manager, **kwargs)
        self.meter.used(f"OpenRouter {self.model_name}")
        return result

    async def _groq(self, messages, stop=None, run_manager=None, **kwargs):
        for model in self.fallback:
            name = model.model_name
            if name in self.meter.exhausted:
                continue
            for attempt in range(1, GROQ_ATTEMPTS + 1):
                self.meter.count_ticket_request()
                try:
                    result = await model._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
                except openai.RateLimitError as err:
                    if "per day" in str(err):
                        self.meter.exhausted.add(name)
                        break
                    if attempt == GROQ_ATTEMPTS:
                        raise
                    await asyncio.sleep(_retry_after(err))
                # BadRequestError: Groq rejects a malformed tool call from the model; asking again usually works.
                except (openai.APIConnectionError, openai.InternalServerError, openai.BadRequestError):
                    if attempt == GROQ_ATTEMPTS:
                        raise
                    await asyncio.sleep(RETRY_WAITS[0])
                else:
                    self.meter.used(f"Groq {name}")
                    return result
        raise DailyLimitReached("today's free requests are used up on OpenRouter and on every Groq model")

    async def _openrouter(self, messages, stop=None, run_manager=None, **kwargs):
        for wait in (*RETRY_WAITS, None):
            await self.meter.acquire()
            try:
                return await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
            except openai.RateLimitError as err:
                if "per-day" in str(err):
                    self.meter.remaining_today = 0
                    raise DailyLimitReached("OpenRouter says today's free requests are used up") from err
                if wait is None:
                    raise
            # ValueError/TypeError: OpenRouter can answer 200 with an error body and no choices.
            except (openai.APIConnectionError, openai.InternalServerError, ValueError, TypeError):
                if wait is None:
                    raise
            await asyncio.sleep(wait)
        raise AssertionError("unreachable")


def _api_key() -> str:
    load_dotenv()
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY is missing. Put it in .env (never commit that file).")
    return key


def _retry_after(err: openai.RateLimitError) -> float:
    try:
        return min(float(err.response.headers["retry-after"]) + 1, 90.0)
    except (KeyError, ValueError):
        return 30.0


def groq_fallback() -> list[ChatOpenAI]:
    """The Groq models to fall back to, or none if there is no key."""
    load_dotenv()
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        return []
    models = []
    for name in GROQ_MODELS:
        extra = {"reasoning_effort": "low"} if "gpt-oss" in name else {}
        models.append(ChatOpenAI(
            model=name, base_url=GROQ_BASE_URL, api_key=key, temperature=0, max_tokens=1500,
            timeout=120, max_retries=0, use_responses_api=False, **extra,
        ))
    return models


def build_models(meter: RequestMeter) -> tuple[OpenRouterChat, OpenRouterChat]:
    """Return (triage model, specialist model)."""

    def make(name: str) -> OpenRouterChat:
        return OpenRouterChat(
            model=name, base_url=BASE_URL, api_key=_api_key(), temperature=0, max_tokens=8000,
            timeout=120, max_retries=0, use_responses_api=False, meter=meter,
            fallback=groq_fallback(),
        )

    return make(TRIAGE_MODEL), make(SPECIALIST_MODEL)


async def read_daily_remaining() -> int | None:
    """Ask OpenRouter how many free requests are left today. Costs no model request. None if it does not say."""
    async with httpx.AsyncClient(timeout=30) as http:
        res = await http.get(f"{BASE_URL}/key", headers={"Authorization": f"Bearer {_api_key()}"})
    if res.status_code == 401:
        raise SystemExit("OpenRouter does not accept the key in .env. Make a new one at https://openrouter.ai/keys.")
    res.raise_for_status()
    daily = (res.json().get("data") or {}).get("free_model_daily_requests") or {}
    remaining = daily.get("remaining")
    return int(remaining) if remaining is not None else None
