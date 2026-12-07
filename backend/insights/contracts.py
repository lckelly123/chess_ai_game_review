"""Public contracts shared by the agent, API, and report validator."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from ..performance import CONCEPT_PILLARS, ENDGAME_TYPES, PILLARS

MiddlegameCategory = Literal[tuple([pillar["id"] for pillar in PILLARS] + list(CONCEPT_PILLARS))]
Pillar = Literal[tuple(pillar["id"] for pillar in PILLARS)]
Concept = Literal[tuple(CONCEPT_PILLARS)]
EndgameMaterial = Literal[ENDGAME_TYPES]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SearchFilters(StrictModel):
    opening_families: list[Text]
    middlegame_categories: list[MiddlegameCategory]
    endgame_materials: list[EndgameMaterial]
    error: Literal["yes", "no", "either"]

    @model_validator(mode="after")
    def one_category_family(self):
        if sum(bool(values) for values in (
                self.opening_families, self.middlegame_categories, self.endgame_materials)) > 1:
            raise ValueError("Populate at most one category array per search.")
        return self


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
    primary_pillars: list[Pillar]
    concepts: list[Concept]
    title: Text
    summary: Text
    finding: Text
    recommendation: Text
    evidence: list[Evidence] = Field(min_length=2)

    @model_validator(mode="after")
    def valid_classifications(self):
        if len(set(self.primary_pillars)) != len(self.primary_pillars) or len(set(self.concepts)) != len(self.concepts):
            raise ValueError("Takeaway pillar and concept identifiers must be unique.")
        if any(CONCEPT_PILLARS[concept] not in self.primary_pillars for concept in self.concepts):
            raise ValueError("Each takeaway concept must belong to an assigned primary pillar.")
        return self


class InsightReport(StrictModel):
    takeaways: list[Insight]

    def validate_evidence(self, inspected):
        for insight in self.takeaways:
            references = [reference_key(item.model_dump()) for item in insight.evidence]
            if len(set(references)) != len(references):
                raise ValueError("An insight cites the same decision more than once.")
            if any(key not in inspected for key in references):
                raise ValueError("Every evidence reference must identify an inspected middlegame error with saved review text.")
            if len(references) < 2:
                raise ValueError("A recurring insight needs at least two distinct inspected decisions; otherwise omit it.")
        return self


def reference_key(record):
    return (record["game_id"], record["move_number"], record["player_color"])


SEARCH_TOOL = {
    "type": "function", "name": "search_decisions", "strict": True,
    "description": (
        "Search reliably graded player decisions from complete timelines in this run's fixed corpus. "
        "All four keys are required. Populate at most one category array; values combine with OR. "
        "All arrays empty removes category restrictions. Category searches apply only to their phase; "
        "pillars include their concepts, with each decision returned once. Copy opening family names "
        "from the supplied statistics. Error yes selects Inaccuracy/Mistake/Blunder, no selects "
        "Best/Excellent/Good, either includes both. Uncertain and ungraded moves are excluded. "
        "Returns total_matches and complete matching records with saved reviews and player-relative scores. "
        "No pagination or result-size cap; all matching records are returned. "
        "Category labels describe positional demands, not error causes. Missing explanations are null."
    ),
    "parameters": SearchFilters.model_json_schema(),
}
