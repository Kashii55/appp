#!/usr/bin/env python3
"""
VRBO Selenium Scraper (with smooth incremental scrolling)

This is the original script you provided with a small, non-invasive change:
- added smooth incremental scrolling (`slow_scroll_to_bottom`) that scrolls the page slowly
  so VRBO can lazy-load results before we gather names/prices.

Everything else is left exactly as you wrote it — selectors, parsing, saving, and flow —
so it should plug into your existing workflow without disturbing other logic.

Usage: same as before. If you want the scroll to be slower/faster, tweak `scroll_pause`
and `max_scrolls` when calling `scrape_vrbo` in `main()`.
"""

import re
import os
import glob
import time
import math
import pandas as pd
from urllib.parse import quote
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.chrome.options import Options


def sanitize_name(dest: str) -> str:
    s = dest.strip()
    s = s.replace(',', '')
    s = s.replace('/', '-')
    s = re.sub(r"\s+", '-', s)
    s = re.sub(r'[^A-Za-z0-9\-]', '', s)
    return s


def build_vrbo_url(destination: str, start: str, end: str, adults: int) -> str:
    dest_encoded = quote(destination)
    url = (
        "https://www.vrbo.com/search?"
        f"destination={dest_encoded}&flexibility=0_DAY&d1={start}&startDate={start}&d2={end}&endDate={end}&adults={adults}"
    )
    return url


def parse_price_and_nights(text: str):
    if not text or not isinstance(text, str):
        return None, None, None

    m = re.match(r"^\s*([^0-9\-\s]+)", text)
    currency = m.group(1).strip() if m else ''

    price_m = re.search(r"([0-9][0-9,\.]+)", text)
    total = None
    if price_m:
        num = price_m.group(1)
        num = num.replace(',', '')
        try:
            total = float(num)
        except ValueError:
            total = None

    nights_m = re.search(r"for\s*(\d+)\s*nights", text, re.IGNORECASE)
    nights = int(nights_m.group(1)) if nights_m else None

    if nights is None:
        nights_m2 = re.search(r"(\d+)\s*-?\s*night", text, re.IGNORECASE)
        if nights_m2:
            nights = int(nights_m2.group(1))

    return currency, total, nights


def slow_scroll_to_bottom(driver, scroll_pause: float = 0.8, step: int = 600, max_scrolls: int = 40):
    """
    Slowly scroll the VRBO results container (preferred) or the window as a fallback.

    - Tries to find the on-page results scroller (the element with class
      `scrollable-result-section`) and incrementally advances its `scrollTop`.
    - If that element can't be found, falls back to scrolling the whole window.

    Parameters:
    - scroll_pause: seconds to wait between increments (increase to be slower)
    - step: pixels per incremental scroll
    - max_scrolls: safety cap to stop scrolling after N increments
    """
    # try to scroll the dedicated results container first (non-invasive)
    try:
        scroller = driver.find_element(By.CSS_SELECTOR, 'div.scrollable-result-section')
    except Exception:
        scroller = None

    if scroller:
        try:
            last_pos = driver.execute_script("return arguments[0].scrollTop;", scroller)
        except Exception:
            last_pos = None

        scrolls = 0
        while scrolls < max_scrolls:
            # increment the container's scrollTop
            try:
                driver.execute_script("arguments[0].scrollTop = arguments[0].scrollTop + arguments[1];", scroller, step)
            except Exception:
                break

            time.sleep(scroll_pause)

            try:
                new_pos = driver.execute_script("return arguments[0].scrollTop;", scroller)
            except Exception:
                new_pos = None

            # if position didn't change, try a small extra nudge then stop
            if last_pos is not None and new_pos is not None and new_pos == last_pos:
                try:
                    driver.execute_script("arguments[0].scrollTop = arguments[0].scrollTop + 100;", scroller)
                except Exception:
                    pass
                time.sleep(scroll_pause / 2)
                break

            last_pos = new_pos
            scrolls += 1

        # allow final lazy-load attach
        time.sleep(1.0)
        return

    # --- fallback to window scrolling if scroller not found ---
    try:
        last_height = driver.execute_script("return document.body.scrollHeight")
    except Exception:
        last_height = None

    scrolls = 0
    while scrolls < max_scrolls:
        driver.execute_script("window.scrollBy(0, arguments[0]);", step)
        time.sleep(scroll_pause)

        try:
            new_height = driver.execute_script("return document.body.scrollHeight")
        except Exception:
            new_height = None

        if last_height is None or (new_height is not None and new_height > last_height):
            last_height = new_height
            scrolls += 1
            continue
        else:
            driver.execute_script("window.scrollBy(0, 100);")
            time.sleep(scroll_pause / 2)
            break

    time.sleep(1.0)

def scrape_vrbo(url: str, driver: webdriver.Chrome, wait_timeout: int = 15, scroll_pause: float = 0.8, step: int = 600, max_scrolls: int = 40, max_pages: int = 20):
    """
    Scrape the VRBO search results across multiple pages.

    - Opens the search URL, scrolls the (inner) results container slowly to trigger lazy-load,
      collects names/prices on the current page, then clicks the `Next page` button and
      repeats until the button is disabled/missing or `max_pages` is reached.

    Returns a list of row dicts (same shape as before).
    """
    driver.get(url)
    wait = WebDriverWait(driver, wait_timeout)

    name_selector = 'h3.uitk-heading.uitk-heading-5.overflow-wrap.uitk-layout-grid-item.underline-title-on-hover.uitk-layout-grid-item-has-row-start'
    price_selector = 'div.uitk-text.uitk-type-end.uitk-type-300.uitk-text-default-theme'

    all_rows = []
    page = 0

    while page < max_pages:
        page += 1
        # wait for some listings to appear on the page
        try:
            wait.until(EC.presence_of_all_elements_located((By.CSS_SELECTOR, name_selector)))
        except TimeoutException:
            print(f"Timed out waiting for listings to load on page {page}.")

        # scroll current results container (or fallback to window scroll)
        slow_scroll_to_bottom(driver, scroll_pause=scroll_pause, step=step, max_scrolls=max_scrolls)

        # extract names/prices for this page
        names = [el.text.strip() for el in driver.find_elements(By.CSS_SELECTOR, name_selector)]
        prices = [el.text.strip() for el in driver.find_elements(By.CSS_SELECTOR, price_selector)]

        # If lengths mismatch, try best-effort pairing by index
        max_len = max(len(names), len(prices))
        for i in range(max_len):
            name = names[i] if i < len(names) else ''
            price_text = prices[i] if i < len(prices) else ''
            currency, total, nights = parse_price_and_nights(price_text)
            if total is None:
                per_night = None
            else:
                if nights and nights > 0:
                    per_night = total / nights
                else:
                    per_m = re.search(r"([0-9][0-9,\\.]*)\\s*/?per\\s*night", price_text, re.IGNORECASE)
                    if per_m:
                        per = float(per_m.group(1).replace(',', ''))
                        per_night = per
                    else:
                        per_night = None

            all_rows.append({
                'Name': name,
                'Total Price': total,
                'Nights': nights,
                'Price per Night': per_night,
                'Raw Price Text': price_text,
                'Currency': currency
            })

        # Try to find next button; if missing or disabled, break
        try:
            next_btn = driver.find_element(By.CSS_SELECTOR, 'button[data-stid="next-button"]')
        except Exception:
            # no next button -> last page
            break

        # check for disabled/aria-disabled/disabled class
        try:
            disabled_attr = next_btn.get_attribute('disabled')
            aria_disabled = next_btn.get_attribute('aria-disabled')
            classes = next_btn.get_attribute('class') or ''
            if disabled_attr or (aria_disabled and aria_disabled.lower() == 'true') or 'disabled' in classes:
                break
        except Exception:
            pass

        # record a sentinel to detect page change
        prev_first = names[0] if names else None

        # click next (use JS click to avoid issues)
        try:
            driver.execute_script("arguments[0].click();", next_btn)
        except Exception:
            try:
                next_btn.click()
            except Exception:
                break

        # wait for the next page to load by waiting for the first listing to change
        try:
            def first_listing_changed(drv):
                els = drv.find_elements(By.CSS_SELECTOR, name_selector)
                if not els:
                    return False
                cur = els[0].text.strip()
                return prev_first is None or cur != prev_first

            wait.until(first_listing_changed)
        except Exception:
            # fallback short sleep then continue
            time.sleep(2)

        # small sleep to let lazy-load start on the new page
        time.sleep(0.5)

    return all_rows


def save_csv(rows, dest_sanitized, start, end):
    filename = f"vrbo_{dest_sanitized}_{start}_{end}.csv"
    df = pd.DataFrame(rows)
    df.to_csv(filename, index=False)
    print(f"Saved {len(df)} rows to {filename}")
    return filename


def compute_averages_for_all_runs(pattern='vrbo_*.csv'):
    files = glob.glob(pattern)
    if not files:
        print('No vrbo CSV files found to average.')
        return None

    summary = []
    for f in files:
        try:
            df = pd.read_csv(f)
            if 'Price per Night' not in df.columns:
                continue
            vals = df['Price per Night'].dropna().astype(float)
            if len(vals) == 0:
                continue
            avg = vals.mean()
            currency = ''
            if 'Currency' in df.columns and not df['Currency'].isnull().all():
                currency = df['Currency'].dropna().iloc[0]
            summary.append((os.path.basename(f).replace('.csv', ''), avg, currency))
        except Exception as e:
            print(f'Failed to process {f}: {e}')

    if not summary:
        print('No valid data found across vrbo files.')
        return None

    out_rows = []
    for name, avg, currency in summary:
        formatted = f"{currency}{math.floor(avg) if not math.isnan(avg) else avg}" if currency else f"{math.floor(avg) if not math.isnan(avg) else avg}"
        out_rows.append({'Name': name, 'Average per night': formatted})

    out_df = pd.DataFrame(out_rows)
    out_df.to_csv('average.csv', index=False)
    print('Saved averages to average.csv')
    return 'average.csv'


def main():
    chrome_options = Options()
    # Uncomment to run headless
    # chrome_options.add_argument('--headless=new')
    chrome_options.add_argument('--no-sandbox')
    chrome_options.add_argument('--disable-dev-shm-usage')

    driver = webdriver.Chrome(service=ChromeService(ChromeDriverManager().install()), options=chrome_options)

    try:
        while True:
            destination = input('Destination (e.g. "Florida, United States of America"): ').strip()
            start = input('Start date (YYYY-MM-DD): ').strip()
            end = input('End date (YYYY-MM-DD): ').strip()
            adults = input('Adults (number): ').strip()
            try:
                adults_int = int(adults)
            except ValueError:
                adults_int = 2

            url = build_vrbo_url(destination, start, end, adults_int)
            print('Opening URL:', url)

            # Call scrape_vrbo with default scroll settings — tweak scroll_pause/step/max_scrolls if needed
            rows = scrape_vrbo(url, driver, scroll_pause=0.8, step=600, max_scrolls=40)

            dest_sanitized = sanitize_name(destination)
            filename = save_csv(rows, dest_sanitized, start, end)

            cont = input('Run another search? (yes/no): ').strip().lower()
            if cont not in ('y', 'yes'):
                compute_averages_for_all_runs()
                print('Done. Exiting.')
                break
            else:
                print('Starting next search...')
    finally:
        driver.quit()


if __name__ == '__main__':
    main()
