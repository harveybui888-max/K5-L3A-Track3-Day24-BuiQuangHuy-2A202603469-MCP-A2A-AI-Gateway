"""Reproducible browser demo against the real local MCP Apps and AG-UI servers."""

import json
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    dest = Path(__file__).parent / "evidence"
    dest.mkdir(exist_ok=True)
    errors, streams = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 1050})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://127.0.0.1:8010")
        retry_seen = False
        for _attempt in range(1, 26):
            with page.expect_response(lambda r: r.url.endswith("/agent")) as response:
                page.locator("#run").click()
            page.wait_for_function(
                "['Hoàn tất','Lỗi'].includes(document.querySelector('#status').textContent)",
                timeout=120000,
            )
            body = response.value.text()
            rows = [json.loads(line[5:]) for line in body.splitlines() if line.startswith("data:")]
            streams.append(rows)
            if rows[-1]["type"] != "RUN_FINISHED":
                raise AssertionError(page.locator("#error").inner_text())
            results = [
                json.loads(row["content"]) for row in rows if row["type"] == "TOOL_CALL_RESULT"
            ]
            if any(row.get("retries", 0) > 0 for row in results):
                retry_seen = True
                break
        assert retry_seen, "No retry observed in 25 fault=0.05 runs; rerun demo"
        page.locator("#question").fill("Hoàn bao nhiêu?")
        page.locator("#ask").click()
        page.wait_for_function(
            "document.querySelector('#status').textContent === 'Hoàn tất' && "
            "document.querySelectorAll('#chat p').length >= 3"
        )
        assert "14.10 BRL" in page.locator("#chat").inner_text()
        # Keep the retry visible in the timeline screenshot.
        page.evaluate(
            """() => {
                const list=document.querySelector('#timeline');
                const row=[...list.children].find(x=>/retry: [1-9]/.test(x.textContent));
                if(row)list.scrollTop=row.offsetTop-list.offsetTop-120;
            }"""
        )
        page.screenshot(path=str(dest / "agui-timeline-chat.png"), full_page=True)
        page.locator("#reviewTab").click()
        frame = page.frame_locator("#review")
        reviewed = []
        for cid in ("L3A_MOCK_007", "L3A_MOCK_021", "L3A_MOCK_022"):
            page.locator("#case").select_option(cid)
            page.locator("#run").click()
            frame.locator("#title").filter(has_text=cid).wait_for()
            assert frame.locator("#decision").inner_text()
            reviewed.append(cid)
        frame.locator("#reason").select_option("REVIEW_RESPONSIBILITY")
        frame.locator("#flag").click()
        frame.locator("#status").filter(has_text="Đã đánh dấu").wait_for()
        page.screenshot(path=str(dest / "mcp-apps-review.png"), full_page=True)
        assert not errors, errors
        browser.close()
    summary = {
        "gateway_fault_rate": 0.05,
        "investigation_attempts": _attempt,
        "retry_observed": retry_seen,
        "reviewed_cases": reviewed,
        "flagged_case": reviewed[-1],
        "chat_answer": "Hoàn 14.10 BRL.",
        "browser_errors": errors,
    }
    (dest / "demo-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (dest / "agui-events.json").write_text(
        json.dumps(streams[-1], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
