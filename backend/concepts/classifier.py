"""One strict Responses request using saved, side-to-move engine evidence."""

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from langsmith import traceable
from langsmith.run_helpers import is_traceable_function
from langsmith.wrappers import wrap_openai
from pydantic import BaseModel, ConfigDict, field_validator

from ..coach.position import CoachPosition
from ..coach.responses import CoachResponseError, open_response_client
from ..coach.settings import CoachSettings

CONCEPT_VERSION = 1
CONCEPT_MODEL = "gpt-6-astra"
PROMPT_PATH = Path(__file__).with_name("prompt.md")
Concept = Literal[
    "pawn_structure", "pawn_weakness", "pawn_break", "pawn_tension", "pawn_piece_relationship", "passed_pawn",
    "knight_play", "bishop_play", "rook_play", "queen_play", "piece_coordination",
    "immediate_tactic", "tactical_combination", "underlying_tactic", "tactical_threat",
    "attack_preparation", "attack_execution", "king_defense", "positional_defense", "counterplay",
    "conversion_attack", "conversion_simplification", "conversion_positional",
]


class ConceptOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    concepts: list[Concept]

    @field_validator("concepts")
    @classmethod
    def unique(cls, concepts):
        if len(concepts) != len(set(concepts)):
            raise ValueError("Concept identifiers must be unique.")
        return concepts


@dataclass(frozen=True)
class ConceptSettings(CoachSettings):
    max_output_tokens: int = 8192

    @property
    def reasoning_effort(self) -> Literal["low"]:
        return "low"

    @classmethod
    def from_env(cls):
        # Reuse the backend request timeout, with a separate fixed model/effort
        # and a smaller output budget for this short classification response.
        return cls(timeout_seconds=CoachSettings.from_env().timeout_seconds, model=CONCEPT_MODEL)


def build_request(fen: str, evidence: dict, settings: ConceptSettings | None = None) -> dict:
    settings = settings or ConceptSettings()
    position = CoachPosition.from_fen(fen)
    if (evidence.get("fen") != position.fen or evidence.get("perspective") != position.side_to_move
            or not evidence.get("top_moves")):
        raise ValueError("Classification requires engine evidence for the selected position and side to move.")
    candidates = [{key: move.get(key) for key in ("rank", "uci", "san", "score", "depth", "pv_uci", "pv_san")}
                  for move in evidence["top_moves"]]
    payload = {"fen": position.fen, "side_to_move": position.side_to_move,
               "ascii_board": position.ascii_board, "engine": evidence.get("engine"), "candidates": candidates}
    return {
        "model": CONCEPT_MODEL, "reasoning": {"effort": "low"},
        "max_output_tokens": settings.max_output_tokens, "store": False,
        "text": {"format": {"type": "json_schema", "name": "position_concepts", "strict": True,
                            "schema": ConceptOutput.model_json_schema()}},
        "input": [
            {"role": "system", "content": PROMPT_PATH.read_text(encoding="utf-8")},
            {"role": "user", "content": (
                "Classify this pre-move position. Candidates are ranked best to worst. "
                "All scores are from the side-to-move player's perspective: positive favors that player. "
                "cp means centipawns; mate is signed moves to mate. Respect score bounds and search depths.\n\n"
                + json.dumps(payload, ensure_ascii=False))},
        ],
    }


class ResponsesClassifier:
    def __init__(self, client, settings: ConceptSettings | None = None):
        if not (getattr(client.responses.create, "_coach_traced", False)
                or is_traceable_function(client.responses.create)):
            wrap_openai(client, chat_name="OpenAI Responses")
            client.responses.create._coach_traced = True
        self.client = client
        self.settings = settings or ConceptSettings()

    @traceable(name="classify_position_concepts", run_type="chain")
    async def classify(self, fen: str, evidence: dict, *, game_id: str, move_id: int, decision_ply: int) -> dict:
        request = await asyncio.to_thread(build_request, fen, evidence, self.settings)
        response = await self.client.responses.create(**request)
        if response.status != "completed" or any(
            part.type == "refusal" for item in response.output if item.type == "message" for part in item.content
        ):
            raise CoachResponseError("The concept classifier did not return a complete answer.", response.id)
        try:
            output = ConceptOutput.model_validate_json(response.output_text)
        except ValueError as exc:
            raise CoachResponseError("The concept classifier returned invalid concepts.", response.id) from exc
        return {"concepts": output.concepts, "metadata": {
            "version": CONCEPT_VERSION, "model": response.model, "reasoning_effort": "low",
            "response_id": response.id, "usage": response.usage.model_dump() if response.usage else None,
            "output_raw": response.output_text,
        }}


@asynccontextmanager
async def open_classifier():
    settings = ConceptSettings.from_env()
    async with open_response_client(settings) as client:
        yield ResponsesClassifier(client, settings)
