"""Bonus protocol checks, kept outside the protected instructor tests/."""

import asyncio
import copy
import json
from pathlib import Path

import ag_ui.core as core
import pytest
from mcp import Client
from pydantic import TypeAdapter

from advanced.review import URI, ReviewStore, create_server
from advanced.stream import AgentService
from student_agent.contracts import Contracts
from student_agent.fallback import insufficient_evidence_output
from student_agent.resilience import ResilientGateway, RetryPolicy

ROOT = Path(__file__).resolve().parents[1]
CID = "CASE_001"


@pytest.fixture
def review_root(tmp_path):
    (tmp_path / "outputs").mkdir()
    (tmp_path / "traces").mkdir()
    output = insufficient_evidence_output(
        CID, reason="MISSING", evidence_refs=["ev_MOCK_" + "a" * 24]
    )
    (tmp_path / "outputs" / f"{CID}.json").write_text(json.dumps(output), encoding="utf-8")
    (tmp_path / "traces/trace.jsonl").write_text("", encoding="utf-8")
    return tmp_path


def test_apps_in_process_metadata_resource_unlinked_and_flag(review_root):
    async def scenario():
        async with Client(create_server(review_root)) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert tools["review_case"].meta["ui"]["resourceUri"] == URI
            assert tools["flag_case"].meta["ui"]["visibility"] == ["app"]
            resource = await c.read_resource(URI)
            assert resource.contents[0].mime_type == "text/html;profile=mcp-app"
            assert "ui/initialize" in resource.contents[0].text
            result = await c.call_tool("review_case", {"case_id": CID})
            assert not result.is_error
            assert result.content[0].text
            assert result.structured_content["evidence_refs"][0]["consumed_by"] == [
                "không liên kết"
            ]
            bad = await c.call_tool("review_case", {"case_id": "../secrets"})
            assert bad.is_error
            for _ in range(2):
                flagged = await c.call_tool(
                    "flag_case", {"case_id": CID, "reason_code": "LOW_CONFIDENCE"}
                )
                assert not flagged.is_error
            assert len(ReviewStore(review_root).flags()) == 1
            assert (await c.call_tool("list_cases", {})).is_error is False
            assert (await c.call_tool("list_flagged", {})).is_error is False

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "cid,reason",
    [("../secrets", "VALID"), (CID, "bad reason"), (CID, "A"), ("CASE_MISSING", "VALID")],
)
def test_flag_validation(review_root, cid, reason):
    with pytest.raises(ValueError):
        ReviewStore(review_root).flag(cid, reason)
    assert not (review_root / "review/flags.jsonl").exists()


def test_linked_ref_and_outputs_immutable(review_root):
    before = (review_root / "outputs" / f"{CID}.json").read_bytes()
    ref = "ev_MOCK_" + "a" * 24
    row = {
        "case_id": CID,
        "actor": "order-agent",
        "event_type": "tool_result_consumed",
        "evidence_refs": [ref],
    }
    (review_root / "traces/trace.jsonl").write_text(json.dumps(row), encoding="utf-8")
    store = ReviewStore(review_root)
    assert store.review(CID)["evidence_refs"][0]["consumed_by"] == ["order-agent"]
    store.flag(CID, "LOW_CONFIDENCE")
    assert (review_root / "outputs" / f"{CID}.json").read_bytes() == before


class MockSource:
    """Synthetic MCP interface fixture: one transient failure, then canceled paid order."""

    def __init__(self):
        self.first = True

    async def list_tools(self):
        return ["get_order", "get_order_items", "get_payments", "get_refunds", "get_policy"]

    async def call(self, tool_name, *, case_id, **args):
        if self.first:
            self.first = False
            raise RuntimeError("503 temporarily unavailable")
        data = {
            "get_order": {"order_id": "o1", "order_status": "canceled"},
            "get_order_items": {
                "items": [
                    {
                        "order_id": "o1",
                        "item_id": "i1",
                        "seller_id": "s1",
                        "price": 10,
                        "freight_value": 2,
                    }
                ]
            },
            "get_payments": {
                "payments": [{"payment_reference": "p1", "status": "captured", "payment_value": 12}]
            },
            "get_refunds": {"refunds": []},
            "get_policy": {"canceled_or_unavailable_after_payment": "Refund full amount captured"},
        }[tool_name]
        return {
            "evidence_ref": "ev_MOCK_" + tool_name.ljust(24, "x"),
            "domain": "order",
            "data": data,
        }


def request(thread="thread-1", question=None):
    return core.RunAgentInput(
        thread_id=thread,
        run_id="run-1",
        state={},
        tools=[],
        context=[],
        forwarded_props={},
        messages=[] if question is None else [core.UserMessage(id="msg-1", content=question)],
    )


def assert_order(rows):
    assert rows[0]["type"] == "RUN_STARTED"
    assert rows[-1]["type"] in {"RUN_FINISHED", "RUN_ERROR"}
    assert sum(r["type"] in {"RUN_FINISHED", "RUN_ERROR"} for r in rows) == 1
    tools, steps, messages = {}, set(), {}
    adapter = TypeAdapter(core.Event)
    for row in rows:
        adapter.validate_python(row)
        kind = row["type"]
        if kind.startswith("TOOL_CALL_"):
            tools.setdefault(row["toolCallId"], []).append(kind)
        if kind == "STEP_STARTED":
            assert row["stepName"] not in steps
            steps.add(row["stepName"])
        if kind == "STEP_FINISHED":
            assert row["stepName"] in steps
            steps.remove(row["stepName"])
        if kind.startswith("TEXT_MESSAGE_"):
            messages.setdefault(row["messageId"], []).append(kind)
    assert not steps
    assert all(
        v == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"]
        for v in tools.values()
    )
    assert all(
        v == ["TEXT_MESSAGE_START", "TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END"]
        for v in messages.values()
    )


def replay(rows):
    state = None
    for row in rows:
        if row["type"] == "STATE_SNAPSHOT":
            state = copy.deepcopy(row["snapshot"])
        elif row["type"] == "STATE_DELTA":
            for op in row["delta"]:
                if op["path"] == "/timeline/-":
                    state["timeline"].append(op["value"])
                else:
                    state[op["path"][1:]] = op["value"]
    return state


def test_real_solver_event_order_state_retry_and_followup(tmp_path):
    async def scenario():
        service = AgentService(tmp_path, Contracts(ROOT / "contracts/schemas"))
        gateway = ResilientGateway(MockSource(), RetryPolicy(base_delay=0, jitter=0))
        case = {
            "case_id": CID,
            "referenced_order_ids": ["o1"],
            "customer_message": "payment",
            "received_at": "2020-01-01",
        }
        rows = [r async for r in service.events(request(), case, gateway)]
        assert_order(rows)
        assert rows[-1]["type"] == "RUN_FINISHED"
        state = replay(rows)
        assert state["status"] == "done" and state["output"]["case_id"] == CID
        assert {
            "case_received",
            "task_assigned",
            "tool_result_consumed",
            "handoff",
            "verification_completed",
            "case_finalized",
        } <= {e["event_type"] for e in state["timeline"]}
        results = [json.loads(r["content"]) for r in rows if r["type"] == "TOOL_CALL_RESULT"]
        assert any(r["retries"] == 1 for r in results)
        assert all("data" not in r for r in results)
        for question, expected in [
            ("hoàn bao nhiêu?", "12.00 BRL"),
            ("ai chịu trách nhiệm?", "platform"),
            ("bằng chứng nào?", "ev_MOCK_"),
        ]:
            follow = [r async for r in service.events(request(question=question))]
            assert_order(follow)
            assert expected in "".join(
                r.get("delta", "") for r in follow if r["type"] == "TEXT_MESSAGE_CONTENT"
            )
        assert not (tmp_path / "traces/trace.jsonl").exists()

    asyncio.run(scenario())


def test_solver_error_terminates_and_closes_steps(tmp_path):
    async def broken(case, gateway, trace):
        trace.emit(
            case_id=CID, event_type="task_assigned", actor="coordinator", target="order-agent"
        )
        raise NotImplementedError("Solver is not implemented")

    async def scenario():
        service = AgentService(tmp_path, Contracts(ROOT / "contracts/schemas"))
        rows = [r async for r in service.events(request(), {"case_id": CID}, None, broken)]
        assert_order(rows)
        assert rows[-1]["type"] == "RUN_ERROR"
        assert "not implemented" in rows[-1]["message"]
        assert "thread-1" not in service.outputs

    asyncio.run(scenario())


def test_chat_requires_completed_thread(tmp_path):
    async def scenario():
        service = AgentService(tmp_path, Contracts(ROOT / "contracts/schemas"))
        rows = [r async for r in service.events(request(question="hoàn?"))]
        assert_order(rows)
        assert rows[-1]["type"] == "RUN_ERROR"

    asyncio.run(scenario())


def test_recorded_real_gateway_stream_order_and_state():
    rows = json.loads((ROOT / "advanced/evidence/agui-events.json").read_text("utf-8"))
    assert_order(rows)
    state = replay(rows)
    assert state["status"] == "done"
    assert state["output"]["case_id"] == "L3A_MOCK_021"
    assert any(
        json.loads(r["content"]).get("retries", 0) > 0
        for r in rows
        if r["type"] == "TOOL_CALL_RESULT"
    )


def test_solver_exception_does_not_leak_upstream_data(tmp_path):
    async def broken(case, gateway, trace):
        raise ValueError("SECRET_HEADER customer private data")

    async def scenario():
        service = AgentService(tmp_path, Contracts(ROOT / "contracts/schemas"))
        rows = [r async for r in service.events(request(), {"case_id": CID}, None, broken)]
        assert rows[-1]["type"] == "RUN_ERROR"
        assert "SECRET_HEADER" not in json.dumps(rows)

    asyncio.run(scenario())


def test_disconnect_cancels_solver(tmp_path):
    async def scenario():
        entered, cancelled = asyncio.Event(), asyncio.Event()

        async def waiting(case, gateway, trace):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        service = AgentService(tmp_path, Contracts(ROOT / "contracts/schemas"))
        stream = service.events(request(), {"case_id": CID}, None, waiting)
        assert (await anext(stream))["type"] == "RUN_STARTED"
        assert (await anext(stream))["type"] == "STATE_SNAPSHOT"
        await entered.wait()
        await stream.aclose()
        assert cancelled.is_set()
        assert not service.outputs

    asyncio.run(scenario())
