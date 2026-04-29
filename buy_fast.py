"""
Fast personal automation for adding a coin to cart on coins.bank.gov.ua.

Two modes:
  python buy_fast.py
      one-shot — opens browser with saved cookies, clicks, exits.
  python buy_fast.py --watch
      daemon — keeps the page open ready to fire instantly on a trigger file.
      To buy:  touch /tmp/coin-bot/go
      To stop: Ctrl+C in the daemon terminal.

Optimisations kept light on purpose: aggressive blocking made Cloudflare
Turnstile fail with Error 600010. We only block known third-party trackers
and reuse a saved session (cookies) for fast login.
"""
import argparse
import sys
import time
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

PRODUCT_URL = "https://coins.bank.gov.ua/arhistratig-mihajil-c-/p-1126.html"
ROOT = Path(__file__).parent
SESSION_FILE = ROOT / "session.json"
TRIGGER = ROOT / "go"

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/147.0.0.0 Safari/537.36"
)

# Don't block any resource types — Cloudflare flags missing resources as
# automation. The only safe optimization is blocking pure third-party
# trackers, which Cloudflare doesn't expect to fingerprint.
BLOCK_TYPES = set()

# Pure third-party tracker hosts. Anything here is aborted regardless of type.
BLOCK_HOSTS = (
    "google-analytics.com",
    "googletagmanager.com",
    "googleadservices.com",
    "googlesyndication.com",
    "facebook.net",
    "facebook.com",
    "doubleclick.net",
    "yandex.ru",
    "mc.yandex",
    "hotjar.com",
    "clarity.ms",
)


def make_route(page, state=None):
    """
    state: optional dict with keys 'intercepting' (bool) and 'captured' (dict).
    When intercepting is True, the next add_product POST is captured and
    aborted instead of being delivered to the server. This lets us pre-warm
    a valid Turnstile token without actually buying.
    """
    def route(route_obj):
        req = route_obj.request
        url = req.url
        if req.resource_type in BLOCK_TYPES:
            return route_obj.abort()
        if any(h in url for h in BLOCK_HOSTS):
            return route_obj.abort()
        if (
            state is not None
            and state.get("intercepting")
            and "action=add_product" in url
            and req.method == "POST"
        ):
            state["captured"] = {"url": url, "body": req.post_data}
            state["intercepting"] = False
            return route_obj.abort("failed")
        return route_obj.continue_()
    page.route("**/*", route)


READY_PROBE = """
// Mark any element that gets a submit/click listener bound on it.
// This lets us detect *exactly* when product.min.js binds its handler,
// no fixed timing required.
(() => {
    const orig = EventTarget.prototype.addEventListener;
    EventTarget.prototype.addEventListener = function(type, listener, opts) {
        if (type === 'submit' || type === 'click') {
            try {
                if (!this.__handlerTypes) this.__handlerTypes = {};
                this.__handlerTypes[type] = true;
            } catch (e) {}
        }
        return orig.call(this, type, listener, opts);
    };
})();
"""


def build_context(p):
    if not SESSION_FILE.exists():
        print("ERROR: session.json missing. Run save_session.py first.")
        sys.exit(1)
    browser = p.chromium.launch(
        headless=False,
        args=["--disable-blink-features=AutomationControlled"],
    )
    ctx = browser.new_context(
        storage_state=str(SESSION_FILE),
        user_agent=UA,
        locale="uk-UA",
        viewport={"width": 1366, "height": 900},
    )
    ctx.add_init_script(READY_PROBE)
    return browser, ctx


def attach_listeners(page, captured):
    def on_response(resp):
        if "action=add_product" in resp.url:
            try:
                body = resp.text()
            except Exception:
                body = "<binary>"
            captured.append((resp.status, body[:500]))
            print(f"<<< {resp.status}: {body[:300]}", flush=True)

    page.on("response", on_response)
    page.on("dialog", lambda d: (print(f"DIALOG: {d.message}", flush=True), d.dismiss()))


def open_product(page):
    page.goto(PRODUCT_URL, wait_until="domcontentloaded", timeout=30_000)
    page.wait_for_selector("button.btn-primary.buy", timeout=15_000)
    # Click as soon as a submit/click handler is bound. Detected via the
    # patched addEventListener — works whether the binding is on the form,
    # the button, or document/window (delegated jQuery handlers).
    try:
        page.wait_for_function(
            """() => {
                const form = document.querySelector('form[name="cart_quantity"]');
                const btn  = document.querySelector('button.btn-primary.buy');
                const has = (el, type) => !!(el && el.__handlerTypes && el.__handlerTypes[type]);
                return has(form, 'submit')
                    || has(btn, 'click')
                    || has(document, 'submit')
                    || has(window, 'submit');
            }""",
            timeout=5_000,
        )
    except PWTimeout:
        # Fallback: handler may have been bound via inline onsubmit attribute
        # or some other path the probe doesn't catch — just give the runtime
        # a short grace and click anyway.
        page.wait_for_timeout(800)


def click_buy(page, captured, timeout_s: float = 25):
    captured.clear()
    btn = page.locator("button.btn-primary.buy").first
    t0 = time.perf_counter()
    btn.click()
    deadline = time.time() + timeout_s
    while time.time() < deadline and not captured:
        page.wait_for_timeout(10)
    dt = (time.perf_counter() - t0) * 1000
    if captured:
        print(f"click->response: {dt:.0f}ms", flush=True)
    else:
        print(f"click->timeout after {dt:.0f}ms — no XHR", flush=True)


def one_shot():
    with sync_playwright() as p:
        browser, ctx = build_context(p)
        page = ctx.new_page()
        make_route(page)
        captured = []
        attach_listeners(page, captured)

        t0 = time.perf_counter()
        open_product(page)
        print(f"page ready in {(time.perf_counter()-t0)*1000:.0f}ms", flush=True)
        click_buy(page, captured)

        # Refresh saved cookies for next run.
        ctx.storage_state(path=str(SESSION_FILE))
        time.sleep(1)
        ctx.close()
        browser.close()


REPLAY_JS = """
async (data) => {
    const r = await fetch(data.url, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
            'X-Requested-With': 'XMLHttpRequest',
            'Accept': 'application/json, text/javascript, */*; q=0.01',
        },
        body: data.body,
        credentials: 'include',
    });
    const text = await r.text();
    return { status: r.status, body: text.slice(0, 600) };
}
"""


FIRE_JS = """
async (token) => {
    const form = document.querySelector('form[name="cart_quantity"]');
    if (!form) return { error: 'no form on target page' };

    // Inject the pre-warmed Turnstile token into both fields the site reads.
    const setHidden = (name, value) => {
        let el = form.querySelector(`input[name="${name}"]`);
        if (!el) {
            el = document.createElement('input');
            el.type = 'hidden';
            el.name = name;
            form.appendChild(el);
        }
        el.value = value;
    };
    setHidden('cf-turnstile-response', token);
    setHidden('token', token);

    // Build URL-encoded body from current form fields.
    const fd = new FormData(form);
    const body = new URLSearchParams(fd).toString();

    // Resolve POST URL — form.action plus current ?cid= if present.
    let url = form.action;
    const cidM = location.search.match(/[?&]cid=(\\d+)/);
    if (cidM && !url.includes('cid=')) {
        url += (url.includes('?') ? '&' : '?') + 'cid=' + cidM[1];
    }

    const r = await fetch(url, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
            'X-Requested-With': 'XMLHttpRequest',
            'Accept': 'application/json, text/javascript, */*; q=0.01',
        },
        body,
        credentials: 'include',
    });
    const text = await r.text();
    return { status: r.status, body: text.slice(0, 600) };
}
"""


def _extract_token(captured):
    if not captured or not captured.get("body"):
        return None
    from urllib.parse import parse_qs
    parsed = parse_qs(captured["body"])
    return parsed.get("cf-turnstile-response", [None])[0]


def watch_mode(prewarm_url: str, target_url: str):
    print(f"Trigger file: {TRIGGER}")
    print(f"  prewarm: {prewarm_url}")
    print(f"  target:  {target_url}")
    print("Daemon mode. Ctrl+C to quit.\n")
    if TRIGGER.exists():
        TRIGGER.unlink()

    state = {"intercepting": False, "captured": None}

    with sync_playwright() as p:
        browser, ctx = build_context(p)
        # Two tabs: one cycles Turnstile tokens, one keeps target form ready.
        prewarm_page = ctx.new_page()
        target_page = ctx.new_page()
        make_route(prewarm_page, state)
        make_route(target_page)  # block trackers only, no intercepting

        def prewarm():
            t0 = time.perf_counter()
            state["captured"] = None
            state["intercepting"] = True
            try:
                prewarm_page.goto(prewarm_url, wait_until="domcontentloaded", timeout=30_000)
                prewarm_page.wait_for_selector("button.btn-primary.buy", timeout=15_000)
                prewarm_page.locator("button.btn-primary.buy").first.click()
            except Exception as e:
                print(f"prewarm error: {e}", flush=True)
            deadline = time.time() + 20
            while time.time() < deadline and not state["captured"]:
                prewarm_page.wait_for_timeout(50)
            dt = (time.perf_counter() - t0) * 1000
            if state["captured"]:
                token = _extract_token(state["captured"])
                tlen = len(token or "")
                print(f"prewarmed in {dt:.0f}ms — token ready ({tlen}b)", flush=True)
            else:
                state["intercepting"] = False
                print(f"WARN: prewarm timed out after {dt:.0f}ms", flush=True)

        def arm_target():
            t0 = time.perf_counter()
            try:
                target_page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)
                target_page.wait_for_selector("button.btn-primary.buy", timeout=15_000)
                # Give product.min.js a moment to inject ?cid= into the URL
                # and finish populating form fields.
                target_page.wait_for_timeout(700)
            except Exception as e:
                print(f"arm_target error: {e}", flush=True)
            print(f"target armed in {(time.perf_counter()-t0)*1000:.0f}ms — {target_page.url}", flush=True)

        # Initial setup: arm target tab + prewarm token in parallel-ish.
        arm_target()
        prewarm()

        try:
            while True:
                if TRIGGER.exists():
                    trigger_t = time.perf_counter()
                    TRIGGER.unlink()
                    token = _extract_token(state["captured"])
                    state["captured"] = None
                    if not token:
                        print("ERROR: no pre-warmed token", flush=True)
                    else:
                        try:
                            result = target_page.evaluate(FIRE_JS, token)
                            dt = (time.perf_counter() - trigger_t) * 1000
                            if "error" in result:
                                print(f"trigger->FAIL after {dt:.0f}ms: {result['error']}", flush=True)
                            else:
                                print(
                                    f"trigger->response: {dt:.0f}ms  [{result['status']}] {result['body'][:200]}",
                                    flush=True,
                                )
                        except Exception as e:
                            dt = (time.perf_counter() - trigger_t) * 1000
                            print(f"replay error after {dt:.0f}ms: {e}", flush=True)
                    ctx.storage_state(path=str(SESSION_FILE))
                    # Refresh both tabs for next round.
                    arm_target()
                    prewarm()
                    continue
                target_page.wait_for_timeout(20)
        except KeyboardInterrupt:
            print("\nstopping")
        finally:
            ctx.close()
            browser.close()


def auto_fire(target_url: str):
    """Open target page, capture a Turnstile token via the prewarm trick,
    immediately fire the buy with that captured request. Single shot."""
    state = {"intercepting": False, "captured": None}
    with sync_playwright() as p:
        browser, ctx = build_context(p)
        page = ctx.new_page()
        make_route(page, state)

        t_start = time.perf_counter()
        try:
            page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)
            page.wait_for_selector("button.btn-primary.buy", timeout=15_000)
            state["intercepting"] = True
            page.locator("button.btn-primary.buy").first.click()
        except Exception as e:
            print(f"open/click error: {e}", flush=True)

        # Wait for prewarm capture (token + body) to land.
        deadline = time.time() + 20
        while time.time() < deadline and not state["captured"]:
            page.wait_for_timeout(50)
        capture_ms = (time.perf_counter() - t_start) * 1000

        if not state["captured"]:
            print(f"FAIL: did not capture Turnstile token within {capture_ms:.0f}ms", flush=True)
            ctx.close()
            browser.close()
            return

        token_len = len(_extract_token(state["captured"]) or "")
        print(f"captured in {capture_ms:.0f}ms (token {token_len}b) — firing", flush=True)

        # Replay the captured request directly. Same URL, same body, same token.
        t_fire = time.perf_counter()
        try:
            result = page.evaluate(REPLAY_JS, state["captured"])
            fire_ms = (time.perf_counter() - t_fire) * 1000
            total_ms = (time.perf_counter() - t_start) * 1000
            print(
                f"fired in {fire_ms:.0f}ms (total {total_ms:.0f}ms)  [{result['status']}] {result['body'][:300]}",
                flush=True,
            )
        except Exception as e:
            print(f"replay error: {e}", flush=True)

        ctx.storage_state(path=str(SESSION_FILE))
        time.sleep(1)
        ctx.close()
        browser.close()


def test_mode(prewarm_url: str, target_url: str):
    """Two tabs: capture token on prewarm tab, fire on target tab, KEEP
    browser open so the user can manually inspect / click around."""
    print(f"  prewarm: {prewarm_url}")
    print(f"  target:  {target_url}")
    print("Opening two tabs, capturing, firing, then waiting (Ctrl+C to quit)\n")

    state = {"intercepting": False, "captured": None}

    with sync_playwright() as p:
        browser, ctx = build_context(p)
        prewarm_page = ctx.new_page()
        target_page = ctx.new_page()
        make_route(prewarm_page, state)
        make_route(target_page)

        # Step 1: load target page first so it's ready when we fire.
        t = time.perf_counter()
        target_page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)
        target_page.wait_for_selector("button.btn-primary.buy", timeout=15_000)
        target_page.wait_for_timeout(700)
        print(f"target loaded in {(time.perf_counter()-t)*1000:.0f}ms — {target_page.url}", flush=True)

        # Step 2: prewarm — capture a Turnstile token on the prewarm tab.
        t = time.perf_counter()
        state["captured"] = None
        state["intercepting"] = True
        try:
            prewarm_page.goto(prewarm_url, wait_until="domcontentloaded", timeout=30_000)
            prewarm_page.wait_for_selector("button.btn-primary.buy", timeout=15_000)
            prewarm_page.locator("button.btn-primary.buy").first.click()
        except Exception as e:
            print(f"prewarm error: {e}", flush=True)
        deadline = time.time() + 20
        while time.time() < deadline and not state["captured"]:
            prewarm_page.wait_for_timeout(50)
        capture_ms = (time.perf_counter() - t) * 1000
        token = _extract_token(state["captured"]) if state["captured"] else None
        if not token:
            print(f"FAIL: no token captured after {capture_ms:.0f}ms — quitting", flush=True)
        else:
            print(f"captured in {capture_ms:.0f}ms ({len(token)}b token)", flush=True)

            # Step 3: fire on target tab using captured token.
            t = time.perf_counter()
            try:
                result = target_page.evaluate(FIRE_JS, token)
                fire_ms = (time.perf_counter() - t) * 1000
                if "error" in result:
                    print(f"fire FAIL after {fire_ms:.0f}ms: {result['error']}", flush=True)
                else:
                    print(
                        f"fire OK in {fire_ms:.0f}ms  [{result['status']}] {result['body'][:300]}",
                        flush=True,
                    )
            except Exception as e:
                print(f"fire error: {e}", flush=True)

            ctx.storage_state(path=str(SESSION_FILE))

        print("\nBrowser open. Click Купити on either tab to inspect Turnstile behaviour.")
        print("Ctrl+C here to close.\n")
        try:
            while True:
                target_page.wait_for_timeout(500)
        except KeyboardInterrupt:
            print("\nstopping")
        finally:
            ctx.close()
            browser.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--watch", action="store_true", help="daemon mode")
    parser.add_argument("--auto", action="store_true",
                        help="single-shot: capture token then auto-fire")
    parser.add_argument("--test", action="store_true",
                        help="capture+fire then keep browser open for inspection")
    parser.add_argument(
        "--prewarm-url",
        default=PRODUCT_URL,
        help="URL to use for Turnstile token pre-warming (any always-available coin)",
    )
    parser.add_argument(
        "--target-url",
        default=None,
        help="URL of the coin to actually buy; defaults to --prewarm-url",
    )
    args = parser.parse_args()
    target_url = args.target_url or args.prewarm_url
    if args.test:
        test_mode(args.prewarm_url, target_url)
    elif args.auto:
        auto_fire(target_url)
    elif args.watch:
        watch_mode(args.prewarm_url, target_url)
    else:
        one_shot()


if __name__ == "__main__":
    main()
