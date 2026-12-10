# Báo cáo Day 24 · Bùi Quang Huy · 2A202603469

Fork: https://github.com/harveybui888-max/K5-L3A-Track3-Day24-BuiQuangHuy-2A202603469-MCP-A2A-AI-Gateway

## 0. Dự đoán trước thí nghiệm

Dự đoán này được commit trước lần chạy `day24 run` đầu tiên; mã commit có trong lịch sử git.
Giả định khoảng 600–900 yêu cầu MCP cho 100 case, tối đa 3 lần thử mỗi yêu cầu.

| Điều kiện | Dự đoán retries | Dự đoán fallback_cases | Cơ chế |
|---|---:|---:|---|
| fault=0 | 0 | 0 | Không tiêm lỗi nên không cần retry. |
| fault=0.05 | 30–50 | 0–1 | Retry che phần lớn lỗi; xác suất hết 3 lần thử là 0.05³ mỗi yêu cầu. |
| fault=0.2 | 140–220 | 3–8 | Xác suất hết 3 lần thử là 0.2³; case nhiều truy vấn dễ gặp fallback hơn. |

Commit dự đoán: `4020880`. Không thay các dự đoán trên theo kết quả.

Đối chiếu: fault=0 đúng dự đoán; fault=0.05 có 27 retry, thấp hơn khoảng 30–50;
fault=0.2 có 111 retry, thấp hơn khoảng 140–220, còn 5 fallback nằm trong khoảng 3–8.
Nguyên nhân: dự đoán giả định 600–900 requests, thực tế chỉ 497 ở fault=0 và 489 ở
fault=0.2 do case dừng sớm khi hết retry. Số lỗi cũng biến thiên do server không đặt seed.

## 1. Thí nghiệm độ bền

Số liệu lấy nguyên từ `results/runs.csv`, không sửa tệp số đo:

| note | workflow_sha | requests | server_calls | retries | failures | fallback_cases |
|---|---|---:|---:|---:|---:|---:|
| fault=0 | c4381ea617a0 | 497 | 497 | 0 | 0 | 0 |
| fault=0.05 | c4381ea617a0 | 497 | 524 | 27 | 0 | 0 |
| fault=0.2 | c4381ea617a0 | 489 | 600 | 111 | 5 | 5 |
| final | 9adc586663a0 | 497 | 497 | 0 | 0 | 0 |

Ở fault=0.05, retry che hết lỗi gateway trong lần chạy này: 27 retry, 0 failures và
0 fallback. `server_calls - requests = 524 - 497 = 27`, đúng bằng số retry khi không
có cache hit. Ở fault=0.2, chênh lệch là `600 - 489 = 111`, có 5 yêu cầu vẫn thất bại
sau tối đa 3 attempts. Các case fallback: L3A_MOCK_006, 021, 045, 080, 081.
Chúng được chuyển needs_investigation, confidence 0.2, hoàn 0 BRL thay vì đoán.
Requests giảm 8 so với fault=0 vì case dừng sớm; không diễn giải thành tối ưu hiệu năng.
Tỷ lệ hết retry quan sát là 5/489 ≈ 1.02%; mô hình xác suất lý tưởng 0.2³ = 0.8%
chỉ là kỳ vọng trên mỗi yêu cầu, không bảo đảm số lỗi của một mẫu hữu hạn.

Chín case thiếu đơn ở lần final là thiếu dữ liệu nghiệp vụ, khác với 5 fallback do lỗi
gateway ở fault=0.2. Lần final không tiêm lỗi khôi phục việc điều tra đầy đủ.
Lần development đầu dùng SHA ee285fe00f33 để kiểm tích hợp policy; sau đó sửa so thời điểm
bàn giao bằng timestamp đầy đủ (chỉ ngày giao tính theo ngày lịch), rồi mới đo ba điều kiện.
Giữ nguyên lịch sử cả 6 lần chạy; lần chạy cuối sau sửa schema và tên tài liệu
được ghi bằng SHA 9adc586663a0.

## 2. Naive so với resilient

Kết quả thực thi `day24 simulate`, bản đầy đủ trong `simulation.txt`:

| Scenario | Naive | Calls naive | Resilient | Calls resilient | Retry | Dedup |
|---|---|---:|---|---:|---:|---:|
| happy_path | OK | 4 | OK | 4 | 0 | 0 |
| transient_timeout | CRASH | 2 | OK | 3 | 1 | 0 |
| server_503_twice | CRASH | 1 | OK | 4 | 2 | 0 |
| hung_call | OK | 2 | OK | 3 | 1 | 0 |
| full_outage | CRASH | 2 | FALLBACK | 4 | 2 | 0 |
| not_found | CRASH | 1 | FALLBACK | 1 | 0 | 0 |
| bad_response | CRASH | 2 | FALLBACK | 2 | 0 | 0 |
| duplicate_calls | OK | 5 | OK | 2 | 0 | 3 |
| llm_primary_down | CRASH | 1 | OK, secondary | 1 | 0 | 0 |
| llm_bad_json | CRASH | 1 | OK, secondary | 1 | 0 | 0 |
| llm_all_down | CRASH | 1 | FALLBACK, rule | 1 | 0 | 0 |

Ở server_503_twice, naive crash tại call đầu; resilient hoàn tất với 4 server calls,
2 retry. `_call_with_retry` trong resilience.py phân loại 503 là transient, giới hạn
3 attempts và dùng exponential backoff có jitter. Ở duplicate_calls, 5 calls naive còn
2 calls resilient: cache theo (case_id, tool, args) và chia sẻ future đang chạy loại
3 lần gọi trùng. Ở full_outage, resilient fallback sau 4 calls, không khẳng định nguồn
đã khôi phục. Hung_call cho thấy timeout có thể tăng calls nhưng chặn một call chờ quá lâu.

## 3. Phân tích 3 case

Chi tiết evidence bên dưới được trích từ output và trace của lần final.

### 3.1 Thiếu evidence: L3A_MOCK_007

Khách nói đã thanh toán nhưng không có tin tức. Order-agent gọi get_order cho ID từ input,
nhận found=false, ref `ev_MOCK_ocrrmi23oeGkiWF8OqHVDtEdmE-ImiR9`.
Không có đơn để xác minh thanh toán nên không coi lời khách là bằng chứng đã capture.
Coordinator chuyển insufficient_evidence/needs_investigation, confidence 0.2, hoàn 0,
unknown chịu trách nhiệm và ESCALATE_TO_MANUAL_REVIEW. Verifier PASS vì đây là kết luận
thiếu dữ liệu có bằng chứng vắng mặt, không phải unsupported_claim và không phải lỗi MCP.

### 3.2 Xung đột nguồn: L3A_MOCK_021

Khách nói trễ 22 ngày. Order-agent dùng get_order
(`ev_MOCK_YXUNJPngqeGTt1g9iCBgYK7t53XfaAOJ`) và get_order_items
(`ev_MOCK_LdgoIg7Lj-DMYpCjewZ3efHd-FzHWyhl`). Shipment-agent gọi get_shipment
(`ev_MOCK_pINXCn-a5zyME9B0MjToTMC2INDfUjGv`). Order ghi giao 08/01/2018,
shipment ghi 09/01/2018; hạn giao là 18/12/2017. Policy-agent dùng late_delivery
(`ev_MOCK_u-mMfi9-7oX7R5WfG8U4qH8QKHGWV1f_`) và data_sources
(`ev_MOCK_sIUJ2PWTAywrwJGx3_qW6cltKsjEWy3p`), ưu tiên shipment.
Ngày lịch 09/01 trừ 18/12 bằng 22 ngày. Bàn giao 29/11 trước hạn 04/12 nên trách nhiệm
logistics_provider, carrier_loggi. Hoàn freight 14.10 BRL, action_required, confidence 0.90.
Ghi data_conflicts delivered_at, selected_source shipment; verifier kiểm tổng dòng hoàn.

### 3.3 Case chưa chắc về quy trách nhiệm: L3A_MOCK_022

Khách nói trễ 11 ngày, nhưng shipment ghi 18/05/2017, hạn 12/05/2017: chỉ 6 ngày lịch.
Order ghi 17/05, vì vậy phải dùng data_sources, không tin số ngày khách nói.
Evidence order `ev_MOCK_pGkvpZftXL4tSHxX7ISQWrVnC6Bna7Lh`, items
`ev_MOCK_57M4f4WIawLRqbTcgcWfmdLzak_z1MPx`, shipment
`ev_MOCK_LcGjcPZB8adjwenpmEOfUpk4hWjGNbAd`, late_delivery
`ev_MOCK_00TF2a-O90ORc3qbct2uKvrsjp_2i4W8`, data_sources
`ev_MOCK_OWwDj6Aw0iFDnwzBu387Q6Y7nDJuhhyf`.
Bàn giao 04/05 sau hạn item 26/04, nên late_delivery_seller, hoàn 19.21 + 13.44 =
32.65 BRL, confidence 0.90. Điểm chưa chắc: có hai seller nhưng chỉ một timestamp bàn giao
cấp đơn. Workflow hiện chọn seller đầu làm party_id; evidence không xác định riêng seller
nào làm chậm. Cải tiến cần dữ liệu bàn giao cấp item/seller qua tool được server hỗ trợ,
hoặc policy quy trách nhiệm cho nhiều seller; không tự tạo timestamp hay kết tội seller thứ hai.
Vì không có scorer riêng, chưa biết lựa chọn party_id này có khớp đáp án chấm hay không.

## 4. Giới hạn

| Phần mô phỏng | Hệ quả cụ thể |
|---|---|
| Olist 2016–2018 có bổ sung refund, capture trùng, thu thừa và xung đột | Không suy tỷ lệ lỗi vận hành thực tế từ 100 case có tình huống được thiết kế. |
| Khiếu nại tiếng Anh sinh từ mẫu | Bộ định tuyến từ khóa có thể bỏ sót cách diễn đạt mới hoặc tiếng Việt; kết quả không chứng minh khả năng hiểu ngôn ngữ tự do. |
| Gateway local, lỗi 503 tiêm ngẫu nhiên | Chưa đo network partition, lỗi tương quan kéo dài, dữ liệu hỏng hoặc tải đồng thời; số retry một lần chạy không là cam kết SLA. |
| Scorer so với đáp án cố định | Schema và provenance hợp lệ không bảo đảm quyết định được CSKH chấp nhận; chưa có scorer riêng nên không tự công bố điểm 100/100. |

Specialist là các vai trò logic có trace, không phải các LLM/tiến trình độc lập. Quyền tool
cố định trong mã. Adapter policy nhận diện nội dung chính sách tiếng Anh hiện tại; chính sách
đổi diễn đạt sẽ cần cập nhật, nếu không nhận ra luật thì chuyển điều tra. Case nhiều order
được chuyển điều tra thay vì tự ghép. Quy trách nhiệm platform cho hủy/thu thừa và customer
cho split là quy ước mô hình hóa, không phải kết luận pháp lý từ dữ liệu thật.

## 5. Ghi nhận hỗ trợ

Dùng Codex để đọc hướng dẫn, triển khai workflow, chạy kiểm tra và tổng hợp số đo thực tế.
Tài liệu: README, RULES, RUBRIC, GUIDE, resilience, mock-server và các schema trong repo.
Đây là bài mô phỏng; không suy rộng kết quả sang hệ thống thương mại điện tử thực tế.

Không dùng LLM runtime trong solve_case. Không có người khác trao đổi trong phiên này.
Mọi output, trace, audit, runs.csv và ZIP đều do lệnh bài lab sinh ra, không sửa tay.

## 6. Kiểm tra và phạm vi bàn giao

Phần bắt buộc hoàn tất trước; sau đó triển khai cả hai bonus MCP Apps/AG-UI, xem mục 7.
Ruff cho workflow đạt. Với Python UTF-8 trên Windows, pytest đạt 64/65 test; test còn lại
`test_package_ships_only_audit_records_of_cited_refs` trông đợi `mock-data/audit.jsonl`
nhưng pathlib Windows in dấu phân cách ngược. Cơ chế từ chối ref giả vẫn phát ValueError
đúng, chỉ regex thông báo lệch nền tảng. Giữ nguyên tests và submission.py theo RULES.
Lượt pytest chưa bật UTF-8 có thêm lỗi đọc mẫu; chạy `python -X utf8 -m pytest -q` đã
giải quyết lỗi encoding. Phiên bản thư viện được lưu trong environment.txt.
Lần final: 100 outputs, 1891 trace events; validate và package thành công.
`day24 verify --mssv 2A202603469`: 9/9 PASS, gồm provenance 497 ref đúng key.
Commit bàn giao là commit chứa phiên bản báo cáo này, xem `git log -1 --oneline`;
không ghi mã commit tự tham chiếu vào chính nội dung đang commit.
Chưa đổi tên fork, push hay nộp LMS; tên repo hiện tại mang Day24 nhưng tài liệu đề là Day26.

## 7. Bonus MCP Apps và AG-UI

Code và hướng dẫn tái lập: [advanced/README.md](../../advanced/README.md).
Không sửa solver hoặc file được bảo vệ. ZIP, outputs, trace chính và runs.csv giữ nguyên;
trace điều tra UI ghi riêng `traces/agui-trace.jsonl`, audit demo riêng
`traces/agui-audit.jsonl`. AI hỗ trợ triển khai, test và chạy demo bonus bằng Codex.

### MCP Apps (+5)

Server `case-review` dùng extension `Apps` của MCP SDK, tool `review_case` gắn
`ui://case-review/review.html`, MIME `text/html;profile=mcp-app`, text fallback có ý nghĩa.
`flag_case` có `visibility=["app"]`, chỉ ghi cờ duyệt, không thay output. Tool model có
`list_cases` và `list_flagged`. Resource hiển thị assessment, refund/lines, trách nhiệm,
xung đột, timeline và agent đã tiêu thụ mỗi ref; ref thiếu liên kết được ghi rõ.

Test client in-process kiểm metadata/resource, ref không liên kết, chặn `../secrets`,
reason code và idempotency: gọi cùng cặp case/reason hai lần chỉ có một dòng.
Demo trên Chromium dùng host local triển khai giao thức Apps stable 2026-01-26:
initialize → initialized → tool-input/result → tools/call → size-changed.
Iframe sandbox chỉ cho script, kiểm source, render textContent, không CDN/key/prompt.
Đã mở 3 case 007/021/022 và đánh dấu 022 với `REVIEW_RESPONSIBILITY`.
Host local là phạm vi tích hợp đã test; chưa thử host bên ngoài như ChatGPT/IDE.

![MCP Apps: case 022, evidence và đánh dấu cần duyệt](../../advanced/evidence/mcp-apps-review.png)

### AG-UI (+5)

Backend nhận RunAgentInput, validate event bằng SDK `ag-ui-protocol 1.0.0`, encode SSE.
ObservingGateway bọc ResilientGateway; mỗi call có START/ARGS/END/RESULT cùng ID,
kết quả chỉ gồm evidence_ref/domain/found/retries. ObservingTrace phát step theo nhiệm vụ,
đóng verifier step khi verification_completed, thêm từng trace qua JSON Patch.
Run bắt đầu RUN_STARTED, snapshot khởi tạo state, delta cuối chứa output/status done,
tin nhắn có START/CONTENT/END, kết thúc RUN_FINISHED hoặc RUN_ERROR duy nhất.
Frontend dùng fetch ReadableStream, tự parse SSE và áp dụng patch.

Test chạy solver thật trên interface mock có một lỗi 503 rồi thành công: kiểm mọi
toolCallId, messageId, stepName; replay snapshot + delta cho đúng case, status done và
đủ 6 event workflow (bao gồm 5 loại bắt buộc); hỏi hoàn tiền/trách nhiệm/evidence từ
output cùng thread. Solver NotImplementedError thành RUN_ERROR cuối stream, không treo.

Demo thật dùng mock-server `--fault-rate 0.05` trên 8002, audit riêng. Trong lượt demo
lưu bằng chứng cuối, cần 2 lần điều tra case 021 để quan sát retry, lần đó vẫn hoàn tất.
Sau đó hỏi “Hoàn bao nhiêu?” trong cùng thread, nhận “Hoàn 14.10 BRL.” từ output.
Chromium không ghi nhận pageerror. Số lượt chờ retry phụ thuộc lỗi ngẫu nhiên, không là
ước lượng tỷ lệ lỗi. Event đã nhận được lưu trong
[agui-events.json](../../advanced/evidence/agui-events.json), thông tin demo trong
[demo-summary.json](../../advanced/evidence/demo-summary.json).

![AG-UI: timeline có retry và chat trả lời từ output](../../advanced/evidence/agui-timeline-chat.png)

Kết quả `python -X utf8 -m pytest -q advanced/test_bonus.py`: **12 passed**;
`ruff check advanced`: PASS. Chạy demo bằng `python -X utf8 -m advanced.demo`.
Giới hạn: demo local một người, session chat trong RAM, chưa có reconnect/replay tự động
hay xác thực nhiều người; cờ idempotent trong một process. Không có thao tác hoàn tiền thật.
Bonus tự đối chiếu đáp ứng cả hai nhóm tiêu chí (+10), điểm do giảng viên quyết định,
tổng điểm bài vẫn bị chặn ở 100 theo rubric.
