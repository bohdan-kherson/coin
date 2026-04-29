"""
Run once: opens browser on the login page. Log in manually. Script polls the
page and as soon as it sees a "logged in" marker (logout link or account URL),
it saves cookies + localStorage to session.json and exits.

No terminal interaction required.
"""
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

SESSION_FILE = Path(__file__).parent / "session.json"
LOGIN_URL = "https://coins.bank.gov.ua/login.php"
TIMEOUT_SEC = 600  # give yourself up to 10 min to log in


def is_logged_in(page) -> bool:
    try:
        if "/account" in page.url or "/index.php?account" in page.url:
            return True
        if page.locator("a[href*='logoff'], a:has-text('Вийти')").count() > 0:
            return True
    except Exception:
        pass
    return False


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/147.0.0.0 Safari/537.36"
            ),
            locale="uk-UA",
            viewport={"width": 1366, "height": 900},
        )
        page = context.new_page()
        page.goto(LOGIN_URL, wait_until="domcontentloaded")

        print("=" * 60)
        print("Log in in the opened browser window.")
        print("As soon as login succeeds, session will be saved automatically.")
        print(f"Waiting up to {TIMEOUT_SEC}s...")
        print("=" * 60)

        deadline = time.time() + TIMEOUT_SEC
        while time.time() < deadline:
            if is_logged_in(page):
                context.storage_state(path=str(SESSION_FILE))
                print(f"OK: detected login, saved session to {SESSION_FILE}")
                break
            time.sleep(1.5)
        else:
            print("Timed out waiting for login.")

        context.close()
        browser.close()


if __name__ == "__main__":
    main()
