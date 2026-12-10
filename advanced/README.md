# Bonus: MCP Apps (+5) và AG-UI (+5)

Chạy từ gốc repo, Python 3.11+, sau khi phần chính đã tạo `outputs/` và
`traces/trace.jsonl`. Giữ `.env` local như phần chính. Không cần LLM/API trả phí.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev,advanced]"
# Terminal 1: gateway demo có lỗi 5%, audit riêng
.\.venv\Scripts\python.exe -m student_agent.cli mock-server --port 8002 --fault-rate 0.05 --audit traces/agui-audit.jsonl
# Terminal 2: ứng dụng local
$env:AGUI_MCP_ENDPOINT = 'http://127.0.0.1:8002/mcp'
.\.venv\Scripts\python.exe -m advanced.web
```

Mở **http://127.0.0.1:8010**. Tab điều tra chạy solver thật qua Evidence Gateway;
tab duyệt đọc kết quả lần final đã lưu. Hai tab có thể có ref khác nhau vì đó là
hai lần chạy độc lập. Không dùng ref demo để thay ref của bài nộp.

## MCP Apps

`review.py` dùng `mcp.server.apps.Apps`, resource `ui://case-review/review.html`,
MIME `text/html;profile=mcp-app`. Bốn tool: `review_case`, `flag_case` (app-only),
`list_cases`, `list_flagged`. Có text fallback cho host không hỗ trợ UI.

Host local trong `index.html` đọc resource qua MCP client in-process, đưa vào iframe
`sandbox="allow-scripts"`, thực hiện JSON-RPC postMessage với version 2026-01-26.
View kiểm tra `event.source === parent`, render bằng `textContent`, không CDN.
Host chỉ chuyển tiếp `flag_case` cho case đang mở. Đây là host tối thiểu do bài làm
triển khai, không tuyên bố đã kiểm thử tích hợp ChatGPT/IDE hoặc host ext-apps bên ngoài.

Muốn dùng server với host MCP Apps khác, cấu hình stdio:

```json
{"command":"D:/PATH/TO/REPO/.venv/Scripts/python.exe","args":["-m","advanced.review"],"cwd":"D:/PATH/TO/REPO"}
```

Server chỉ đọc outputs/trace, ghi `review/flags.jsonl` có khóa theo
`(case_id, reason_code)`. Chạy một process; khóa thread bảo vệ ghi trùng trong process.
Không gọi Gateway và không đổi evidence hay outputs. Validate case ID trước khi ghép path.

## AG-UI

`POST /agent` nhận `RunAgentInput`, dùng `forwardedProps.case_id` để điều tra;
bỏ case_id và gửi user message với cùng threadId để chat. SDK xác thực input,
event và encode SSE. Frontend tự parse fetch stream, áp dụng JSON Patch.
`ObservingGateway` bọc gateway hiện tại, không sửa solver hoặc RetryPolicy.
Kết quả tool chỉ có ref/domain/found/retries, không có data khách hàng.
`ObservingTrace` ghi `traces/agui-trace.jsonl`, phát step và timeline delta.
Mỗi task có stepName riêng; verifier hoàn tất sẽ đóng step của nó.

Chat dùng rule trực tiếp từ output đã hoàn tất, hỗ trợ hoàn tiền, trách nhiệm,
evidence; câu ngoài phạm vi nêu rõ giới hạn. Không dùng LLM. Output giữ trong RAM
theo thread; restart app sẽ mất session. Ứng dụng dành cho demo local một người,
không có xác thực/đa người dùng và không đưa lên Internet nguyên trạng.
Ngắt stream hủy task solver; các step đang mở được đóng khi xử lý lỗi.

## Test và demo tái lập

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q advanced/test_bonus.py
# Chỉ để chạy browser demo, không cần cho ứng dụng thông thường:
.\.venv\Scripts\python.exe -m pip install playwright
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -X utf8 -m advanced.demo
```

Demo kiểm tra trên Chromium: 3 case 007/021/022, đánh dấu 022, điều tra case 021
với fault=0.05 đến khi quan sát retry (tối đa 25 lượt), chat hoàn tiền.
Ảnh thật và event đã stream trong `evidence/`; số lượt có thể thay đổi do lỗi ngẫu nhiên.

| Tiêu chí | Bằng chứng |
|---|---|
| Tool metadata, HTML MIME, text fallback | Test client `async with Client(server)` |
| Ref không liên kết, case traversal, reason code | Test fixture riêng, không sửa output nộp |
| Flag idempotent, output bất biến | Test gọi hai lần và so bytes |
| Thứ tự run/tool/text/step | Kiểm tra mỗi ID, validate bằng SDK |
| Snapshot + deltas → done, đúng case, đủ event | Replay test với solver thật trên nguồn mock có lỗi 503 |
| Chat dùng output cùng thread | Test số tiền/trách nhiệm/evidence |
| Solver lỗi → RUN_ERROR cuối stream | Test NotImplementedError và đóng step |
| UI, retry thực, chat, duyệt 3 case, flag | Browser demo + PNG + summary + events |

Kết quả bàn giao: **12/12 test bonus PASS**, ruff PASS; chạy chung test chính và bonus:
76 PASS, 1 FAIL do regex đường dẫn Windows đã có trong test gốc (xem báo cáo mục 6).
Đã kiểm tra thêm hủy solver khi đóng stream, che dữ liệu trong exception và replay
transcript từ gateway thật. Phiên bản demo: MCP 2.3.0, ag-ui-protocol 1.0.0,
uvicorn 0.56.0, Playwright 1.65.3, Chromium cài bởi Playwright.

Không sửa tests/, contracts/, evidence server, workflow, output, trace chính, runs.csv
hoặc submission.zip. Bonus được chấm từ `advanced/` và báo cáo, không cần đóng gói lại ZIP.

Tham khảo: [MCP Apps stable specification](https://github.com/modelcontextprotocol/ext-apps/tree/main/specification/2026-01-26),
[AG-UI events](https://docs.ag-ui.com/concepts/events).

## Câu hỏi thảo luận

- Tách review khỏi Evidence Gateway để quyết định thủ công không tạo evidence hay thay
  nguồn chứng cứ. Nên duyệt khi confidence thấp, số tiền lớn hoặc nguồn xung đột.
- Không truyền key, prompt, chain-of-thought, hồ sơ khách hàng qua postMessage/SSE.
  JSON summary làm giảm dữ liệu lộ ra; ref đủ để truy vết trong môi trường được cấp quyền.
- Snapshot dùng lúc bắt đầu hoặc đồng bộ lại; delta giảm payload khi thêm từng sự kiện.
  Demo không hỗ trợ reconnect/replay server tự động.
- Khi đóng tab, hủy coroutine solver và đóng kết nối MCP; không cho công việc điều tra
  mất người theo dõi tiếp tục tiêu thụ tài nguyên. Không có thao tác hoàn tiền thật trong demo.
