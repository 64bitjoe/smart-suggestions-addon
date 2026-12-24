"""The shape of a model decision. Used as the structured-output schema."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel

CardKind = Literal["action", "heads_up", "insight", "routine"]


class Action(BaseModel):
    label: str
    service: str                      # e.g. "light.turn_on"
    entity_id: str
    brightness_pct: Optional[int] = None
    percentage: Optional[int] = None
    temperature: Optional[float] = None
    volume_level: Optional[float] = None
    position: Optional[int] = None


class Card(BaseModel):
    kind: CardKind
    topic_key: str                    # stable slug, e.g. "den-movie-lighting"
    title: str
    body: str
    reason: str                       # why now, one sentence
    area: Optional[str] = None
    priority: int                     # 1 (highest) to 3
    actions: list[Action]
    expires_in_minutes: int
    based_on: list[str]


class Decision(BaseModel):
    cards: list[Card]
    retire: list[str]
