# Báo cáo Day 26 · Bùi Quang Huy · 2A202603469

Fork: https://github.com/harveybui888-max/K5-L3A-Track3-Day24-BuiQuangHuy-2A202603469-MCP-A2A-AI-Gateway

## 0. Dự đoán trước thí nghiệm

Dự đoán này được commit trước lần chạy `day26 run` đầu tiên; mã commit có trong lịch sử git.
Giả định khoảng 600–900 yêu cầu MCP cho 100 case, tối đa 3 lần thử mỗi yêu cầu.

| Điều kiện | Dự đoán retries | Dự đoán fallback_cases | Cơ chế |
|---|---:|---:|---|
| fault=0 | 0 | 0 | Không tiêm lỗi nên không cần retry. |
| fault=0.05 | 30–50 | 0–1 | Retry che phần lớn lỗi; xác suất hết 3 lần thử là 0.05³ mỗi yêu cầu. |
| fault=0.2 | 140–220 | 3–8 | Xác suất hết 3 lần thử là 0.2³; case nhiều truy vấn dễ gặp fallback hơn. |

Số đo và đối chiếu sẽ bổ sung sau khi thực hiện; không thay dự đoán này theo kết quả.

## 5. Ghi nhận hỗ trợ

Dùng Codex để đọc hướng dẫn, triển khai workflow, chạy kiểm tra và tổng hợp số đo thực tế.
Tài liệu: README, RULES, RUBRIC, GUIDE, resilience, mock-server và các schema trong repo.
Đây là bài mô phỏng; không suy rộng kết quả sang hệ thống thương mại điện tử thực tế.
