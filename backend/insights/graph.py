"""Responses function-calling loop, shared by FastAPI and LangSmith Studio."""

import asyncio
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.channels import EphemeralValue
from langsmith import get_current_run_tree
from langsmith.run_helpers import is_traceable_function
from langsmith.wrappers import wrap_openai
from pydantic import ValidationError

from ..coach.responses import CoachResponseError, open_response_client
from .contracts import InsightReport, SEARCH_TOOL, Scope, reference_key
from .data import reviewed, search_tool
from .storage import InsightStore

PROMPT = Path(__file__).with_name("prompt.md")


@dataclass(frozen=True)
class InsightSettings:
    model: str = "gpt-6-astra"
    reasoning_effort: str = "xhigh"
    max_output_tokens: int = 16384
    timeout_seconds: int = 600
    run_timeout_seconds: int = 1200
    max_model_calls: int = 12
    max_search_calls: int = 24
    max_result_chars: int = 60000
    max_context_chars: int = 300000

    @classmethod
    def from_env(cls):
        defaults = cls()
        values = {}
        for name in cls.__dataclass_fields__:
            raw = os.getenv("INSIGHT_" + name.upper(), str(getattr(defaults, name)))
            values[name] = raw if name in ("model", "reasoning_effort") else int(raw)
        if any(value <= 0 for value in values.values() if type(value) is int):
            raise ValueError("Insight limits must be positive integers.")
        if values["reasoning_effort"] not in ("low", "medium", "high", "xhigh"):
            raise ValueError("Unsupported insight reasoning effort.")
        return cls(**values)


class InsightInput(TypedDict, total=False):
    snapshot_id: Annotated[str | None, EphemeralValue(str | None)]
    username: Annotated[str | None, EphemeralValue(str | None)]
    time_class: Annotated[str | None, EphemeralValue(str | None)]
    time_control: Annotated[str | None, EphemeralValue(str | None)]


class InsightState(InsightInput, total=False):
    snapshot: dict[str, Any]
    history: list[dict[str, Any]]
    pending: list[dict[str, Any]]
    inspected: list[list[Any]]
    audit: list[dict[str, Any]]
    usage: dict[str, Any]
    model_calls: int
    search_calls: int
    report: dict[str, Any] | None
    response_id: str | None
    trace_id: str | None
    trace_url: str | None
    deadline: float


def sum_usage(left, right):
    result = dict(left)
    for key, value in (right or {}).items():
        if isinstance(value, dict):
            result[key] = sum_usage(result.get(key, {}), value)
        elif type(value) is int:
            result[key] = result.get(key, 0) + value
    return result


def trace_reference():
    run = get_current_run_tree()
    if run is None:
        return {"trace_id": None, "trace_url": None}
    while run.name != "analytics_coach" and run.parent_run is not None:
        run = run.parent_run
    try:
        url = run.get_url()
    except Exception:
        url = None
    return {"trace_id": str(run.trace_id), "trace_url": url}


def build_insight_graph(*, store=None, model_call=None, settings=None, progress=None):
    # Construction does not open a DB connection or contact a model. Studio can
    # load the graph before credentials or an app snapshot are available.
    async def notify(state):
        if progress:
            await progress(state)

    def limits():
        return settings or InsightSettings.from_env()

    async def prepare(state: InsightInput):
        repository = store or InsightStore(os.getenv("DATABASE_URL", ""))
        if state.get("snapshot_id"):
            snapshot = await asyncio.to_thread(repository.snapshot, state["snapshot_id"])
        else:
            scope = Scope.model_validate({key: state.get(key) for key in ("username", "time_class", "time_control")})
            prompt = await asyncio.to_thread(PROMPT.read_text, encoding="utf-8")
            snapshot = await asyncio.to_thread(repository.prepare, scope.model_dump(), prompt)
        if not snapshot["coverage"]["reviewed_errors"]:
            raise ValueError("No saved error reviews are available for this analysis scope.")
        # Explicitly clear per-investigation state when a Studio thread is reused.
        initial = {key: snapshot[key] for key in ("scope", "analytics", "definitions", "coverage")}
        result = {"snapshot": snapshot, "history": [
            {"role": "system", "content": snapshot["prompt"]},
            {"role": "user", "content": json.dumps(initial, ensure_ascii=False)}],
            "pending": [], "inspected": [], "audit": [], "usage": {},
            "model_calls": 0, "search_calls": 0, "report": None, "response_id": None,
            "deadline": time.monotonic() + limits().run_timeout_seconds,
            **(await asyncio.to_thread(trace_reference))}
        await notify(result)
        return result

    async def call_model(state: InsightState):
        config = limits()
        if state["model_calls"] >= config.max_model_calls:
            raise ValueError("The investigation reached its model-call limit without a valid report.")
        if len(json.dumps(state["history"], ensure_ascii=False)) > config.max_context_chars:
            raise ValueError("The investigation exceeded its context budget. Run again with a smaller time-control scope.")
        final_turn = state["model_calls"] + 1 >= config.max_model_calls or state["search_calls"] >= config.max_search_calls
        request = {"model": config.model, "reasoning": {"effort": config.reasoning_effort},
            "max_output_tokens": config.max_output_tokens, "store": False, "truncation": "disabled",
            "include": ["reasoning.encrypted_content"], "tools": [SEARCH_TOOL],
            "tool_choice": "none" if final_turn else "auto", "parallel_tool_calls": False,
            "text": {"format": {"type": "json_schema", "name": "analytics_insights", "strict": True,
                                "schema": InsightReport.model_json_schema()}},
            "input": state["history"]}
        if final_turn:
            request["input"] = [*state["history"], {"role": "developer", "content":
                "The investigation budget is ending. Return your final report using only inspected evidence. Omit unsupported findings; empty arrays are valid."}]
        # Studio and app runs share the same elapsed-time bound.
        async with asyncio.timeout(max(0, state["deadline"] - time.monotonic())):
            if model_call:
                response = await model_call(request)
            else:
                async with open_response_client(config) as client:
                    if not is_traceable_function(client.responses.create):
                        wrap_openai(client, chat_name="Analytics coach Responses")
                    response = await client.responses.create(**request)
        # SDK attributes such as async_ have different wire names. The next
        # Responses call must receive API aliases, including opaque reasoning.
        raw = response if isinstance(response, dict) else response.model_dump(mode="json", by_alias=True, exclude_none=True)
        output = raw.get("output") or []
        update = {"model_calls": state["model_calls"] + 1,
                  "usage": sum_usage(state["usage"], raw.get("usage")), "response_id": raw.get("id"),
                  "history": [*request["input"], *output],
                  "pending": [item for item in output if item.get("type") == "function_call"]}
        await notify({**state, **update})
        if raw.get("status") != "completed":
            raise CoachResponseError("The investigation returned an incomplete response.", raw.get("id", ""))
        if any(part.get("type") == "refusal" for item in output if item.get("type") == "message" for part in item.get("content", [])):
            raise CoachResponseError("The model declined this investigation.", raw.get("id", ""))
        return update

    async def execute_searches(state: InsightState):
        config = limits()
        search = search_tool(state["snapshot"]["records"], config.max_result_chars)
        history, audit = list(state["history"]), list(state["audit"])
        inspected = {tuple(key) for key in state["inspected"]}
        count = state["search_calls"]
        for call in state["pending"]:
            count += 1
            arguments = None
            try:
                if count > config.max_search_calls:
                    raise ValueError("Search budget exhausted. Return a report using inspected evidence.")
                if call["name"] != "search_mistakes":
                    raise ValueError("Only search_mistakes is available.")
                arguments = json.loads(call["arguments"])
                if not isinstance(arguments, dict):
                    raise ValueError("Search arguments must be an object.")
                result = await asyncio.to_thread(search, **arguments)
            except (ValueError, ValidationError) as exc:
                result = {"error": "invalid_search", "message": str(exc)}
            for record in result.get("results", []):
                if reviewed(record):
                    inspected.add(reference_key(record))
            history.append({"type": "function_call_output", "call_id": call["call_id"],
                            "output": json.dumps(result, ensure_ascii=False)})
            audit.append({"call_id": call["call_id"], "arguments": arguments, "raw_arguments": call["arguments"],
                          "result": result})
        update = {"history": history, "audit": audit, "inspected": [list(key) for key in sorted(inspected)],
                  "pending": [], "search_calls": count}
        await notify({**state, **update})
        return update

    async def validate_report(state: InsightState):
        messages = [item for item in state["history"] if item.get("type") == "message" and item.get("role") == "assistant"]
        text = "".join(part.get("text", "") for part in (messages[-1].get("content", []) if messages else []) if part.get("type") == "output_text")
        try:
            report = InsightReport.model_validate_json(text).validate_evidence({tuple(key) for key in state["inspected"]})
        except ValueError as exc:
            raise CoachResponseError("The investigation returned an invalid report or unsupported evidence references.", state.get("response_id") or "") from exc
        return {"report": report.model_dump()}

    builder = StateGraph(InsightState, input_schema=InsightInput)
    builder.add_node("prepare_snapshot", prepare)
    builder.add_node("call_model", call_model)
    builder.add_node("search_mistakes", execute_searches)
    builder.add_node("validate_report", validate_report)
    builder.add_edge(START, "prepare_snapshot")
    builder.add_edge("prepare_snapshot", "call_model")
    builder.add_conditional_edges("call_model", lambda state: "search_mistakes" if state["pending"] else "validate_report",
                                  ["search_mistakes", "validate_report"])
    builder.add_edge("search_mistakes", "call_model")
    builder.add_edge("validate_report", END)
    return builder.compile(name="analytics_coach")


graph = build_insight_graph()
