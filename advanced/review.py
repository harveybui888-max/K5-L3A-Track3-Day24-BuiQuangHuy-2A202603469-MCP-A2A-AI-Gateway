"""Read-only result review, exposed through the MCP Apps extension."""

import json
import re
import threading
from datetime import UTC, datetime
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.apps import Apps
from mcp.types import CallToolResult, TextContent

from student_agent.cases import CASE_ID_PATTERN

URI = "ui://case-review/review.html"


class ReviewStore:
    def __init__(self, root):
        self.root = Path(root)
        self.lock = threading.Lock()

    def validate(self, case_id):
        if not CASE_ID_PATTERN.fullmatch(case_id):
            raise ValueError("Invalid case_id")
        return case_id

    def list_cases(self):
        return sorted(
            p.stem
            for p in (self.root / "outputs").glob("*.json")
            if CASE_ID_PATTERN.fullmatch(p.stem)
        )

    def review(self, case_id):
        self.validate(case_id)
        output = json.loads((self.root / "outputs" / f"{case_id}.json").read_text("utf-8"))
        events = [
            json.loads(line)
            for line in (self.root / "traces/trace.jsonl").read_text("utf-8").splitlines()
            if line
        ]
        events = [e for e in events if e["case_id"] == case_id]
        refs = [
            {
                "evidence_ref": ref,
                "consumed_by": sorted(
                    {
                        e["actor"]
                        for e in events
                        if e["event_type"] == "tool_result_consumed"
                        and ref in e.get("evidence_refs", [])
                    }
                )
                or ["không liên kết"],
            }
            for ref in output["evidence_refs"]
        ]
        return {
            "case_id": case_id,
            "assessment": output["assessment"],
            "refund": output["financial_resolution"]["recommended_refund_brl"],
            "refund_lines": output["financial_resolution"]["refund_lines"],
            "responsible_parties": output["root_cause_analysis"]["responsible_parties"],
            "data_conflicts": output["data_conflicts"],
            "evidence_refs": refs,
            "timeline": [
                {k: e[k] for k in ("actor", "event_type", "decision_code", "occurred_at") if k in e}
                for e in events
            ],
        }

    def flags(self):
        path = self.root / "review/flags.jsonl"
        return (
            [json.loads(x) for x in path.read_text("utf-8").splitlines() if x]
            if path.exists()
            else []
        )

    def flag(self, case_id, reason_code):
        self.validate(case_id)
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{2,79}", reason_code):
            raise ValueError("Invalid reason_code")
        if case_id not in self.list_cases():
            raise ValueError("Unknown case_id")
        with self.lock:
            for row in self.flags():
                if (row["case_id"], row["reason_code"]) == (case_id, reason_code):
                    return row
            row = {
                "case_id": case_id,
                "reason_code": reason_code,
                "flagged_at": datetime.now(UTC).isoformat(),
            }
            path = self.root / "review/flags.jsonl"
            path.parent.mkdir(exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            return row


def create_server(root):
    store, apps = ReviewStore(root), Apps()
    apps.add_html_resource(URI, Path(__file__).with_name("review.html").read_text("utf-8"))

    @apps.tool(resource_uri=URI)
    def review_case(case_id: str) -> CallToolResult:
        data = store.review(case_id)
        return CallToolResult(
            content=[
                TextContent(
                    type="text",
                    text=(
                        f"{case_id}: {data['assessment']['primary_issue']}; "
                        f"refund {data['refund']:.2f} BRL"
                    ),
                )
            ],
            structured_content=data,
        )

    @apps.tool(resource_uri=URI, visibility=["app"])
    def flag_case(case_id: str, reason_code: str) -> dict:
        return store.flag(case_id, reason_code)

    server = MCPServer("case-review", extensions=[apps])

    @server.tool()
    def list_cases() -> list[str]:
        return store.list_cases()

    @server.tool()
    def list_flagged() -> list[dict]:
        return store.flags()

    return server


if __name__ == "__main__":
    create_server(Path.cwd()).run()
