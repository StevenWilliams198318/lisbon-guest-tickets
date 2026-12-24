"""OpenRouter chat models that stay inside the free limits.

Every attempt, retries included, passes through one shared RequestMeter, because OpenRouter counts requests
across all free models together (20 a minute, 50 a day without purchased credits).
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
        self._sent: deque[float] = deque()
        self._lock = asyncio.Lock()

    def start_ticket(self) -> None:
        self.ticket_count = 0

    async def acquire(self) -> None:
        async with self._lock:
            if self.remaining_today is not None and self.remaining_today <= 0:
                raise DailyLimitReached("no free model requests left today")
            if self.ticket_count >= self.per_ticket:
                raise TicketLimitReached(f"more than {self.per_ticket} model requests on one ticket")
            now = time.monotonic()
            while self._sent and now - self._sent[0] >= 60:
                self._sent.popleft()
            if len(self._sent) >= self.per_minute:
                await asyncio.sleep(60 - (now - self._sent[0]))
                self._sent.popleft()
            self._sent.append(time.monotonic())
            self.ticket_count += 1
            if self.remaining_today is not None:
                self.remaining_today -= 1


class OpenRouterChat(ChatOpenAI):
    """ChatOpenAI with the shared meter around every attempt."""

    meter: RequestMeter = Field(exclude=True)
    model_config = {"arbitrary_types_allowed": True}

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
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


def build_models(meter: RequestMeter) -> tuple[OpenRouterChat, OpenRouterChat]:
    """Return (triage model, specialist model)."""

    def make(name: str) -> OpenRouterChat:
        return OpenRouterChat(
            model=name, base_url=BASE_URL, api_key=_api_key(), temperature=0, max_tokens=8000,
            timeout=120, max_retries=0, use_responses_api=False, meter=meter,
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
