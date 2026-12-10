"""AG-UI events over an observed, unmodified solver."""

import asyncio
import json
import uuid
from collections import defaultdict

from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case


def event(kind, **values):
    return {"type": kind, **values}


def answer(output, question):
    q = question.lower()
    if any(x in q for x in ("hoàn", "refund", "bao nhiêu")):
        return f"Hoàn {output['financial_resolution']['recommended_refund_brl']:.2f} BRL."
    if any(x in q for x in ("trách nhiệm", "responsib", "ai chịu")):
        return json.dumps(output["root_cause_analysis"]["responsible_parties"], ensure_ascii=False)
    if any(x in q for x in ("bằng chứng", "evidence", "ref")):
        return "Evidence: " + ", ".join(output["evidence_refs"])
    return (
        "Kết luận từ output: "
        + output["assessment"]["primary_issue"]
        + ". Chỉ hỗ trợ hỏi hoàn tiền, trách nhiệm và bằng chứng."
    )


class ObservingGateway:
    def __init__(self, inner, send):
        self.inner, self.send = inner, send

    async def list_tools(self):
        return await self.inner.list_tools()

    async def call(self, tool_name, *, case_id, **args):
        tid = uuid.uuid4().hex
        self.send(event("TOOL_CALL_START", toolCallId=tid, toolCallName=tool_name))
        self.send(
            event("TOOL_CALL_ARGS", toolCallId=tid, delta=json.dumps({"case_id": case_id, **args}))
        )
        try:
            before = self.inner.stats.retries
            result = await self.inner.call(tool_name, case_id=case_id, **args)
            safe = {k: result.get(k) for k in ("evidence_ref", "domain")}
            safe["found"] = result.get("data", {}).get("found", True)
            safe["retries"] = self.inner.stats.retries - before
        except Exception:
            self.send(event("TOOL_CALL_END", toolCallId=tid))
            self.send(
                event(
                    "TOOL_CALL_RESULT",
                    toolCallId=tid,
                    messageId=uuid.uuid4().hex,
                    role="tool",
                    content=json.dumps({"error": "MCP call failed"}),
                )
            )
            raise
        self.send(event("TOOL_CALL_END", toolCallId=tid))
        self.send(
            event(
                "TOOL_CALL_RESULT",
                toolCallId=tid,
                messageId=uuid.uuid4().hex,
                role="tool",
                content=json.dumps(safe),
            )
        )
        return result

    async def try_call(self, tool_name, *, case_id, **args):
        from student_agent.resilience import GatewayError, ToolOutcome

        try:
            result = await self.call(tool_name, case_id=case_id, **args)
            return ToolOutcome(True, result, None, None, "observed")
        except GatewayError as exc:
            return ToolOutcome(False, None, exc.kind, "MCP call failed", exc.idempotency_key)


class ObservingTrace:
    def __init__(self, path, contracts, send):
        self.writer = TraceWriter(path, contracts)
        self.contracts, self.send = contracts, send
        self.steps = defaultdict(list)

    def emit(self, **kwargs):
        row = self.writer.emit(**kwargs)
        kind, actor = row["event_type"], row["actor"]
        if kind == "task_assigned":
            step = f"{row['target']}:{row['event_id']}"
            self.steps[row["target"]].append(step)
            self.send(event("STEP_STARTED", stepName=step))
        if kind in ("handoff", "verification_completed") and self.steps[actor]:
            self.send(event("STEP_FINISHED", stepName=self.steps[actor].pop(0)))
        self.send(event("STATE_DELTA", delta=[{"op": "add", "path": "/timeline/-", "value": row}]))
        return row

    def close_steps(self):
        for steps in self.steps.values():
            while steps:
                self.send(event("STEP_FINISHED", stepName=steps.pop(0)))


class AgentService:
    def __init__(self, root, contracts):
        self.root, self.contracts = root, contracts
        self.outputs = {}
        self.locks = defaultdict(asyncio.Lock)

    async def events(self, request, case=None, gateway=None, solver=solve_case):
        thread, run = request.thread_id, request.run_id
        yield event("RUN_STARTED", threadId=thread, runId=run)
        queue = asyncio.Queue()
        send = queue.put_nowait

        async def work():
            trace = None
            try:
                async with self.locks[thread]:
                    if case is not None:
                        self.outputs.pop(thread, None)
                        send(
                            event(
                                "STATE_SNAPSHOT",
                                snapshot={"status": "running", "timeline": [], "output": None},
                            )
                        )
                        trace = ObservingTrace(
                            self.root / "traces/agui-trace.jsonl", self.contracts, send
                        )
                        trace.emit(
                            case_id=case["case_id"], actor="coordinator", event_type="case_received"
                        )
                        output = await solver(case, ObservingGateway(gateway, send), trace)
                        trace.emit(
                            case_id=case["case_id"],
                            actor="coordinator",
                            event_type="case_finalized",
                        )
                        trace.close_steps()
                        self.outputs[thread] = output
                        send(
                            event(
                                "STATE_DELTA",
                                delta=[
                                    {"op": "replace", "path": "/output", "value": output},
                                    {"op": "replace", "path": "/status", "value": "done"},
                                ],
                            )
                        )
                        text = (
                            f"{output['case_id']}: {output['assessment']['primary_issue']}. "
                            + answer(output, "hoàn")
                        )
                    else:
                        if thread not in self.outputs:
                            raise ValueError("Investigate a case in this thread before chatting")
                        question = request.messages[-1].content if request.messages else ""
                        text = answer(self.outputs[thread], question or "")
                    mid = uuid.uuid4().hex
                    send(event("TEXT_MESSAGE_START", messageId=mid, role="assistant"))
                    send(event("TEXT_MESSAGE_CONTENT", messageId=mid, delta=text))
                    send(event("TEXT_MESSAGE_END", messageId=mid))
                    send(event("RUN_FINISHED", threadId=thread, runId=run))
            except Exception as exc:
                if trace:
                    trace.close_steps()
                # Exception text from an upstream client can contain source data or headers.
                message = "Investigation failed; check local server"
                if isinstance(exc, NotImplementedError):
                    message = "Solver is not implemented"
                elif str(exc) == "Investigate a case in this thread before chatting":
                    message = "Investigate a case in this thread before chatting"
                send(event("RUN_ERROR", message=message[:200], code=type(exc).__name__))

        task = asyncio.create_task(work())
        try:
            while True:
                row = await queue.get()
                yield row
                if row["type"] in ("RUN_FINISHED", "RUN_ERROR"):
                    break
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
