"""Verify a saved point on source pixels, its frame-specific overlay, and export."""

from urllib.parse import urlencode

from playwright.sync_api import expect
from verify_browser import read_json


def check_spatial(page, base):
    state = read_json(base + "/api/workspace")
    sample = next(s for s in state["samples"] if s["name"] == "同步视角 01")
    page.goto(base + "/?page=datasets")
    tid = page.get_by_test_id
    tid("definitions-tab").click()
    page.get_by_role("button", name="新建标注定义").click()
    tid("tennis-annotation-template").click()
    with page.expect_response(
        lambda r: r.url.endswith("/api/definitions") and r.request.method == "POST"
    ) as response:
        page.get_by_role("button", name="保存定义").click()
    assert response.value.ok, response.value.text()
    definition = response.value.json()
    link = (
        base
        + "/?"
        + urlencode({"sample": sample["id"], "definition": definition["id"], "t": 1})
    )
    page.goto(link)
    tid("start-rally_window").click()
    tid("end-rally_window").click()
    tid("spatial-open-court_objects").click()
    tid("spatial-slot").select_option("view_front")
    tid("spatial-frame").fill("20")
    tid("spatial-track").fill("lamp")
    tid("spatial-label").fill("同步灯")
    stage = tid("spatial-stage")
    expect(stage).to_have_attribute("data-ready", "true")
    # The seeded front video has a 640x360 source image; the lamp spans
    # columns 20..55 and rows 17..46. Click its center inside the SVG viewport.
    x, y = stage.evaluate("""svg => {
      const p = new DOMPoint(38, 32).matrixTransform(svg.getScreenCTM())
      return [p.x, p.y]
    }""")
    page.mouse.click(x, y)
    tid("spatial-commit").click()
    with page.expect_response(
        lambda r: r.url.endswith("/api/results") and r.request.method == "POST"
    ) as saved:
        tid("human-submit").click()
    assert saved.value.ok, saved.value.text()
    result = saved.value.json()
    point = result["answer"]["court_objects"][0]
    assert (point["slot"], point["frame"], point["track_id"]) == (
        "view_front",
        20,
        "lamp",
    )
    assert abs(point["points"][0][0] * 640 - 38) < 1.5
    assert abs(point["points"][0][1] * 360 - 32) < 1.5
    page.goto(link)
    overlay = tid("monitor-geometry-view_front")
    expect(overlay.locator('[data-track-id="lamp"]')).to_be_visible()
    tid("step-next").click()
    expect(overlay).not_to_be_visible()
    payload = read_json(
        base
        + "/api/export?"
        + urlencode(
            {
                "format": "json",
                "dataset_id": sample["dataset_id"],
                "definition_id": definition["id"],
            }
        )
    )
    assert (
        next(row for row in payload["results"] if row["id"] == result["id"])["answer"]
        == result["answer"]
    )
    return {
        "track_id": point["track_id"],
        "frame": point["frame"],
        "normalized_point": point["points"][0],
    }
