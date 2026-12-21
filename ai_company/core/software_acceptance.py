"""Objective gates for browser-delivered software and game artwork.

This module is intentionally separate from model review: a reviewer cannot
approve a browser game whose files were never built, whose requested sprites
are absent, or whose page never ran in a real browser.
"""
from __future__ import annotations

import os
import re
import shutil
import xml.etree.ElementTree as ET
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any, Dict
from urllib.parse import urlsplit

GAME_SPRITE_IDS = ("mario", "goomba", "coin", "brick", "question-block", "pipe")
_DRAWABLE_SVG_TAGS = {"path", "rect", "circle", "ellipse", "polygon", "polyline", "line"}


def is_game_request(request: str) -> bool:
    """Recognize a game deliverable from the founder's words, not a planner vote."""
    text = (request or "").casefold()
    return bool(re.search(
        r"\b(game|mario|platformer|goomba|gameplay|video game)\b|بازی",
        text,
        re.IGNORECASE,
    ))


def browser_is_required(request: str) -> bool:
    """Whether the founder explicitly required a browser execution."""
    text = (request or "").casefold()
    return bool(re.search(r"\bbrowser\b|web browser|مرورگر", text))


def validate_game_art(workdir: Path, request: str) -> Dict[str, Any]:
    """Require the original sprite asset the founder clarified was missing.

    A game must include a local SVG sprite sheet, with separate drawable
    symbols for the elements named in the Mario brief, and the source must
    actually reference every symbol. The browser probe checks that those
    references resolve to visible sprites.
    """
    if not is_game_request(request):
        return {"required": False, "passed": True, "reason": "not a game request"}
    path = Path(workdir) / "assets" / "sprites.svg"
    if not path.is_file():
        return {"required": True, "passed": False, "path": "assets/sprites.svg",
                "missing": list(GAME_SPRITE_IDS), "reason": "the sprite sheet is missing"}
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError) as exc:
        return {"required": True, "passed": False, "path": "assets/sprites.svg",
                "missing": list(GAME_SPRITE_IDS),
                "reason": f"the sprite sheet is not valid SVG ({type(exc).__name__})"}

    elements = {element.attrib.get("id"): element for element in root.iter()
                if element.attrib.get("id")}
    missing = []
    for sprite_id in GAME_SPRITE_IDS:
        element = elements.get(sprite_id)
        if element is None:
            missing.append(sprite_id)
            continue
        drawable = any(
            node.tag.rsplit("}", 1)[-1].casefold() in _DRAWABLE_SVG_TAGS
            for node in element.iter()
        )
        if not drawable:
            missing.append(sprite_id)

    source_parts = []
    for source in Path(workdir).rglob("*"):
        if (not source.is_file() or "node_modules" in source.parts
                or source.suffix.casefold() not in {".html", ".js", ".css"}):
            continue
        try:
            source_parts.append(source.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
    app_source = "\n".join(source_parts)
    referenced = [sprite_id for sprite_id in GAME_SPRITE_IDS
                  if re.search(r"(?:\./|/)?assets/sprites\.svg#" + re.escape(sprite_id)
                               + r"(?:\b|[^A-Za-z0-9_-])", app_source)]
    for sprite_id in GAME_SPRITE_IDS:
        if sprite_id not in referenced and sprite_id not in missing:
            missing.append(sprite_id)

    return {"required": True, "passed": not missing, "path": "assets/sprites.svg",
            "symbols": [item for item in GAME_SPRITE_IDS if item in elements],
            "referenced": referenced, "missing": missing,
            "reason": "" if not missing else "sprite artwork is missing, empty, or unused"}


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format: str, *_args: Any) -> None:
        pass

    def do_GET(self) -> None:
        if self.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        super().do_GET()


def _browser_executable() -> str | None:
    """Prefer an OS browser; Playwright's managed browser is the fallback."""
    configured = os.environ.get("CHROMIUM_PATH") or os.environ.get("BROWSER_PATH")
    if configured and Path(configured).is_file():
        return configured
    for candidate in ("google-chrome", "google-chrome-stable", "chromium",
                      "chromium-browser", "msedge", "chrome"):
        path = shutil.which(candidate)
        if path:
            return path
    return None


async def probe_browser(workdir: Path, request: str, *, timeout: int = 20) -> Dict[str, Any]:
    """Load the generated page in headless Chromium and exercise the game.

    `probe_game` in build_lab uses a recording canvas under Node. This separate
    check uses Playwright with a real browser: the page must load, display the
    requested HUD and original sprite symbols, move in response to ArrowRight,
    have no uncaught browser errors, and produce a screenshot. Network requests
    outside the temporary local project server are blocked during the probe.
    """
    required = browser_is_required(request)
    game = is_game_request(request)
    if not required:
        return {"required": False, "probed": False, "passed": True,
                "reason": "the founder did not require browser execution"}

    root = Path(workdir).resolve()
    screenshot_path = root / "browser-preview.png"
    screenshot_path.unlink(missing_ok=True)
    index = root / "index.html"
    if not index.is_file():
        return {"required": True, "probed": False, "passed": False, "environment": False,
                "reason": "index.html is missing"}

    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return {"required": True, "probed": False, "passed": False, "environment": True,
                "reason": "Playwright is not installed in the execution environment"}

    result: Dict[str, Any] = {
        "required": True, "probed": False, "passed": False, "environment": False,
        "screenshot": str(screenshot_path),
    }
    server = None
    browser = None
    failures = []
    console_errors = []
    page_errors = []
    try:
        handler = partial(_QuietHandler, directory=str(root))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        origin = f"http://127.0.0.1:{port}"
        url = f"{origin}/index.html"

        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                headless=True, executable_path=_browser_executable(),
                args=["--no-sandbox", "--disable-dev-shm-usage"],
                timeout=timeout * 1000)
            result["probed"] = True
            context = await browser.new_context(viewport={"width": 1024, "height": 768})
            page = await context.new_page()
            page.set_default_timeout(timeout * 1000)
            page.set_default_navigation_timeout(timeout * 1000)
            page.on("pageerror", lambda error: page_errors.append(str(error)[:300]))
            page.on("console", lambda message: console_errors.append(message.text[:300])
                    if message.type == "error" else None)

            async def restrict_network(route):
                parsed = urlsplit(route.request.url)
                local = (parsed.scheme in {"data", "blob"}
                         or (parsed.scheme == "http" and parsed.hostname == "127.0.0.1"
                             and parsed.port == port))
                if local:
                    await route.continue_()
                else:
                    await route.abort()

            await page.route("**/*", restrict_network)
            await page.goto(url, wait_until="load", timeout=timeout * 1000)
            await page.wait_for_function("document.readyState === 'complete'",
                                         timeout=timeout * 1000)
            if game:
                await page.wait_for_function(
                    """() => window.__GAME_TEST__ && window.__GAME_TEST__.ready === true
                         && typeof window.__GAME_TEST__.getState === 'function'""",
                    timeout=timeout * 1000)
            await page.wait_for_timeout(250)

            snapshot = await page.evaluate("""() => {
              const canvas = document.querySelector('canvas');
              const test = window.__GAME_TEST__;
              let state = null;
              try { state = test && typeof test.getState === 'function' ? test.getState() : null; }
              catch (error) { state = {__error: String(error)}; }
              const uses = Array.from(document.querySelectorAll('svg use')).map((node) => {
                let bounds = {width: 0, height: 0};
                try { bounds = node.getBBox(); } catch (_) {}
                const viewport = node.ownerSVGElement?.getBoundingClientRect();
                const style = getComputedStyle(node);
                return {href: node.getAttribute('href') ||
                    node.getAttributeNS('http://www.w3.org/1999/xlink', 'href') || '',
                  visible: bounds.width > 0 && bounds.height > 0 && viewport
                    && viewport.width > 0 && viewport.height > 0
                    && style.display !== 'none' && Number(style.opacity || 1) > 0};
              });
              const images = Array.from(document.images).map((image) => ({
                src: image.getAttribute('src') || '', complete: image.complete,
                width: image.naturalWidth, height: image.naturalHeight
              }));
              return {ready: document.readyState, title: document.title,
                bodyText: (document.body && document.body.innerText || '').slice(0, 1000),
                canvas: canvas ? {width: canvas.width, height: canvas.height,
                  rect: canvas.getBoundingClientRect().toJSON()} : null,
                state, uses, images};
            }""")
            result.update({"url": url, "title": snapshot.get("title", ""),
                           "canvas": snapshot.get("canvas"),
                           "images": snapshot.get("images", [])})
            if snapshot.get("ready") != "complete":
                failures.append("the document did not finish loading")
            if not snapshot.get("title"):
                failures.append("the document title is empty")
            if not snapshot.get("canvas") and not (snapshot.get("bodyText") or "").strip():
                failures.append("the browser loaded a blank page")

            if game:
                body_text = str(snapshot.get("bodyText") or "").upper()
                for label in ("MARIO", "SCORE", "WORLD 1-1", "TIME"):
                    if label not in body_text:
                        failures.append(f"the visible browser HUD is missing {label}")
                state = snapshot.get("state") or {}
                if state.get("ready") is not True:
                    failures.append("window.__GAME_TEST__.getState() did not report ready")
                x_before = state.get("playerX")
                if not isinstance(x_before, (int, float)):
                    failures.append("the game test hook did not expose numeric playerX")

                symbols = {sprite_id: False for sprite_id in GAME_SPRITE_IDS}
                for use in snapshot.get("uses") or []:
                    href = str(use.get("href") or "")
                    for sprite_id in GAME_SPRITE_IDS:
                        if href.endswith("#" + sprite_id) and use.get("visible"):
                            symbols[sprite_id] = True
                result["visible_sprites"] = symbols
                missing = [sprite_id for sprite_id, visible in symbols.items() if not visible]
                if missing:
                    failures.append("requested sprite symbols are not visibly rendered: "
                                    + ", ".join(missing))

                if isinstance(x_before, (int, float)):
                    await page.keyboard.down("ArrowRight")
                    await page.wait_for_timeout(180)
                    await page.keyboard.up("ArrowRight")
                    await page.wait_for_timeout(50)
                    x_after = await page.evaluate(
                        "window.__GAME_TEST__.getState().playerX")
                    result["player_x_before"] = x_before
                    result["player_x_after"] = x_after
                    if not isinstance(x_after, (int, float)) or x_after == x_before:
                        failures.append("ArrowRight did not move the player in the real browser")

            result["console_errors"] = console_errors[:10]
            result["page_errors"] = page_errors[:10]
            if console_errors:
                failures.append("browser console errors: " + "; ".join(console_errors[:3]))
            if page_errors:
                failures.append("uncaught browser errors: " + "; ".join(page_errors[:3]))
            try:
                await page.screenshot(path=str(screenshot_path), full_page=True)
            except Exception as exc:
                failures.append(f"browser screenshot failed ({type(exc).__name__})")
            result["failures"] = failures
            result["passed"] = not failures
            result["reason"] = "; ".join(failures) if failures else "real browser load and interaction passed"
            await context.close()
    except Exception as exc:
        result.update({"passed": False, "environment": not result.get("probed"),
                       "reason": f"browser execution failed ({type(exc).__name__}: {str(exc)[:180]})",
                       "failures": [f"{type(exc).__name__}: {str(exc)[:180]}"]})
    finally:
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
        if server is not None:
            server.shutdown()
            server.server_close()
    return result
