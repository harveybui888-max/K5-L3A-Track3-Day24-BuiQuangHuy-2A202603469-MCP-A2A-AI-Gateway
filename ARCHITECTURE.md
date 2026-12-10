# Architecture Record · Day 26 · Bùi Quang Huy
﻿# Architecture Record · Day 26 · Bùi Quang Huy

## 1. System overview

Input → coordinator → order/item, payment, refund, shipment, policy → verifier → output.
Mọi dữ liệu nghiệp vụ được lấy qua MCP. Các specialist là vai trò logic trong một coroutine;
không tuyên bố đây là các LLM độc lập. Coordinator ghép kết quả; verifier không gọi tool.
Luồng ưu tiên: thiếu order → thiếu bằng chứng; refund hiện hữu → SLA; canceled/unavailable đã
capture → hoàn toàn bộ; capture trùng → duplicate; thu thừa → mismatch; split hợp lệ;
còn lại kiểm tra giao hàng hoặc bác lời khai theo evidence.

## 2. Agent ownership

| Actor | Input | Quyền tool | Output/handoff |
|---|---|---|---|
| Coordinator | Case, kết quả specialist | Không gọi tool nghiệp vụ | Phân công và output nháp |
| Order/item | Order ID trong input | get_order, get_order_items | Trạng thái, item, seller, giá và freight |
| Payment | Order ID | get_payments | Capture, authorization, tổng thanh toán |
| Refund | Order ID | get_refunds | Refund, trạng thái, amount và expected_by |
| Shipment | Order ID | get_shipment | Tracking, thời điểm bàn giao/giao hàng, carrier |
| Policy | Topic được chọn từ evidence | get_policy | Luật hoàn tiền, SLA, nguồn ưu tiên |
| Verifier | Output và kho evidence trong case | Không | PASS hoặc hạ cấp an toàn |

Quyền được thể hiện bởi từng lời gọi specialist cụ thể trong workflow; không cấp giao diện tự
chọn tool cho một mô hình ngôn ngữ. Danh sách tool được khám phá và kiểm tra trước mỗi lời gọi.

## 3. Giao tiếp giữa các agent

Envelope gồm case_id, actor, target, decision_code và evidence_refs. Coordinator giao
COLLECT_EVIDENCE; specialist trả EVIDENCE_READY sau khi mọi tool trong nhiệm vụ hoàn tất.
Mỗi call truyền case_id và đúng order_id từ referenced_order_ids. Không lấy ID từ lời khách.
Các bước tuần tự, hữu hạn, không có vòng lặp giao việc. Gateway giới hạn 3 lần thử/call,
60 giây/lần; lỗi vượt giới hạn được CLI đổi thành fallback cho case rồi tiếp tục case sau.
Trace chỉ chứa sự kiện quan sát được, không ghi lời khách, prompt hay dữ liệu cá nhân.

## 4. Evidence lifecycle

MCP client kiểm schema envelope. Workflow lưu data theo ref trong bộ nhớ cục bộ của case,
emit tool_result_consumed ngay khi specialist sử dụng kết quả, rồi handoff cùng ref.
Output trích các ref đã sử dụng, gồm chính sách và found=false. Không tạo ref.
Verifier kiểm ref thuộc kho evidence của case; entity phải xuất hiện dưới đúng khóa trong data.
CLI forget_case sau mỗi case. Package đối chiếu audit để xác nhận provenance và key.

## 5. Failure policy

| Failure | Retry | Fallback | Trace |
|---|---|---|---|
| Timeout, 5xx, 429 | Tối đa 3 attempts, backoff 0.5s nhân đôi, jitter 25% | CLI insufficient_evidence | FALLBACK_TOOL_TRANSIENT |
| Entity found=false | Không | Trích evidence vắng mặt, confidence 0.2 | PASS cho kết luận thiếu evidence |
| Not-found exception | Không, cache âm | CLI fallback | FALLBACK_TOOL_NOT_FOUND |
| Response sai contract | Không | CLI fallback | FALLBACK_TOOL_INVALID_RESPONSE |
| Xung đột ngày giao | Không | Policy data_sources ưu tiên shipment; thiếu luật thì điều tra | Handoff policy, verification_completed |
| Specialist sai invariant | Không | Hạ cấp, hoàn 0, confidence 0.2 | DOWNGRADE_INVALID_RESULT |
| LLM unavailable | Không dùng LLM trong workflow | Luật xác định từ MCP | Không phát sinh |

Không thay đổi RetryPolicy. Cache idempotency và gộp in-flight do hạ tầng cung cấp.
Kiểm thử offline: `day24 simulate` và `pytest` (xem `docs/resilience.md`).

Retry phải có giới hạn và idempotent. Không chuyển missing evidence thành dữ liệu phỏng đoán.

## 6. Verification invariants

Verifier kiểm tổng dòng hoàn bằng tổng khuyến nghị bằng Decimal, mọi ref thuộc case,
entity có trong evidence, confidence trong [0,1], no_action không hoàn tiền,
action_required phải có hành động, insufficient_evidence không hoàn và confidence ≤0.4.
Output được kiểm schema trước verification_completed. Quyền sở hữu key được package/verify
kiểm qua audit. Ngày giao so theo ngày lịch; thời điểm bàn giao so đầy đủ timestamp với
shipping_limit_date muộn nhất của các item. Khi order và shipment lệch nhau, cần policy
ưu tiên shipment; ghi data_conflicts và giảm confidence từ 0.95 xuống 0.90.

## 7. Reproducibility

Python 3.11.8, Windows PowerShell, CPU, không LLM/GPU. Cài bằng pip install -e ".[dev]";
phiên bản môi trường thực tế được lưu trong report/individual/environment.txt.
Concurrency case/tool bằng 1. Server lỗi ngẫu nhiên không có seed CLI; phải đọc số đo thực tế,
không kỳ vọng retry lặp lại đúng số. Dự đoán commit 4020880 trước lần run đầu.
Dùng python -X utf8 -m student_agent.cli với validate-inputs, run --note, simulate, validate,
package, verify --mssv 2A202603469. Server trên 8001: fault=0; 8002: fault=0.05;
8003: fault=0.2, chọn bằng biến MCP_ENDPOINT theo tiến trình. Lần final dùng 8001.
Chỉ workflow và tài liệu được sửa; các file bảo vệ giữ nguyên. Scorer riêng của coach không
có trong repo nên kiểm tra schema/provenance không phải khẳng định điểm nghiệp vụ 100/100.

Bonus nằm trong advanced/: MCP Apps đọc output/trace chính, ghi cờ riêng; AG-UI bọc solver
và gateway, ghi trace/audit demo riêng. Không đổi luồng hoặc artifacts của phần bắt buộc.
Host local và SSE cùng server 127.0.0.1:8010; gateway demo lỗi 5% dùng port 8002.
Xem advanced/README.md để chạy và kiểm tra các ràng buộc giao thức.
