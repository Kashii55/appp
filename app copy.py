#  app_simple.py - Version without webdriver-manager dependency
# Place chromedriver.exe in your project folder or add to PATH

from flask import Flask, request, jsonify, render_template_string
from flask_cors import CORS
import threading
import time
import re
import traceback
from datetime import datetime
from statistics import mean
from urllib.parse import quote
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException

app = Flask(__name__)
CORS(app)

# Thread-safe search results store
search_results = {}
search_lock = threading.Lock()

# ---------- Simplified Driver setup (no webdriver-manager) ----------
def setup_driver(headless=True, implicit_wait=5):
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
    options.add_argument("--disable-gpu")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    
    # Use system chromedriver (must be in PATH or project folder)
    try:
        driver = webdriver.Chrome(options=options)
    except Exception as e:
        print(f"\n{'='*60}")
        print("ERROR: ChromeDriver not found!")
        print(f"{'='*60}")
        print("Please download chromedriver from:")
        print("  https://chromedriver.chromium.org/downloads")
        print("\nThen either:")
        print("  1. Place chromedriver.exe in this folder")
        print("  2. Add to PATH environment variable")
        print("  3. Place in C:\\Windows\\System32\\")
        print(f"{'='*60}\n")
        raise e
    
    driver.implicitly_wait(implicit_wait)
    
    try:
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {"source": 'Object.defineProperty(navigator, "webdriver", {get: () => undefined})'}
        )
    except Exception:
        pass
    return driver

def safe_quit(driver):
    try:
        if driver:
            driver.quit()
    except Exception:
        pass

# ---------- Thread-safe helpers ----------
def set_status(search_id, text):
    with search_lock:
        if search_id in search_results:
            search_results[search_id]['status'] = text

def add_result(search_id, result):
    with search_lock:
        if search_id in search_results:
            search_results[search_id]['results'].append(result)

def add_error(search_id, error):
    with search_lock:
        if search_id in search_results:
            search_results[search_id]['errors'].append(error)

def increment_completed(search_id):
    with search_lock:
        if search_id in search_results:
            search_results[search_id]['completed'] += 1


# ---------- Airbnb scraper (from air.py) ----------
def scrape_airbnb(location, checkin, checkout, guests, search_id):
    driver = None
    try:
        set_status(search_id, 'Scraping Airbnb...')
        driver = setup_driver(headless=False)
        
        d1 = datetime.strptime(checkin, "%Y-%m-%d")
        d2 = datetime.strptime(checkout, "%Y-%m-%d")
        nights = max(1, (d2 - d1).days)
        
        location_slug = re.sub(r"[^A-Za-z0-9]+", "-", location.strip()).strip("-")
        base = f"https://www.airbnb.com/s/{quote(location_slug)}/homes"
        url = f"{base}?adults={guests}&checkin={checkin}&checkout={checkout}&price_filter_num_nights={nights}"
        
        driver.get(url)
        time.sleep(3)
        
        all_prices = []
        dedupe_set = set()
        
        for page_num in range(1, 100):
            set_status(search_id, f'Airbnb: page {page_num}')
            
            # Scroll to load content
            for _ in range(100):
                driver.execute_script("window.scrollBy(0, window.innerHeight * 0.8);")
                time.sleep(1)
            
            cards = driver.find_elements(By.CSS_SELECTOR, 'div[data-testid="card-container"]')
            
            for card in cards:
                try:
                    price_elem = card.find_element(By.CSS_SELECTOR, 'span.atm_cs_l3jtxx__1v156lz')
                    price_text = price_elem.text.strip()
                    match = re.search(r'(\d{1,3}(?:,\d{3})*(?:\.\d+)?)', price_text)
                    if match:
                        price = float(match.group(1).replace(',', ''))
                        link = card.find_element(By.CSS_SELECTOR, "a").get_attribute("href") or ""
                        if link and link not in dedupe_set:
                            dedupe_set.add(link)
                            all_prices.append(price)
                except Exception:
                    continue
            
            # Try to find next button
            try:
                next_btn = driver.find_element(By.CSS_SELECTOR, 'a[aria-label="Next"]')
                driver.execute_script("arguments[0].scrollIntoView({block:'center'});", next_btn)
                time.sleep(0.5)
                next_btn.click()
                time.sleep(2)
            except Exception:
                break
        
        if all_prices:
            avg = mean(all_prices)
            add_result(search_id, {
                'website': 'Airbnb',
                'location': location,
                'checkin': checkin,
                'checkout': checkout,
                'avgPerNight': f'${avg:.2f}',
                'count': len(all_prices)
            })
        else:
            add_error(search_id, 'Airbnb: No prices found')
    except Exception as e:
        add_error(search_id, f'Airbnb: {str(e)}')
        print("[Airbnb] Exception:", traceback.format_exc())
    finally:
        increment_completed(search_id)
        safe_quit(driver)

# ---------- Booking.com scraper (from booking.py) ----------
def scrape_booking(location, checkin, checkout, guests, search_id):
    driver = None
    try:
        set_status(search_id, 'Scraping Booking.com...')
        driver = setup_driver(headless=False)
        
        url = (
            f"https://www.booking.com/searchresults.html?"
            f"ss={location}&checkin={checkin}&checkout={checkout}"
            f"&group_adults={guests}&no_rooms=1"
        )
        
        driver.get(url)
        time.sleep(4)
        
        all_prices = []
        prev_count = 0
        same_count_rounds = 0
        
        # Scroll to load all listings
        for attempt in range(200):
            driver.find_element(By.TAG_NAME, "body").send_keys(Keys.END)
            time.sleep(2)
            
            try:
                more_btn = driver.find_element(By.CSS_SELECTOR, "div.c3bdfd4ac2.a084498e74 button[type='button']")
                driver.execute_script("arguments[0].click();", more_btn)
                time.sleep(2)
            except Exception:
                pass
            
            listings = driver.find_elements(By.CSS_SELECTOR, "div[data-testid='property-card']")
            curr_count = len(listings)
            
            if curr_count == prev_count:
                same_count_rounds += 1
            else:
                same_count_rounds = 0
            prev_count = curr_count
            
            if same_count_rounds >= 3:
                break
        
        # Extract prices
        listings = driver.find_elements(By.CSS_SELECTOR, "div[data-testid='property-card']")
        set_status(search_id, f'Booking: processing {len(listings)} listings')
        
        for card in listings:
            try:
                price_text = card.find_element(By.CSS_SELECTOR, "span[data-testid='price-and-discounted-price']").text
                match = re.search(r'(\d{1,3}(?:,\d{3})*(?:\.\d+)?)', price_text.replace('\xa0', ' '))
                if match:
                    total_price = float(match.group(1).replace(',', ''))
                    
                    # Get nights info
                    try:
                        nights_text = card.find_element(By.CSS_SELECTOR, "div[data-testid='price-for-x-nights']").text
                        nights_match = re.search(r'(\d+)\s*night', nights_text, re.IGNORECASE)
                        nights = int(nights_match.group(1)) if nights_match else 1
                    except:
                        nights = 1
                    
                    per_night = total_price / nights if nights > 0 else total_price
                    all_prices.append(per_night)
            except Exception:
                continue
        
        if all_prices:
            avg = mean(all_prices)
            add_result(search_id, {
                'website': 'Booking.com',
                'location': location,
                'checkin': checkin,
                'checkout': checkout,
                'avgPerNight': f'${avg:.2f}',
                'count': len(all_prices)
            })
        else:
            add_error(search_id, 'Booking: No prices found')
    except Exception as e:
        add_error(search_id, f'Booking: {str(e)}')
        print("[Booking] Exception:", traceback.format_exc())
    finally:
        increment_completed(search_id)
        safe_quit(driver)

# ---------- VRBO scraper (from vrbo.py) ----------
def scrape_vrbo(location, checkin, checkout, guests, search_id):
    driver = None
    try:
        set_status(search_id, 'Scraping VRBO...')
        driver = setup_driver(headless=False)
        
        url = (
            f"https://www.vrbo.com/search?"
            f"destination={quote(location)}&flexibility=0_DAY"
            f"&d1={checkin}&startDate={checkin}&d2={checkout}&endDate={checkout}&adults={guests}"
        )
        
        driver.get(url)
        wait = WebDriverWait(driver, 15)
        time.sleep(2)
        
        name_selector = 'h3.uitk-heading.uitk-heading-5.overflow-wrap.uitk-layout-grid-item.underline-title-on-hover'
        price_selector = 'div.uitk-text.uitk-type-end.uitk-type-300.uitk-text-default-theme'
        
        all_prices = []
        
        for page_num in range(1, 100):
            set_status(search_id, f'VRBO: page {page_num}')
            
            try:
                wait.until(EC.presence_of_all_elements_located((By.CSS_SELECTOR, name_selector)))
            except TimeoutException:
                pass
            
            # Slow scroll
            for _ in range(10):
                driver.execute_script("window.scrollBy(0, 600);")
                time.sleep(0.8)
            
            price_elements = driver.find_elements(By.CSS_SELECTOR, price_selector)
            
            for elem in price_elements:
                try:
                    price_text = elem.text.strip()
                    # Extract currency and total
                    curr_match = re.match(r"^\s*([^0-9\-\s]+)", price_text)
                    price_match = re.search(r"([0-9][0-9,\.]+)", price_text)
                    nights_match = re.search(r"for\s*(\d+)\s*nights", price_text, re.IGNORECASE)
                    
                    if price_match:
                        total = float(price_match.group(1).replace(',', ''))
                        nights = int(nights_match.group(1)) if nights_match else 1
                        per_night = total / nights if nights > 0 else total
                        all_prices.append(per_night)
                except Exception:
                    continue
            
            # Try next button
            try:
                next_btn = driver.find_element(By.CSS_SELECTOR, 'button[data-stid="next-button"]')
                disabled = next_btn.get_attribute('disabled') or next_btn.get_attribute('aria-disabled') == 'true'
                if disabled:
                    break
                driver.execute_script("arguments[0].click();", next_btn)
                time.sleep(2)
            except Exception:
                break
        
        if all_prices:
            avg = mean(all_prices)
            add_result(search_id, {
                'website': 'VRBO',
                'location': location,
                'checkin': checkin,
                'checkout': checkout,
                'avgPerNight': f'${avg:.2f}',
                'count': len(all_prices)
            })
        else:
            add_error(search_id, 'VRBO: No prices found')
    except Exception as e:
        add_error(search_id, f'VRBO: {str(e)}')
        print("[VRBO] Exception:", traceback.format_exc())
    finally:
        increment_completed(search_id)
        safe_quit(driver)

# ---------- Stayz scraper (from stay.py) ----------
def scrape_stayz(location, checkin, checkout, guests, search_id):
    driver = None
    try:
        set_status(search_id, 'Scraping Stayz...')
        driver = setup_driver(headless=False)
        
        url = (
            f"https://www.stayz.com.au/search?"
            f"destination={quote(location)}"
            f"&d1={checkin}&startDate={checkin}"
            f"&d2={checkout}&endDate={checkout}&adults={guests}"
        )
        
        driver.get(url)
        wait = WebDriverWait(driver, 20)
        time.sleep(2)
        
        all_prices = []
        
        for page_num in range(1, 100):
            set_status(search_id, f'Stayz: page {page_num}')
            
            # Wait and scroll
            try:
                wait.until(EC.presence_of_element_located((By.XPATH, "//h3[contains(@class,'uitk-heading')]")))
            except TimeoutException:
                pass
            
            for _ in range(10):
                driver.execute_script("window.scrollBy(0, 600);")
                time.sleep(0.8)
            
            name_elems = driver.find_elements(By.XPATH, "//h3[contains(@class,'uitk-heading')]")
            price_elems = driver.find_elements(By.XPATH, "//div[contains(@class,'uitk-text') and contains(.,'per night')]")
            
            for price_elem in price_elems:
                try:
                    price_text = price_elem.text.strip()
                    match = re.search(r"([0-9][0-9,\.]+)", price_text)
                    if match:
                        price = float(match.group(1).replace(',', ''))
                        all_prices.append(price)
                except Exception:
                    continue
            
            # Try next button
            try:
                next_btn = driver.find_element(By.CSS_SELECTOR, 'button[data-stid="next-button"]')
                disabled = next_btn.get_attribute('disabled') or next_btn.get_attribute('aria-disabled') == 'true'
                if disabled:
                    break
                driver.execute_script("arguments[0].click();", next_btn)
                time.sleep(2)
            except Exception:
                break
        
        if all_prices:
            avg = mean(all_prices)
            add_result(search_id, {
                'website': 'Stayz',
                'location': location,
                'checkin': checkin,
                'checkout': checkout,
                'avgPerNight': f'AU$ {avg:.0f}',
                'count': len(all_prices)
            })
        else:
            add_error(search_id, 'Stayz: No prices found')
    except Exception as e:
        add_error(search_id, f'Stayz: {str(e)}')
        print("[Stayz] Exception:", traceback.format_exc())
    finally:
        increment_completed(search_id)
        safe_quit(driver)

# ---------- HomeToGo scraper (from home.py) ----------
def scrape_hometogo(location, checkin, checkout, guests, search_id):
    driver = None
    try:
        set_status(search_id, 'Scraping HomeToGo...')
        driver = setup_driver(headless=False)
        
        # First get search ID
        driver.get('https://www.hometogo.com/')
        wait = WebDriverWait(driver, 15)
        time.sleep(1)
        
        try:
            search_input = wait.until(
                EC.element_to_be_clickable((By.CSS_SELECTOR, 'input[data-test="autocomplete-input"]'))
            )
            search_input.clear()
            search_input.send_keys(location)
            time.sleep(0.8)
            search_input.send_keys(Keys.ARROW_DOWN)
            time.sleep(0.35)
            search_input.send_keys(Keys.ENTER)
            time.sleep(0.8)
            
            btn = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, 'button[data-test="front-form-button"]')))
            btn.click()
            time.sleep(2)
        except Exception:
            pass
        
        # Calculate duration
        d1 = datetime.strptime(checkin, '%Y-%m-%d')
        d2 = datetime.strptime(checkout, '%Y-%m-%d')
        duration = max(1, (d2 - d1).days)
        
        # Build final URL
        search_id_match = re.search(r'/search/([^?/]+)', driver.current_url)
        if search_id_match:
            search_slug = search_id_match.group(1)
            url = f'https://www.hometogo.com/search/{search_slug}?adults={guests}&arrival={checkin}&duration={duration}'
        else:
            url = f'https://www.hometogo.com/search?destination={quote(location)}&adults={guests}&arrival={checkin}&duration={duration}'
        
        driver.get(url)
        time.sleep(2)
        
        all_prices = []
        
        # Incremental scroll
        for _ in range(1000):
            driver.execute_script("window.scrollBy(0, window.innerHeight * 0.9);")
            time.sleep(1)
        
        # Collect listings
        selectors = [
            'div[data-test="search-result"]',
            'article',
            'div[class*="result-card"]',
            'a[href*="/rental/"]'
        ]
        
        elements = []
        for sel in selectors:
            try:
                elements.extend(driver.find_elements(By.CSS_SELECTOR, sel))
            except:
                pass
        
        seen = set()
        for elem in elements:
            try:
                outer = elem.get_attribute('outerHTML')[:500]
                if outer in seen:
                    continue
                seen.add(outer)
                
                # Extract price
                try:
                    price_el = elem.find_element(By.CSS_SELECTOR, 'div.c-gray-extra-dark span')
                    price_text = price_el.text.strip()
                except:
                    price_text = elem.text
                
                match = re.search(r'([^\d\s]*?)\s*([\d,]+(?:\.\d+)?)', price_text)
                if match:
                    price = float(match.group(2).replace(',', ''))
                    
                    # Get nights
                    try:
                        nights_el = elem.find_element(By.CSS_SELECTOR, 'div.c-gray-extra-dark div')
                        nights_text = nights_el.text.strip()
                        nights_match = re.search(r'(\d+)\s*night', nights_text, re.IGNORECASE)
                        nights = int(nights_match.group(1)) if nights_match else 1
                    except:
                        nights = 1
                    
                    per_night = price / nights if nights > 0 else price
                    all_prices.append(per_night)
            except Exception:
                continue
        
        if all_prices:
            avg = mean(all_prices)
            add_result(search_id, {
                'website': 'HomeToGo',
                'location': location,
                'checkin': checkin,
                'checkout': checkout,
                'avgPerNight': f'${avg:.2f}',
                'count': len(all_prices)
            })
        else:
            add_error(search_id, 'HomeToGo: No prices found')
    except Exception as e:
        add_error(search_id, f'HomeToGo: {str(e)}')
        print("[HomeToGo] Exception:", traceback.format_exc())
    finally:
        increment_completed(search_id)
        safe_quit(driver)

# ============= HTML TEMPLATE (unchanged) =============
HTML_TEMPLATE = '''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Vacation Rental Price Comparison</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            min-height: 100vh;
            padding: 20px;
        }
        .container { max-width: 1200px; margin: 0 auto; }
        .header { text-align: center; color: white; margin-bottom: 40px; }
        .header h1 { font-size: 2.5rem; margin-bottom: 10px; }
        .search-card {
            background: white;
            border-radius: 20px;
            padding: 40px;
            box-shadow: 0 20px 60px rgba(0,0,0,0.3);
            margin-bottom: 30px;
        }
        .form-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
            gap: 20px;
            margin-bottom: 30px;
        }
        .form-group { display: flex; flex-direction: column; }
        .form-group label { font-weight: 600; margin-bottom: 8px; color: #333; }
        .form-group input {
            padding: 12px 15px;
            border: 2px solid #e0e0e0;
            border-radius: 10px;
            font-size: 1rem;
        }
        .btn-search {
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            border: none;
            padding: 15px 40px;
            border-radius: 10px;
            font-size: 1.1rem;
            font-weight: 600;
            cursor: pointer;
            width: 100%;
        }
        .btn-search:disabled { opacity: 0.6; cursor: not-allowed; }
        .loading { text-align: center; padding: 40px; display: none; }
        .loading.active { display: block; }
        .spinner {
            border: 4px solid #f3f3f3;
            border-top: 4px solid #667eea;
            border-radius: 50%;
            width: 50px;
            height: 50px;
            animation: spin 1s linear infinite;
            margin: 0 auto 20px;
        }
        @keyframes spin { 100% { transform: rotate(360deg); } }
        .progress-bar {
            background: #f0f0f0;
            border-radius: 10px;
            overflow: hidden;
            margin: 20px 0;
        }
        .progress-fill {
            height: 30px;
            background: linear-gradient(90deg, #667eea, #764ba2);
            transition: width 0.3s;
            display: flex;
            align-items: center;
            justify-content: center;
            color: white;
            font-weight: 600;
        }
        .results-card {
            background: white;
            border-radius: 20px;
            padding: 40px;
            box-shadow: 0 20px 60px rgba(0,0,0,0.3);
            display: none;
        }
        .results-card.active { display: block; }
        table { width: 100%; border-collapse: collapse; margin-top: 20px; }
        thead { background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); }
        thead th {
            color: white;
            padding: 15px;
            text-align: left;
            font-weight: 600;
        }
        tbody tr { background: white; }
        tbody tr:nth-child(even) { background: #f8f9fa; }
        tbody td { padding: 15px; border-bottom: 1px solid #e0e0e0; }
        .website-badge {
            padding: 5px 12px;
            border-radius: 20px;
            font-size: 0.85rem;
            font-weight: 600;
            color: white;
        }
        .badge-airbnb { background: #FF5A5F; }
        .badge-bookingcom { background: #003580; }
        .badge-vrbo { background: #0077CC; }
        .badge-stayz { background: #00A699; }
        .badge-hometogo { background: #F27A1A; }
        .price { font-weight: 700; color: #667eea; font-size: 1.1rem; }
        .error-box {
            background: #ffebee;
            border-left: 4px solid #f44336;
            padding: 15px;
            margin: 20px 0;
            border-radius: 5px;
            display: none;
        }
        .error-box.active { display: block; }
        .error-box h3 { color: #c62828; margin-bottom: 10px; }
        .error-item { color: #d32f2f; margin: 5px 0; }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>Vacation Rental Price Comparison</h1>
            <p>Scraping 5 platforms with pagination</p>
        </div>
        <div class="search-card">
            <form id="searchForm">
                <div class="form-grid">
                    <div class="form-group">
                        <label>Location</label>
                        <input type="text" id="location" value="Miami, Florida" required>
                    </div>
                    <div class="form-group">
                        <label>Guests</label>
                        <input type="number" id="guests" value="2" min="1" required>
                    </div>
                    <div class="form-group">
                        <label>Check-in</label>
                        <input type="date" id="checkin" required>
                    </div>
                    <div class="form-group">
                        <label>Check-out</label>
                        <input type="date" id="checkout" required>
                    </div>
                </div>
                <button type="submit" class="btn-search">Search All 5 Platforms</button>
            </form>
            <div class="loading" id="loading">
                <div class="spinner"></div>
                <p id="loadingText">Starting search...</p>
                <div class="progress-bar">
                    <div class="progress-fill" id="progressBar" style="width: 0%">0%</div>
                </div>
            </div>
        </div>
        <div class="results-card" id="resultsCard">
            <h2>Search Results</h2>
            <p id="resultsInfo"></p>
            
            <div class="error-box" id="errorBox">
                <h3>Errors Encountered:</h3>
                <div id="errorList"></div>
            </div>
            
            <table>
                <thead>
                    <tr>
                        <th>Website</th>
                        <th>Location</th>
                        <th>Check-in</th>
                        <th>Check-out</th>
                        <th>Avg/Night</th>
                        <th>Listings</th>
                    </tr>
                </thead>
                <tbody id="resultsBody"></tbody>
            </table>
        </div>
    </div>
    <script>
        const tomorrow = new Date();
        tomorrow.setDate(tomorrow.getDate() + 7);
        const weekLater = new Date();
        weekLater.setDate(weekLater.getDate() + 14);
        
        document.getElementById('checkin').valueAsDate = tomorrow;
        document.getElementById('checkout').valueAsDate = weekLater;
        
        document.getElementById('searchForm').addEventListener('submit', async function(e) {
            e.preventDefault();
            const location = document.getElementById('location').value;
            const guests = document.getElementById('guests').value;
            const checkin = document.getElementById('checkin').value;
            const checkout = document.getElementById('checkout').value;
            
            document.getElementById('loading').classList.add('active');
            document.getElementById('resultsCard').classList.remove('active');
            document.querySelector('.btn-search').disabled = true;
            
            try {
                const response = await fetch('/api/search', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ location, guests, checkin, checkout })
                });
                const data = await response.json();
                const searchId = data.search_id;
                pollResults(searchId);
            } catch (error) {
                alert('Failed to start search: ' + error.message);
                document.getElementById('loading').classList.remove('active');
                document.querySelector('.btn-search').disabled = false;
            }
        });
        
        async function pollResults(searchId) {
            const interval = setInterval(async () => {
                try {
                    const response = await fetch(`/api/results/${searchId}`);
                    const data = await response.json();
                    
                    const progressBar = document.getElementById('progressBar');
                    progressBar.style.width = data.progress + '%';
                    progressBar.textContent = data.progress + '%';
                    document.getElementById('loadingText').textContent = data.status;
                    
                    if (data.complete) {
                        clearInterval(interval);
                        displayResults(data.results, data.errors);
                    }
                } catch (error) {
                    clearInterval(interval);
                    alert('Error: ' + error.message);
                }
            }, 2000);
        }
        
        function displayResults(results, errors) {
            const tbody = document.getElementById('resultsBody');
            tbody.innerHTML = '';
            
            results.forEach(result => {
                const row = tbody.insertRow();
                const badge = result.website.toLowerCase().replace('.', '').replace(' ', '');
                row.innerHTML = `
                    <td><span class="website-badge badge-${badge}">${result.website}</span></td>
                    <td>${result.location}</td>
                    <td>${result.checkin}</td>
                    <td>${result.checkout}</td>
                    <td><span class="price">${result.avgPerNight}</span></td>
                    <td>${result.count}</td>
                `;
            });
            
            if (errors && errors.length > 0) {
                const errorBox = document.getElementById('errorBox');
                const errorList = document.getElementById('errorList');
                errorList.innerHTML = errors.map(e => `<div class="error-item">${e}</div>`).join('');
                errorBox.classList.add('active');
            }
            
            document.getElementById('resultsInfo').textContent = 
                `Found ${results.length} results across 5 platforms`;
            
            document.getElementById('loading').classList.remove('active');
            document.getElementById('resultsCard').classList.add('active');
            document.querySelector('.btn-search').disabled = false;
        }
    </script>
</body>
</html>
'''

@app.route('/')
def index():
    return render_template_string(HTML_TEMPLATE)

@app.route('/api/search', methods=['POST'])
def start_search():
    data = request.json
    location = data.get('location')
    guests = int(data.get('guests', 2))
    checkin = data.get('checkin')
    checkout = data.get('checkout')
    
    search_id = f"{int(time.time())}_{abs(hash(location))}"
    
    with search_lock:
        search_results[search_id] = {
            'results': [],
            'errors': [],
            'completed': 0,
            'total': 5,
            'status': 'Starting...'
        }
    
    threads = [
        threading.Thread(target=scrape_airbnb, args=(location, checkin, checkout, guests, search_id)),
        threading.Thread(target=scrape_booking, args=(location, checkin, checkout, guests, search_id)),
        threading.Thread(target=scrape_vrbo, args=(location, checkin, checkout, guests, search_id)),
        threading.Thread(target=scrape_stayz, args=(location, checkin, checkout, guests, search_id)),
        threading.Thread(target=scrape_hometogo, args=(location, checkin, checkout, guests, search_id))
    ]
    
    for t in threads:
        t.daemon = True
        t.start()
    
    return jsonify({'search_id': search_id})

@app.route('/api/results/<search_id>')
def get_results(search_id):
    with search_lock:
        if search_id not in search_results:
            return jsonify({'error': 'Invalid search ID'}), 404
        data = search_results[search_id].copy()
    
    progress = int((data['completed'] / data['total']) * 100)
    
    return jsonify({
        'complete': data['completed'] == data['total'],
        'progress': progress,
        'status': data['status'],
        'results': data['results'],
        'errors': data['errors']
    })
if __name__ == '__main__':
    print("\n" + "="*60)
    print("Vacation Rental Scraper Server")
    print("="*60)
    print("Starting on: http://0.0.0.0:5000")
    print("Local access: http://127.0.0.1:5000")
    print("\nNote: Auto-reload disabled to preserve search results")
    print("="*60 + "\n")
    
    app.run(debug=False, host='0.0.0.0', port=5000, threaded=True, use_reloader=False)