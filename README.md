# coin-bot

Personal automation for adding coins to cart on coins.bank.gov.ua via Playwright.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install playwright
.venv/bin/playwright install chromium
```

## Usage

1. Save a logged-in session (one-time):

   ```bash
   .venv/bin/python save_session.py
   ```

2. Run a buy:

   ```bash
   # one-shot — open page, click, exit
   .venv/bin/python buy_fast.py

   # auto-fire — capture Turnstile token, replay immediately
   .venv/bin/python buy_fast.py --auto --target-url <coin url>

   # daemon — keeps page warm, fires on `touch ./go`
   .venv/bin/python buy_fast.py --watch --target-url <coin url>

   # test mode — capture+fire then keep browser open
   .venv/bin/python buy_fast.py --test --target-url <coin url>
   ```
