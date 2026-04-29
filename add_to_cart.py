"""
Personal automation: open NBU coin shop product page already authenticated
(session loaded from session.json), let Cloudflare Turnstile pass organically,
then click the regular "Add to cart" button.

Run save_session.py first to create session.json.
"""
import sys
import time
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

PRODUCT_URL = "https://coins.bank.gov.ua/arhistratig-mihajil-c-/p-1126.html"
SESSION_FILE = Path(__file__).parent / "session.json"


def main():
    if not SESSION_FILE.exists():
        print(f"ERROR: {SESSION_FILE} not found. Run save_session.py first.")
        return 1

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(
            storage_state=str(SESSION_FILE),
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/147.0.0.0 Safari/537.36"
            ),
            locale="uk-UA",
            viewport={"width": 1366, "height": 900},
        )
        page = context.new_page()

        print(f"[1/4] Open {PRODUCT_URL}")
        page.goto(PRODUCT_URL, wait_until="domcontentloaded", timeout=60_000)

        # Sanity check — is the session still valid?
        logged_in = page.locator("a:has-text('Вийти'), a[href*='logoff']").count() > 0
        print(f"      logged in: {logged_in}")

        try:
            page.locator("button:has-text('Прийняти'), .cc-btn").first.click(timeout=2_000)
        except PWTimeout:
            pass

        # Capture every add_product request + response, plus dialogs and console.
        captured_resp = []
        captured_req = []

        def on_response(resp):
            if "action=add_product" in resp.url:
                try:
                    body = resp.text()
                except Exception:
                    body = "<binary>"
                captured_resp.append((resp.status, resp.url, body[:1000]))
                print(f"      <<< RESP {resp.status} {resp.url}")
                print(f"          body: {body[:400]}")

        def on_request(req):
            if "action=add_product" in req.url:
                captured_req.append((req.method, req.url, req.post_data))
                print(f"      >>> REQ  {req.method} {req.url}")
                if req.post_data:
                    print(f"          data: {req.post_data[:300]}")

        page.on("response", on_response)
        page.on("request", on_request)
        page.on("dialog", lambda d: (print(f"      DIALOG: {d.type}: {d.message}"), d.dismiss()))
        page.on("console", lambda msg: msg.type in ("error", "warning") and print(f"      CONSOLE-{msg.type}: {msg.text[:200]}"))

        print("[2/5] Wait for Turnstile widget iframe")
        try:
            page.wait_for_selector(
                "iframe[src*='challenges.cloudflare.com'], iframe[src*='turnstile']",
                timeout=20_000,
            )
            print("      Turnstile iframe present")
        except PWTimeout:
            print("      Turnstile iframe not detected (continuing anyway)")

        # Give Turnstile a moment to actually generate the token in managed mode.
        time.sleep(4)
        token_len = page.evaluate(
            "(() => { const i = document.querySelector('input[name=\"cf-turnstile-response\"]'); return i ? (i.value || '').length : -1; })()"
        )
        print(f"      cf-turnstile-response length: {token_len}")

        print("[3/5] Locate buy button")
        candidates = [
            "button.btn-primary.buy",
            "form[name='cart_quantity'] button[type='submit']",
            "button:has-text('КУПИТИ')",
            "button:has-text('Купити')",
        ]
        target = None
        for sel in candidates:
            loc = page.locator(sel).first
            try:
                cnt = loc.count()
                visible = loc.is_visible() if cnt else False
            except Exception:
                cnt, visible = 0, False
            print(f"      {sel:55s} count={cnt} visible={visible}")
            if cnt and visible and target is None:
                target = (sel, loc)

        if target is None:
            print("ERROR: buy button not found. Dumping page.")
            page.screenshot(path="/tmp/coin-bot/no_button.png", full_page=True)
            Path("/tmp/coin-bot/no_button.html").write_text(page.content(), encoding="utf-8")
            time.sleep(3)
            context.close()
            browser.close()
            return 3

        sel, loc = target
        print(f"[4/5] Click via {sel}")
        try:
            loc.scroll_into_view_if_needed()
            loc.click()
        except Exception as e:
            print(f"      click failed: {e}")

        # Wait up to 45s. Also poll for visible toast/alert messages, since
        # the form may abort silently and only show a tooltip.
        print("[5/5] Waiting for response or page reaction...")
        deadline = time.time() + 45
        while time.time() < deadline and not captured_resp:
            page.wait_for_timeout(800)
            try:
                msgs = page.evaluate(
                    "(() => [...document.querySelectorAll('.toast, .alert, .error, .messageStackError, .messageStackSuccess, [role=\"alert\"]')].map(e => e.innerText.trim()).filter(Boolean))()"
                )
                if msgs:
                    print(f"      page msg: {msgs}")
                    break
            except Exception:
                pass

        if not captured_req:
            print("      No add_product request was sent — submit was aborted client-side.")
        if not captured_resp:
            print("      No add_product response observed within 45s.")
            page.screenshot(path="/tmp/coin-bot/no_xhr.png", full_page=True)
            Path("/tmp/coin-bot/no_xhr.html").write_text(page.content(), encoding="utf-8")

        # Refresh session file so cookies stay alive between runs.
        context.storage_state(path=str(SESSION_FILE))

        time.sleep(5)
        context.close()
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
