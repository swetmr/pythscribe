"""Drive a running Streamlit demo with Playwright, checking local and server interactions.

    streamlit run demos/streamlit_nyc_demo/app.py --server.headless true --server.port 8533
    python demos/streamlit_nyc_demo/drive_headless.py http://127.0.0.1:8533

For the paired negative control, start a separate server with STNYC_TEST_CORRUPT_HOURLY=1 and pass
--expect-corruption to this script. Both the hourly-sums and held-out R² badges must turn red.
That run leaves the normal screenshots intact.
"""
from __future__ import annotations

import argparse
import math
from io import BytesIO
from pathlib import Path

from PIL import Image
from playwright.sync_api import expect, sync_playwright

SHOTS = Path(__file__).resolve().parent / "screenshots"
DEFAULT_VIEWPORT = (1536, 864)
CASES = [
    ("What-if fares", "whatif", "per_mile", "Per-mile rate ($)", 3, "total", "2_whatif.png"),
    # At full size SGD can reach identical ending weights after two or more epochs at the default rate.
    ("Train a fare predictor", "train", "lr", "Epochs", 2, "w", "3_train.png"),
    ("Cluster trips", "cluster", "eps", "Min samples", 3, "clusters", "4_cluster.png"),
]


def require(ok, message):
    if not ok:
        raise AssertionError(message)
    print(message, flush=True)


def run_count(page):
    return int(page.get_by_test_id("server-rerun-count").inner_text())


def panel_for(page, name):
    tab = page.get_by_role("tab", name=name, exact=True)
    tab.click()
    expect(tab).to_have_attribute("aria-selected", "true")
    return page.get_by_role("tabpanel").filter(visible=True)


def get_frame(panel, *, server=False):
    frame = panel.frame_locator('iframe').nth(int(server))
    status = frame.locator("#status")
    expect(status).to_have_attribute("data-ready", "1", timeout=120_000)
    return frame


def status(frame):
    return frame.locator("#status").evaluate("e => ({...e.dataset})")


def slider_steps(slider, steps, key):
    slider.focus()
    for _ in range(steps):
        slider.press(key)


def browser_badge(frame, expected):
    badge = frame.locator("#check")
    expect(badge).to_have_attribute("data-state", expected)
    if expected == "unchecked":
        expect(badge).to_have_text("")
        assert badge.get_attribute("data-same") is None
    else:
        expect(badge).to_have_attribute("data-same", "true" if expected == "passed" else "false")
    return badge


def aligned(left, right):
    a, b = left.bounding_box(), right.bounding_box()
    assert a and b and abs(a["y"] - b["y"]) <= 3, (left, a, b)
    assert abs(a["height"] - b["height"]) <= 1, (left, a, b)
    return a, b


def check_layout(page, panel, frames=()):
    panel.evaluate("e => e.closest('[data-testid=stMain]')?.scrollTo(0, 0)")
    title = page.get_by_role("heading", name="NYC taxi trips · compiled Python", exact=True).bounding_box()
    header = page.get_by_test_id("stHeader").bounding_box()
    assert title and header and title["y"] >= header["y"] + header["height"], (title, header)
    bounds = panel.bounding_box()
    viewport = page.viewport_size
    assert bounds and bounds["y"] >= 0 and bounds["y"] + bounds["height"] <= viewport["height"], bounds
    assert bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= viewport["width"], bounds
    assert panel.evaluate("""e => {
        const main = e.closest('[data-testid=stMain]');
        return main.scrollHeight <= main.clientHeight + 1 && main.scrollWidth <= main.clientWidth + 1;
    }"""), "Streamlit main area requires scrolling"
    for frame in frames:
        fits = frame.locator("body").evaluate("e => e.scrollHeight <= window.innerHeight + 1")
        assert fits, "iframe content extends below its viewport"
    if frames:
        left, right = frames
        browser_card = panel.locator('.stVerticalBlock[class*="st-key-paired-panel-browser-"]')
        server_card = panel.locator('.stVerticalBlock[class*="st-key-paired-panel-server-"]')
        a, b = aligned(browser_card, server_card)
        assert abs((a["y"] + a["height"]) - (b["y"] + b["height"])) <= 3, (a, b)
        aligned(browser_card.locator(".paired-title"), server_card.locator(".paired-title"))
        for selector in ("#summary", "#detail", "#status", "#check", *(
                f'#{node.get_attribute("id")}' for node in left.locator("canvas, #weights, #sizes").all())):
            aligned(left.locator(selector), right.locator(selector))
        browser_rows = left.locator(".control").all()
        server_rows = panel.locator('.stVerticalBlock[class*="st-key-native-control-"]').all()
        assert len(browser_rows) == len(server_rows)
        for a, b in zip(browser_rows, server_rows):
            aligned(a, b)
            first, second = a.locator(".control-label"), b.locator(".control-label")
            aligned(first, second)
            assert first.evaluate("e => getComputedStyle(e).fontSize") == second.evaluate(
                "e => getComputedStyle(e).fontSize"
            )
        browser_sliders = left.locator('input[type="range"]').all()
        server_sliders = panel.locator('.stSlider [role="group"] > [data-orientation]').all()
        assert len(browser_sliders) == len(server_sliders)
        for a, b in zip(browser_sliders, server_sliders):
            first, second = a.bounding_box(), b.bounding_box()
            assert first and second and abs(first["y"] + first["height"] / 2 -
                                            second["y"] - second["height"] / 2) <= 3, (first, second)


def check_slider_fill(track, progress, expected):
    if progress == 0:
        return  # The minimum setting has no filled segment.
    # Chromium and Firefox expose different pseudo-elements. Check the actual track pixels away from the thumb.
    with Image.open(BytesIO(track.screenshot(scale="css"))) as png:
        image = png.convert("RGB")
    width, height = image.size
    stop = max(4, math.floor((width - 14) * progress / 2))
    best_row = max(sum(image.getpixel((x, y)) == expected for x in range(2, stop))
                   for y in range(height))
    assert best_row >= (stop - 2) * .75, (track, expected, progress, best_row, stop)


def check_tracks(panel, client):
    browser_sliders = client.locator('input[type="range"]').all()
    server_sliders = panel.locator('.stSlider [role="group"] > [data-orientation]').all()
    assert len(browser_sliders) == len(server_sliders) > 0
    for browser_slider, server_slider in zip(browser_sliders, server_sliders):
        progress = browser_slider.evaluate("e => (e.value - e.min) / (e.max - e.min)")
        check_slider_fill(browser_slider, progress, (34, 116, 74))
        check_slider_fill(server_slider.locator(":scope > div:first-child"), progress, (180, 35, 24))


def check_tab(page, requests, case, corrupt):
    name, kind, slider_id, native_label, steps, result_key, shot = case
    panel = panel_for(page, name)
    client = get_frame(panel)
    server = get_frame(panel, server=True)
    damaged = {"whatif": "hourly sums", "train": "held-out R²"}.get(kind) if corrupt else None
    badge_state = "failed" if damaged else "passed"
    badge = browser_badge(client, badge_state)
    if damaged:
        expect(badge).to_have_text(f"Differs from plain Python · {damaged}")
        expect(badge).to_have_css("color", "rgb(180, 35, 24)")
    else:
        expect(badge).to_have_css("color", "rgb(20, 99, 60)")
        if kind == "train":
            expect(badge).to_have_text("Matches plain Python · SGD weights, loss, "
                                       "held-out R², original weights, scatter points")
    print(f"{name} reference badge {badge_state}: {badge.inner_text()}", flush=True)
    summary = client.locator("#summary").inner_text()
    if damaged == "held-out R²":
        expect(server.locator("#summary")).not_to_have_text(summary)
    else:
        expect(server.locator("#summary")).to_have_text(summary)
    if kind == "train":
        expect(server.locator("#weights")).to_have_text(client.locator("#weights").inner_text(), use_inner_text=True)

    if not corrupt:
        check_layout(page, panel, (client, server))
        page.screenshot(path=str(SHOTS / shot))
    check_tracks(panel, client)

    old = status(client)
    before = run_count(page)
    request_count = len(requests)
    slider = client.locator(f"#{slider_id}")
    slider_steps(slider, steps, "ArrowRight")
    browser_badge(client, "unchecked")
    page.wait_for_timeout(350)  # Allow delayed HTTP or WebSocket activity to surface.
    new = status(client)
    require(new[result_key] != old[result_key] and int(new["runs"]) > int(old["runs"])
            and run_count(page) == before and new["net"] == "0" and len(requests) == request_count,
            f"{name} browser slider: result changed, reruns {before} -> {run_count(page)}, 0 network requests, blank badge")

    invocations = {}
    for tab_name, _, *_ in CASES:
        other_panel = panel_for(page, tab_name)
        invocations[tab_name] = int(status(get_frame(other_panel, server=True))["invocation"])
    assert run_count(page) == before
    panel = panel_for(page, name)
    native = panel.get_by_role("slider", name=native_label, exact=True)
    if not native.count():
        # Streamlit's inner input carries the accessible name on versions using this markup.
        native = panel.locator(f'input[type="range"][aria-label="{native_label}"]')
    native.focus()
    native.press("ArrowRight")
    expect(page.get_by_test_id("server-rerun-count")).to_have_text(str(before + 1), timeout=120_000)
    for tab_name, _, *_ in CASES:
        other_panel = panel_for(page, tab_name)
        new_server = get_frame(other_panel, server=True)
        expect(new_server.locator("#status")).to_have_attribute("data-run", str(before + 1), timeout=120_000)
        timing = status(new_server)
        assert int(timing["invocation"]) == invocations[tab_name] + 1, (tab_name, timing)
        elapsed = float(timing["ms"])
        assert math.isfinite(elapsed) and elapsed > 0, (tab_name, timing)
    panel = panel_for(page, name)
    server = get_frame(panel, server=True)
    browser_badge(server, "unchecked")
    print(f"{name} native slider: reruns {before} -> {before + 1}, all three kernels called and timed", flush=True)
    client = get_frame(panel)
    current = status(client)
    require(current["runs"] == new["runs"] and current[result_key] == new[result_key],
            f"{name} browser state survived the server rerun")
    slider_steps(client.locator(f"#{slider_id}"), steps, "ArrowLeft")
    badge = browser_badge(client, badge_state)
    if damaged:
        expect(badge).to_have_text(f"Differs from plain Python · {damaged}")
        expect(badge).to_have_css("color", "rgb(180, 35, 24)")


def parse_viewport(value):
    try:
        width, height = map(int, value.lower().replace("×", "x").split("x"))
        if width >= 1 and height >= 1:
            return width, height
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("expected WIDTHxHEIGHT in CSS pixels")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", default="http://127.0.0.1:8533")
    parser.add_argument("--expect-corruption", action="store_true")
    parser.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    parser.add_argument("--viewport", type=parse_viewport, default=DEFAULT_VIEWPORT, metavar="WIDTHxHEIGHT")
    args = parser.parse_args()
    width, height = args.viewport
    with sync_playwright() as playwright:
        browser = getattr(playwright, args.browser).launch()
        try:
            page = browser.new_page(viewport={"width": width, "height": height})
            requests = []
            page.on("request", lambda request: requests.append(request))
            page.on("websocket", lambda ws: ws.on("framesent", lambda payload: requests.append(payload)))
            page.goto(args.url, timeout=120_000)
            expect(page.get_by_role("tab", name="Server race")).to_be_visible(timeout=120_000)
            require(run_count(page) == 0, "Initial load: 0 reruns")
            for case in CASES:
                check_tab(page, requests, case, args.expect_corruption)
            if not args.expect_corruption:
                panel = panel_for(page, "Server race")
                panel.get_by_role("button", name="Run the race").click()
                expect(panel.get_by_text("Race result", exact=False)).to_be_visible(timeout=180_000)
                expect(panel.get_by_test_id("stVegaLiteChart")).to_have_count(2, timeout=30_000)
                check_layout(page, panel)
                page.screenshot(path=str(SHOTS / "1_race.png"))
                print(f"Race result and both plots fit at {width}×{height}", flush=True)
        finally:
            browser.close()
    print("ALL PASS (negative control)" if args.expect_corruption else "ALL PASS")


if __name__ == "__main__":
    main()

