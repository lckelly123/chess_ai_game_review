"""Public contracts shared by the agent, API, and report validator."""

from typing import Annotated, Literal, Union
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Piece = Literal["pawn", "knight", "bishop", "rook", "queen", "king"]
Phase = Literal["opening", "middlegame", "endgame"]
Sharpness = Literal["Forgiving", "Flexible", "Selective", "Demanding", "Critical"]
Outlook = Literal["Losing", "Worse", "Equal", "Better", "Winning"]
Objective = Literal["Attack", "Defend", "Improve", "Convert"]
Motif = Literal["hanging_piece", "fork", "pin_skewer", "discovered_attack"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Tactical(StrictModel):
    kind: Literal["tactical"]
    directions: list[Literal["missed", "allowed"]]
    motifs: list[Motif]


class Positional(StrictModel):
    kind: Literal["positional"]
    objectives: list[Objective]


class Unclassified(StrictModel):
    kind: Literal["unclassified"]


class SearchFilters(StrictModel):
    # Required keys with empty lists for unrestricted filters also satisfy strict
    # function calling, without null/default ambiguity or a cross-branch AND.
    pieces_moved: list[Piece]
    preferred_pieces: list[Piece]
    phases: list[Phase]
    sharpness: list[Sharpness]
    outlooks: list[Outlook]
    classifications: list[Union[Tactical, Positional, Unclassified]]


class Scope(StrictModel):
    username: str = Field(min_length=1, max_length=50, pattern=r"^[a-zA-Z0-9_-]+$")
    time_class: str | None = Field(default=None, max_length=40)
    time_control: str | None = Field(default=None, max_length=100)

    @field_validator("username", mode="before")
    @classmethod
    def normalize_username(cls, value):
        return value.strip().lower() if isinstance(value, str) else value


class StartInsight(Scope):
    request_id: str

    @field_validator("request_id")
    @classmethod
    def valid_request_id(cls, value):
        return str(UUID(value))


class Evidence(StrictModel):
    game_id: Text
    move_number: int = Field(ge=1)
    player_color: Literal["white", "black"]
    relevance: Text


class Insight(StrictModel):
    title: Text
    finding: Text
    recommendation: Text
    evidence: list[Evidence] = Field(min_length=1)


class InsightReport(StrictModel):
    tactical_insights: list[Insight]
    positional_insights: list[Insight]

    def validate_evidence(self, inspected):
        for insight in self.tactical_insights + self.positional_insights:
            references = [reference_key(item.model_dump()) for item in insight.evidence]
            if len(set(references)) != len(references):
                raise ValueError("An insight cites the same decision more than once.")
            if any(key not in inspected for key in references):
                raise ValueError("Every evidence reference must identify an inspected decision with saved review text.")
            if len(references) < 2:
                raise ValueError("A recurring insight needs at least two distinct inspected decisions; otherwise omit it.")
        return self


def reference_key(record):
    return (record["game_id"], record["move_number"], record["player_color"])


SEARCH_TOOL = {
    "type": "function", "name": "search_mistakes", "strict": True,
    "description": (
        "Search saved player errors in this run's fixed corpus. Empty arrays impose no restriction; "
        "values within a filter and classification branches combine with OR, different filters with AND. "
        "Returns total_matches and complete matching records with saved reviews and player-relative scores. "
        "No pagination. If query_too_broad is returned, narrow filters; no records were silently omitted. "
        "Classifications are imperfect labels; missing explanations are null. All severity levels are pooled."
    ),
    "parameters": SearchFilters.model_json_schema(),
}
