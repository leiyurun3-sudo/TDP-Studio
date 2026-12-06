"""Exercise the media and dataset workflows against the isolated browser test store."""

import json

from playwright.sync_api import expect


def create_definition(page, directory):
    page.get_by_test_id("nav-datasets").click()
    page.get_by_role("button", name="新建数据集").click()
    page.get_by_label("数据集名称").fill("界面验收")
    page.get_by_role("button", name="创建数据集").click()
    expect(page.get_by_role("heading", name="界面验收")).to_be_visible()
    page.get_by_test_id("definitions-tab").click()
    page.get_by_role("button", name="新建标注定义").click()
    page.get_by_label("定义名称").fill("事件记录")
    page.get_by_label("判别规范").fill("记录目标位置、可见区间和置信评分。")
    fields = {
        "class": ("位置", "single_choice"),
        "flags": ("特征", "multi_choice"),
        "event": ("关键时刻", "keyframe_timestamp"),
        "span": ("区间", "temporal_segment"),
        "score": ("评分", "number"),
        "note": ("备注", "text"),
    }
    for i, (key, (label, widget)) in enumerate(fields.items()):
        if i:
            page.get_by_role("button", name="添加字段").click()
        row = page.locator(".definition-row").nth(i)
        row.get_by_label("字段控件").select_option(widget)
        row.get_by_label("字段键名").fill(key)
        row.get_by_label("显示名称").fill(label)
        if key in {"class", "flags"}:
            row.get_by_label("选项").fill("甲, 乙")
        elif key in {"event", "span"}:
            row.get_by_label("允许的通道槽位").fill("view_1")
        elif key == "note":
            row.get_by_label("必填").uncheck()
        else:
            row.get_by_label("数值下限").fill("0")
            row.get_by_label("数值上限").fill("10")
    schema = json.loads(page.get_by_test_id("schema-preview").text_content())
    assert set(schema["properties"]) == set(fields)
    assert set(schema["required"]) == set(fields) - {"note"}
    assert schema["properties"]["span"]["properties"]["slot"]["enum"] == ["view_1"]
    page.screenshot(path=directory / "definition-editor.png")
    page.get_by_role("button", name="保存定义").click()
    card = page.get_by_test_id("definition-card")
    expect(card).to_have_count(1)
    card.get_by_role("button", name="查看 Schema").click()
    assert (
        json.loads(page.get_by_role("dialog").locator("pre").text_content()) == schema
    )
    page.keyboard.press("Escape")
    card.get_by_role("button", name="复制为新版本").click()
    expect(page.get_by_label("规范版本")).to_have_value("2")
    page.get_by_label("判别规范").fill("第二版评分规范")
    page.get_by_role("button", name="保存定义").click()
    expect(card).to_have_count(2)


def cut_media(page, base, directory):
    state = page.request.get(base + "/api/workspace").json()
    front = next(a for a in state["assets"] if a["name"] == "synthetic-front-20hz.mp4")
    media = page.request.get(base + front["media_url"]).body()
    # Append a legal, empty MP4 free box for a distinct file with identical frame pixels.
    page.get_by_test_id("nav-media").click()
    page.get_by_test_id("upload-media").set_input_files(
        [
            {"name": "original.mp4", "mimeType": "video/mp4", "buffer": media},
            {
                "name": "test-import.mp4",
                "mimeType": "video/mp4",
                "buffer": media + b"\0\0\0\x08free",
            },
        ]
    )
    expect(page.get_by_role("heading", name="test-import.mp4")).to_be_visible()
    page.wait_for_function(
        "() => document.querySelector('.clip-stage video')?.readyState >= 2"
    )
    state2 = page.request.get(base + "/api/workspace").json()
    assert len(state2["assets"]) == len(state["assets"]) + 1
    page.get_by_label("切片名称").fill("第一段")
    page.keyboard.press("i")
    expect(page.get_by_label("切片名称")).to_have_value("第一段i")
    page.get_by_label("切片名称").fill("第一段")
    page.get_by_label("切片名称").blur()
    for key in ("Shift+ArrowRight", "i", "Shift+ArrowRight", "o"):
        page.keyboard.press(key)
    assert int(page.get_by_label("起始帧").input_value()) == 10
    assert int(page.get_by_label("结束帧").input_value()) == 20
    page.get_by_role("button", name="保存并切下一拍").click()
    expect(page.get_by_label("切片名称")).to_have_value("")
    assert int(page.get_by_label("起始帧").input_value()) == 21
    for edge, boundary in (("in", 15), ("out", 45)):
        handle = page.get_by_test_id("clip-" + edge)
        handle.hover()
        box = page.get_by_test_id("clip-rail").bounding_box()
        page.mouse.down()
        page.mouse.move(
            box["x"] + box["width"] * boundary / front["frame_count"],
            box["y"] + 33,
            steps=4,
        )
        page.mouse.up()
    page.get_by_label("切片名称").fill("重叠段")
    page.get_by_label("切片名称").blur()
    page.keyboard.press("Enter")
    expect(page.locator(".clip-band.saved")).to_have_count(2)
    page.locator(".clip-block").filter(has_text="重叠段").click()
    page.wait_for_function("() => !document.querySelector('.clip-stage video').paused")
    page.keyboard.press("k")
    assert int(page.get_by_label("起始帧").input_value()) == 15
    assert int(page.get_by_label("结束帧").input_value()) == 44
    page.screenshot(path=directory / "slicer.png")
    page.locator(".clip-entry").filter(has_text="重叠段").get_by_role(
        "button", name="组装样本"
    ).click()
    expect(page.get_by_label("样本名称")).to_have_value("重叠段")
    expect(page.get_by_text("公共播放时长", exact=False)).to_contain_text("1.500 s")
    page.get_by_role("button", name="保存并进入工作台").click()


def check_management(page, base, directory):
    page.goto(base)
    create_definition(page, directory)
    cut_media(page, base, directory)
    page.get_by_test_id("answer-class-1").click()
    page.get_by_test_id("answer-flags-0").click()
    page.get_by_test_id("answer-flags-1").click()
    page.get_by_test_id("start-span").click()
    page.get_by_test_id("step-next").click()
    page.get_by_test_id("capture-event").click()
    page.get_by_test_id("step-next").click()
    page.get_by_test_id("end-span").click()
    page.get_by_test_id("answer-score").fill("8")
    page.get_by_test_id("answer-note").fill("独立测试")
    with page.expect_response(
        lambda r: r.url.endswith("/api/results") and r.request.method == "POST"
    ) as saved:
        page.get_by_test_id("human-submit").click()
    assert saved.value.ok, saved.value.text()
    answer = saved.value.json()["answer"]
    assert answer == {
        "class": "乙",
        "flags": ["甲", "乙"],
        "score": 8,
        "note": "独立测试",
        "event": {"slot": "view_1", "frame": 16},
        "span": {"slot": "view_1", "start_frame": 15, "end_frame": 17},
    }, answer
    with page.expect_response(
        lambda r: r.url.endswith("/api/run") and r.request.method == "POST"
    ) as mock:
        page.get_by_test_id("mock-run").click()
    assert mock.value.ok, mock.value.text()
    page.get_by_test_id("nav-datasets").click()
    page.get_by_title("表格视图").click()
    page.get_by_label("按状态筛选").select_option("diff")
    expect(page.locator(".sample-table article")).to_have_count(1)
    page.get_by_title("克隆样本").click()
    page.get_by_role("button", name="保存并进入工作台").click()
    expect(page.get_by_test_id("sample-select")).to_be_visible()
    page.get_by_test_id("nav-datasets").click()
    page.get_by_label("搜索样本").fill("副本")
    page.get_by_title("删除样本", exact=True).click()
    page.get_by_role("button", name="确认删除").click()
    expect(page.locator(".sample-card")).to_have_count(0)
    page.get_by_label("搜索样本").fill("")
    expect(page.locator(".sample-card")).to_have_count(1)
    page.screenshot(path=directory / "datasets.png")
    state = page.request.get(base + "/api/workspace").json()
    definitions = [d for d in state["definitions"] if d["name"] == "事件记录"]
    assert definitions[1]["source_definition_id"] == definitions[0]["id"]
    assert saved.value.json()["definition_id"] == definitions[0]["id"]
    return {
        "versions": [d["version"] for d in definitions],
        "answer": answer,
        "mock": mock.value.json()["answer"],
    }
