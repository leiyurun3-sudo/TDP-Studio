"""Capture the public, generated RGB-D demo page in headless Chrome."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:9355")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    base = args.base.rstrip("/")
    if urlsplit(base).hostname not in {"127.0.0.1", "localhost", "::1"}:
        parser.error("Use a local Studio instance")

    def api(path):
        with urlopen(base + path) as response:
            return json.load(response)

    sources = api("/api/sensors/sources")["sources"]
    if {s["id"] for s in sources} != {"inspection-slide", "inspection-cloud"} or any(
        s["origin"] != "合成采集" for s in sources
    ):
        raise ValueError("使用只含生成示例的工作区截图")
    run = next(
        r
        for r in api("/api/sensors/runs")
        if r["source"]["id"] == "inspection-slide"
        and r["recipe"]["count"] == 36
        and r["recipe"]["depth_ms"] == 12
    )
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            channel="chrome",
            headless=True,
            args=["--disable-gpu", "--disable-background-networking"],
        )
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(base + "/?page=sensors&run=" + run["id"] + "&row=15")
            expect(page.locator(".mm-title")).to_contain_text("合成采集")
            expect(page.locator(".mm-table-scroll tr.is-current")).to_contain_text(
                "#15"
            )
            page.wait_for_function(
                "document.querySelector('.mm-stage img')?.naturalWidth>0"
            )
            page.get_by_label("曲线信号").select_option("depth")
            assert page.locator(".mm-trace circle").count() > 0
            args.output.parent.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=str(args.output))
            page.get_by_role("button", name="深度图", exact=True).click()
            page.wait_for_function(
                "document.querySelector('img[alt=实际深度着色预览]')?.naturalWidth>0"
            )
            page.get_by_role("button", name="彩色点云", exact=True).click()
            expect(page.locator(".sensor-cloud-foot")).to_contain_text("camera_optical")
            assert not errors, errors
        finally:
            browser.close()


if __name__ == "__main__":
    main()
