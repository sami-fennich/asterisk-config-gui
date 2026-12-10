#!/usr/bin/env python3
"""Regenerate the screenshots in docs/images from the demo configuration.

Needs Playwright (pip install playwright && playwright install chromium) and a
running GUI on the demo configuration with the simulated Asterisk CLI:

    ASTGUI_ASTERISK=$PWD/tools/fake_asterisk.py python3 astconf_gui.py \\
        --confdir examples/demo-config --backup-dir /tmp/astgui-bk &
    python3 tools/take_screenshots.py
"""
import asyncio
import os
import sys

from playwright.async_api import async_playwright

URL = os.environ.get("ASTGUI_URL", "http://127.0.0.1:8099/")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "images")


async def page(browser, w=1440, h=900, scheme="light"):
    return await browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=2, color_scheme=scheme)


async def goto(pg, frag, wait=1500):
    await pg.goto(URL + "?r=%s#%s" % (frag.replace("/", "_"), frag))
    await pg.wait_for_timeout(wait)
    await pg.evaluate("document.activeElement && document.activeElement.blur()")


async def main():
    os.makedirs(OUT, exist_ok=True)
    out = lambda n: os.path.join(OUT, n)  # noqa: E731
    async with async_playwright() as p:
        b = await p.chromium.launch()

        pg = await page(b)
        await goto(pg, "pjsip.conf")
        await pg.screenshot(path=out("main-screen.png"))

        pg = await page(b, scheme="dark")
        await goto(pg, "pjsip.conf")
        await pg.screenshot(path=out("main-screen-dark.png"))

        pg = await page(b, h=1100)
        await goto(pg, "providers/itsp-registration.conf")
        await pg.screenshot(path=out("trunk-card.png"))

        pg = await page(b, h=1000)
        await goto(pg, "extensions.conf")
        await pg.screenshot(path=out("dialplan-blocks.png"))

        pg = await page(b, h=900)
        await goto(pg, "pjsip.conf")
        await pg.evaluate("""(()=>{const k=[...document.querySelectorAll('tr[data-ln] .k')].find(e=>/^media_encryption/.test(e.textContent.trim()));
            k.closest('tr').scrollIntoView({block:'center'});})()""")
        await pg.wait_for_timeout(300)
        k = pg.locator("tr[data-ln] .k", has_text="media_encryption").first
        await k.hover()
        await pg.wait_for_timeout(700)
        await pg.screenshot(path=out("hover-help.png"))

        pg = await page(b, h=760)
        await goto(pg, "")
        await pg.fill("#gsearch", "198.51.100")
        await pg.press("#gsearch", "Enter")
        await pg.wait_for_timeout(1500)
        await pg.screenshot(path=out("global-search.png"))

        pg = await page(b, h=1000)
        await goto(pg, "checks")
        await pg.click("#loadedbtn")
        await pg.wait_for_timeout(1800)
        await pg.screenshot(path=out("checks.png"), full_page=True)

        pg = await page(b, h=900)
        await goto(pg, "status")
        await pg.evaluate("runShow({id:'contacts'})")
        await pg.wait_for_timeout(1500)
        await pg.screenshot(path=out("live-status.png"))

        pg = await page(b, h=900)
        await goto(pg, "calls")
        await pg.wait_for_timeout(500)
        await pg.screenshot(path=out("calls.png"))

        pg = await page(b, w=1500, h=1300)
        await goto(pg, "network")
        await pg.screenshot(path=out("network.png"), full_page=True)

        await b.close()
    print("screenshots written to", os.path.abspath(OUT))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
