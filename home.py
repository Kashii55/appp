# hometogo_listings_only.py
"""
Selenium scraper for HomeToGo — collects data from listing cards on the search results page
(no detail page visits).

Requirements:
- pip install selenium webdriver-manager
- Chrome installed
"""

import csv
import time
import re
from datetime import datetime
from typing import List, Dict, Set

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager


def sanitize_filename(s: str) -> str:
    s = s.strip()
    s = re.sub(r"[\/:*?\"<>|,]+", "", s)
    s = re.sub(r"\s+", "_", s)
    return s


def extract_number_from_price(price_str: str) -> float:
    if not price_str or not price_str.strip():
        return 0.0
    cleaned = price_str.replace('\u00a0', ' ')
    m = re.search(r"[0-9]", cleaned)
    if not m:
        return 0.0
    first_digit_idx = m.start()
    number_part = cleaned[first_digit_idx:]
    number_part = re.sub(r"[^0-9.]", "", number_part)
    if number_part == "":
        return 0.0
    try:
        if '.' in number_part:
            return float(number_part)
        else:
            return float(int(number_part))
    except Exception:
        return 0.0


def extract_currency_symbol(price_str: str) -> str:
    if not price_str:
        return ''
    cleaned = price_str.replace('\u00a0', ' ')
    m = re.search(r"[0-9]", cleaned)
    if not m:
        return cleaned.strip()
    return cleaned[:m.start()].strip()


def extract_nights(nights_text: str) -> int:
    if not nights_text:
        return 1
    m = re.search(r"(\d+)\s*night", nights_text, flags=re.IGNORECASE)
    if m:
        try:
            return int(m.group(1))
        except:
            return 1
    m2 = re.search(r"(\d+)", nights_text)
    if m2:
        try:
            return int(m2.group(1))
        except:
            return 1
    return 1


def incremental_scroll(driver, per_scroll: int = 7, pause: float = 1.0, max_scrolls: int = 60):
    """
    Scroll in increments that attempt to load ~per_scroll new listing cards each step.
    Uses collect_listing_elements(driver) to count cards already present.
    """
    prev_count = 0
    stagnation = 0
    attempts = 0

    # initial small wait to allow first batch to render
    time.sleep(pause * 0.8)
    prev_elems = collect_listing_elements(driver)
    prev_count = len(prev_elems)

    while attempts < max_scrolls:
        attempts += 1
        # If we already have some cards, scroll to the last one (better than raw window scroll)
        try:
            elems = collect_listing_elements(driver)
            cur_count = len(elems)
        except Exception:
            elems = []
            cur_count = 0

        # If we've grown by at least per_scroll, reset stagnation and continue (we got a chunk)
        if cur_count >= prev_count + per_scroll:
            # we satisfied 1 incremental chunk; update prev_count and continue to try load further
            prev_count = cur_count
            stagnation = 0
            # small pause before next attempt so lazy load can proceed
            time.sleep(pause * 0.6)
            # continue loop to try to load next chunk
            continue

        # Not enough new items -> perform a scroll to attempt to load more
        try:
            if elems:
                # scroll to the last element to trigger loading of the next batch
                last = elems[-1]
                driver.execute_script("arguments[0].scrollIntoView({block: 'end', behavior: 'auto'});", last)
            else:
                # fallback: scroll down one viewport
                driver.execute_script("window.scrollBy(0, Math.floor(window.innerHeight * 0.9));")
        except Exception:
            driver.execute_script("window.scrollBy(0, Math.floor(window.innerHeight * 0.9));")

        # wait for content to load
        time.sleep(pause)

        # re-check number of elements
        try:
            new_elems = collect_listing_elements(driver)
            new_count = len(new_elems)
        except Exception:
            new_count = cur_count

        if new_count > cur_count:
            # progress made
            prev_count = new_count
            stagnation = 0
        else:
            stagnation += 1

        # if we see no growth for several consecutive attempts, stop early
        if stagnation >= 4:
            # small final pause then break
            time.sleep(pause * 0.5)
            break

    # final small wait to let last batch settle
    time.sleep(pause * 0.6)
    return



def collect_listing_elements(driver) -> List:
    """
    Try several selectors to gather listing card elements directly from the search results page.
    Returns a list of WebElements (deduped by outerHTML hash).
    """
    selectors = [
        'div[data-test="search-result"]',     # possible standardized test-id
        'article',                            # many sites use article for cards
        'div[class*="result-card"]',
        'div[class*="listing"]',
        'a[data-test*="listing"]',
        'a[href*="/rental/"]',                # anchors that may be listing cards
        'div[data-testid*="property-card"]',
        'div[data-test*="result"]',
        'div[data-testid*="search-result"]'
    ]
    found = []
    seen_html: Set[str] = set()
    for sel in selectors:
        try:
            elems = driver.find_elements(By.CSS_SELECTOR, sel)
        except Exception:
            elems = []
        for e in elems:
            try:
                outer = e.get_attribute('outerHTML') or ''
            except Exception:
                outer = ''
            if not outer:
                continue
            # simple dedupe by hashing a portion of outerHTML
            key = outer[:1000]
            if key in seen_html:
                continue
            seen_html.add(key)
            found.append(e)
    # Fallback: if nothing found, return all anchors that look like listings
    if not found:
        try:
            anchors = driver.find_elements(By.TAG_NAME, 'a')
            for a in anchors:
                href = a.get_attribute('href') or ''
                if '/search/' in href:
                    continue
                if '/rental/' in href or re.search(r'/[a-zA-Z0-9\-]{6,}', href):
                    outer = a.get_attribute('outerHTML') or ''
                    key = outer[:1000]
                    if key in seen_html:
                        continue
                    seen_html.add(key)
                    found.append(a)
        except Exception:
            pass
    return found


def extract_listing_data(elem) -> Dict:
    """
    Extract name, price_raw, nights_text from a listing card element WITHOUT navigating away.
    """
    data = {'name': '', 'price_raw': '', 'nights_text': '', 'avg_per_night': None, 'avg_numeric': None}
    try:
        # NAME: try several candidate selectors within listing element
        name_candidates = [
            '.c-black.ovh.text-large.text-overflow',
            '.title',
            'h2',
            'h3',
            'h1',
            '[data-test="title"]',
            '.listing-title',
            '.result-title'
        ]
        name_text = ''
        for sel in name_candidates:
            try:
                n_el = elem.find_element(By.CSS_SELECTOR, sel)
                name_text = n_el.text.strip()
                if name_text:
                    break
            except Exception:
                continue
        # If still empty, try aria-label or alt text inside
        if not name_text:
            try:
                name_text = elem.get_attribute('aria-label') or ''
            except Exception:
                name_text = ''
        data['name'] = name_text.strip() or ''

        # PRICE RAW: within card look for price span(s)
        price_text = ''
        try:
            # common pattern (as in user's sample)
            price_el = elem.find_element(By.CSS_SELECTOR, 'div.c-gray-extra-dark span')
            price_text = price_el.text.strip()
        except Exception:
            # try other probable selectors
            price_selectors = [
                'span[class*="price"]',
                'div.price span',
                '.price',
                '.fz32',
                '[data-test="price"]',
                'div[class*="price"] span'
            ]
            for ps in price_selectors:
                try:
                    p_el = elem.find_element(By.CSS_SELECTOR, ps)
                    price_text = p_el.text.strip()
                    if price_text:
                        break
                except Exception:
                    continue
        data['price_raw'] = price_text or ''

        # NIGHTS TEXT: often displayed near price
        nights_text = ''
        try:
            n_el = elem.find_element(By.CSS_SELECTOR, 'div.c-gray-extra-dark div')
            nights_text = n_el.text.strip()
        except Exception:
            nights_selectors = [
                'div[class*="nights"]',
                'div[class*="fee"]',
                '.text-small div',
                'div[class*="meta"]'
            ]
            for ns in nights_selectors:
                try:
                    ne = elem.find_element(By.CSS_SELECTOR, ns)
                    txt = ne.text.strip()
                    if txt:
                        nights_text = txt
                        break
                except Exception:
                    continue
        data['nights_text'] = nights_text or ''

        # Compute numeric avg
        price_value = extract_number_from_price(data['price_raw'])
        nights_value = extract_nights(data['nights_text'])
        if nights_value <= 0:
            nights_value = 1
        avg = 0.0
        if price_value > 0:
            avg = price_value / nights_value
        data['avg_numeric'] = avg

        currency = extract_currency_symbol(data['price_raw'])
        # pretty format
        if currency:
            if abs(avg - round(avg)) < 0.01:
                avg_display = f"{currency} {int(round(avg)):,}"
            else:
                avg_display = f"{currency} {avg:,.2f}"
        else:
            if abs(avg - round(avg)) < 0.01:
                avg_display = f"{int(round(avg)):,}"
            else:
                avg_display = f"{avg:,.2f}"
        data['avg_per_night'] = avg_display

    except Exception as e:
        # don't crash on a single bad card
        try:
            data['name'] = (elem.text or '')[:80]
        except Exception:
            data['name'] = ''
    return data


def save_csv(filename: str, rows: List[Dict]):
    with open(filename, 'w', newline='', encoding='utf-8') as f:
        writer = csv.writer(f)
        writer.writerow(['Name', 'Average per night', 'Price Raw', 'Nights Text'])
        for r in rows:
            writer.writerow([r.get('name', ''), r.get('avg_per_night', ''), r.get('price_raw', ''), r.get('nights_text', '')])
    print(f"Saved {len(rows)} rows to {filename}")


def main():
    options = webdriver.ChromeOptions()
    # options.add_argument('--headless=new')  # uncomment for headless mode if desired
    options.add_argument('--no-sandbox')
    options.add_argument('--disable-dev-shm-usage')

    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=options)
    wait = WebDriverWait(driver, 15)

    try:
        while True:
            destination = input('Destination (e.g. "Southport, QLD") -> ').strip()
            if not destination:
                print('Please enter a destination.')
                continue

            # interactive search to produce search id
            driver.get('https://www.hometogo.com/')
            try:
                search_input = wait.until(
                    EC.element_to_be_clickable((By.CSS_SELECTOR, 'input[data-test="autocomplete-input"], input[placeholder="Where to?"]'))
                )
                search_input.clear()
                time.sleep(0.3)
                search_input.send_keys(destination)
                time.sleep(0.8)
                try:
                    search_input.send_keys(Keys.ARROW_DOWN)
                    time.sleep(0.35)
                    search_input.send_keys(Keys.ENTER)
                    time.sleep(0.8)
                except Exception:
                    pass
                try:
                    suggestion = driver.find_element(
                        By.CSS_SELECTOR,
                        'div[data-test^="autocomplete-item"], li[data-test^="autocomplete-item"], div.autocomplete-item, ul[role="listbox"] li'
                    )
                    driver.execute_script("arguments[0].scrollIntoView(true);", suggestion)
                    suggestion.click()
                    time.sleep(0.6)
                except Exception:
                    pass
                btn = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, 'button[data-test="front-form-button"]')))
                btn.click()
            except Exception as e:
                print('Interactive search step had an issue:', e)
                print('You can continue; if search id not generated you will be asked for details manually.')

            try:
                wait.until(lambda d: '/search/' in d.current_url)
                cur_url = driver.current_url
                print('Generated search URL:', cur_url)
            except Exception:
                cur_url = driver.current_url
                print('Warning: search URL not detected automatically. Current URL:', cur_url)

            search_id = None
            if '/search/' in cur_url:
                try:
                    search_id = cur_url.split('/search/')[1].split('?')[0].strip('/')
                except Exception:
                    search_id = None

            start_date = input('Start date (YYYY-MM-DD) -> ').strip()
            end_date = input('End date (YYYY-MM-DD) -> ').strip()
            adults = input('Guests (adults) (e.g. 2) -> ').strip()
            try:
                dt_start = datetime.strptime(start_date, '%Y-%m-%d')
                dt_end = datetime.strptime(end_date, '%Y-%m-%d')
                duration = (dt_end - dt_start).days
                if duration <= 0:
                    print('End date must be after start date. Using duration=1')
                    duration = 1
            except Exception:
                print('Invalid dates provided. Using duration=1')
                duration = 1

            if not adults:
                adults = '1'

            if search_id:
                search_url = f'https://www.hometogo.com/search/{search_id}?adults={adults}&arrival={start_date}&duration={duration}'
            else:
                dest_q = destination.replace(' ', '%20')
                search_url = f'https://www.hometogo.com/search?destination={dest_q}&adults={adults}&arrival={start_date}&duration={duration}'

            print('Opening search URL:', search_url)
            driver.get(search_url)

            print('Incremental scrolling to load results (~7 listings per step)...')
            incremental_scroll(driver, per_scroll=7, pause=1.0, max_scrolls=60)


            print('Collecting listing elements (will NOT open detail pages)...')
            elements = collect_listing_elements(driver)
            print(f'Found {len(elements)} candidate listing elements.')

            scraped = []
            seen_pairs = set()
            for i, el in enumerate(elements):
                print(f'[{i+1}/{len(elements)}] Extracting from listing card (no navigation).')
                try:
                    # bring element into view for lazy sub-elements
                    try:
                        driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", el)
                        time.sleep(0.4)
                    except Exception:
                        pass
                    data = extract_listing_data(el)
                    # dedupe using (name, price_raw)
                    key = (data.get('name', '').strip(), data.get('price_raw', '').strip())
                    if key in seen_pairs:
                        print('  -> duplicate, skipping')
                        continue
                    seen_pairs.add(key)
                    if data['name'] and data['avg_per_night'] is not None:
                        scraped.append(data)
                except Exception as e:
                    print('  -> error extracting listing:', e)
                time.sleep(0.5)

            dest_s = sanitize_filename(destination)
            filename = f'hometogo_{dest_s}_{start_date}_{end_date}.csv'
            save_csv(filename, scraped)

            cont = input('Run new search? (yes/no) -> ').strip().lower()
            if cont in ('yes', 'y'):
                continue
            else:
                if scraped:
                    total = 0.0
                    count = 0
                    for r in scraped:
                        try:
                            val = float(r.get('avg_numeric') or 0.0)
                            if val > 0:
                                total += val
                                count += 1
                        except Exception:
                            pass
                    overall_avg = total / count if count else 0.0
                    currency = ''
                    for r in scraped:
                        if r.get('price_raw'):
                            currency = extract_currency_symbol(r['price_raw'])
                            if currency:
                                break
                    if currency:
                        overall_display = f"{currency} {int(round(overall_avg)):,}" if abs(overall_avg - round(overall_avg)) < 0.01 else f"{currency} {overall_avg:,.2f}"
                    else:
                        overall_display = f"{int(round(overall_avg)):,}" if abs(overall_avg - round(overall_avg)) < 0.01 else f"{overall_avg:,.2f}"
                    avg_filename = 'average.csv'
                    with open(avg_filename, 'w', newline='', encoding='utf-8') as f:
                        w = csv.writer(f)
                        w.writerow(['Name', 'Average per night'])
                        w.writerow([dest_s, overall_display])
                    print(f'Saved overall average to {avg_filename}')
                else:
                    print('No scraped items to calculate average from.')
                break

    except KeyboardInterrupt:
        print('\nInterrupted by user.')
    finally:
        try:
            driver.quit()
        except Exception:
            pass


if __name__ == '__main__':
    main()




