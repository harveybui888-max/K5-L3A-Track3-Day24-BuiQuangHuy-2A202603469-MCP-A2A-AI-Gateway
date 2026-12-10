"""Local-only MCP Apps host and AG-UI HTTP transport."""

import os
from pathlib import Path

import ag_ui.core as core
from ag_ui.encoder import EventEncoder
from mcp import Client
from pydantic import TypeAdapter
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from student_agent.cases import load_case_set
from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import ResilientGateway

from .review import URI, create_server
from .stream import AgentService

ROOT = Path(__file__).resolve().parents[1]


def create_app(root=ROOT):
    contracts = Contracts(root / "contracts/schemas")
    service = AgentService(root, contracts)
    server = create_server(root)

    async def index(request):
        return HTMLResponse(Path(__file__).with_name("index.html").read_text("utf-8"))

    async def review_html(request):
        async with Client(server) as client:
            result = await client.read_resource(URI)
            return HTMLResponse(result.contents[0].text)

    async def review_rpc(request: Request):
        try:
            payload = await request.json()
            name = payload["name"]
            if name not in {"review_case", "flag_case", "list_cases", "list_flagged"}:
                raise ValueError("Tool not allowed")
            async with Client(server) as client:
                result = await client.call_tool(name, payload.get("arguments", {}))
                return JSONResponse(result.model_dump(by_alias=True, exclude_none=True))
        except (ValueError, KeyError):
            return JSONResponse({"error": "Invalid review request"}, status_code=400)

    async def run(request: Request):
        try:
            data = core.RunAgentInput.model_validate(await request.json())
            cid = (data.forwarded_props or {}).get("case_id")
            case = None
            if cid is not None:
                case = load_case_set(root).cases.get(cid)
                if case is None:
                    raise ValueError("Unknown case_id")
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"error": "Invalid RunAgentInput or case_id"}, status_code=400)

        async def stream():
            encoder = EventEncoder()
            adapter = TypeAdapter(core.Event)

            async def encoded(gateway=None):
                async for row in service.events(data, case, gateway):
                    yield encoder.encode(adapter.validate_python(row))

            if case is None:
                async for chunk in encoded():
                    yield chunk
            else:
                started, terminal = False, False
                try:
                    settings = Settings.load(root)
                    endpoint = os.getenv("AGUI_MCP_ENDPOINT", settings.mcp_endpoint)
                    async with connect_gateway(endpoint, settings.team_api_key, contracts) as raw:
                        async for chunk in encoded(ResilientGateway(raw)):
                            started = True
                            if '"RUN_FINISHED"' in chunk or '"RUN_ERROR"' in chunk:
                                terminal = True
                            yield chunk
                except Exception:
                    # Connection failures also obey the lifecycle and never disclose credentials.
                    if not started:
                        yield encoder.encode(
                            core.RunStartedEvent(thread_id=data.thread_id, run_id=data.run_id)
                        )
                    if not terminal:
                        yield encoder.encode(
                            core.RunErrorEvent(
                                message="Cannot connect to Evidence Gateway",
                                code="CONNECTION_FAILED",
                            )
                        )

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return Starlette(
        routes=[
            Route("/", index),
            Route("/review", review_html),
            Route("/rpc", review_rpc, methods=["POST"]),
            Route("/agent", run, methods=["POST"]),
        ]
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create_app(), host="127.0.0.1", port=8010)
