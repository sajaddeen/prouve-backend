import os
import time
import hashlib
import requests
import sqlite3
from datetime import datetime
from typing import Optional, Dict
from urllib.parse import quote_plus, urlparse

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Selenium Imports
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import TimeoutException, WebDriverException

# --- CONFIGURATION ---
ASSETS_DIR = "assets"
DATABASE = "HouseImages.db"
os.makedirs(ASSETS_DIR, exist_ok=True)

# Initialize FastAPI
app = FastAPI(
    title="House Image Scraper API",
    description="Finds front-of-house images via Redfin, Zillow, or Google.",
    version="1.0.0"
)

# Allow CORS (in case you add a frontend later)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount the assets folder so clients can view saved images via URL
app.mount("/assets", StaticFiles(directory=ASSETS_DIR), name="assets")

# --- HTTP SESSION SETUP ---
session = requests.Session()
retry = Retry(total=3, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504])
adapter = HTTPAdapter(max_retries=retry)
session.mount("http://", adapter)
session.mount("https://", adapter)

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
}

# --- UTILITY FUNCTIONS ---

def create_selenium_driver() -> webdriver.Chrome:
    """Creates a headless Chrome driver optimized for Railway."""
    chrome_options = Options()
    
    # Anti-Detection
    chrome_options.add_argument('--disable-blink-features=AutomationControlled')
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation"])
    chrome_options.add_experimental_option('useAutomationExtension', False)
    
    # Headless & Stability
    chrome_options.add_argument('--headless=new')
    chrome_options.add_argument('--no-sandbox')
    chrome_options.add_argument('--disable-dev-shm-usage')
    chrome_options.add_argument('--disable-gpu')
    chrome_options.add_argument('--window-size=1920,1080')
    chrome_options.add_argument('--log-level=3') # Quiet logs
    chrome_options.page_load_strategy = 'eager'  # Don't wait for full load

    chrome_options.add_argument(f'user-agent={DEFAULT_HEADERS["User-Agent"]}')
    
    try:
        driver = webdriver.Chrome(options=chrome_options)
        driver.set_page_load_timeout(30)
        return driver
    except WebDriverException as e:
        print(f"Driver Init Error: {e}")
        raise

def is_invalid_image(url: str) -> bool:
    """Filters out logos, icons, and non-http links."""
    if not url or not url.startswith("http"): return True
    bad_keywords = ['logo', 'icon', 'brand', 'svg', 'avatar', 'profile', 'marker', 'maps']
    return any(k in url.lower() for k in bad_keywords)

def download_image(image_url: str, address: str) -> Optional[str]:
    """Downloads image to /assets and returns the relative filename."""
    if is_invalid_image(image_url): return None
    
    try:
        response = session.get(image_url, timeout=20, headers=DEFAULT_HEADERS)
        if response.status_code != 200: return None
        
        # Create safe filename
        ext = os.path.splitext(urlparse(image_url).path)[1] or '.jpg'
        if len(ext) > 5 or '?' in ext: ext = '.jpg'
        
        address_hash = hashlib.md5(address.encode()).hexdigest()[:10]
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"house_{address_hash}_{timestamp}{ext}"
        filepath = os.path.join(ASSETS_DIR, filename)
        
        with open(filepath, 'wb') as f:
            f.write(response.content)
            
        # Filter tiny images (likely icons)
        if os.path.getsize(filepath) < 5000: 
            os.remove(filepath)
            return None
            
        return filename # Return just the name, not full path
    except Exception as e:
        print(f"Download Error: {e}")
        return None

# --- SCRAPERS ---

def scrape_redfin(driver, address):
    print(f"[Phase 1] Redfin: {address}")
    try:
        # Try direct URL injection first
        encoded = quote_plus(address)
        driver.get(f"https://www.redfin.com/stingray/do/query-location?location={encoded}&v=2")
        time.sleep(3)
        
        # If not redirected to property page, try UI search
        if "/home/" not in driver.current_url:
            driver.get("https://www.redfin.com")
            try:
                # Close potential popups
                driver.execute_script("document.querySelectorAll('button[class*=\"dialog-close\"]').forEach(b => b.click())")
            except: pass

            try:
                sb = WebDriverWait(driver, 5).until(EC.element_to_be_clickable((By.ID, "search-box-input")))
                sb.clear()
                sb.send_keys(address)
                time.sleep(1)
                sb.send_keys("\n") # Hit Enter
                time.sleep(5)
            except TimeoutException:
                print("   Redfin search box not found.")
                return None

        # Extract Image
        soup = BeautifulSoup(driver.page_source, 'html.parser')
        
        # 1. Meta Tag (Best)
        og = soup.find('meta', property='og:image')
        if og and og.get('content') and "redfin" in og['content']:
            return og['content']
            
        # 2. Hero Image (Backup)
        img = soup.select_one('img.hero-image, img[data-rf-test-name="abp-photo"]')
        if img and img.get('src'):
            return img.get('src')
            
    except Exception as e:
        print(f"   Redfin Error: {e}")
    return None

def scrape_zillow(driver, address):
    print(f"[Phase 2] Zillow: {address}")
    try:
        driver.get(f"https://www.zillow.com/homes/{quote_plus(address)}_rb/")
        time.sleep(3)
        
        if "Captcha" in driver.title:
            print("   Zillow Blocked (Captcha)")
            return None
            
        soup = BeautifulSoup(driver.page_source, 'html.parser')
        
        # 1. List Card Image
        img = soup.select_one('article img[src^="http"], li img[src^="http"]')
        if img and img.get('src') and not is_invalid_image(img.get('src')):
            return img.get('src')
            
        # 2. Meta Tag
        og = soup.find('meta', property='og:image')
        if og and og.get('content'):
            return og['content']
            
    except Exception as e:
        print(f"   Zillow Error: {e}")
    return None

def scrape_google(driver, address):
    print(f"[Phase 3] Google Images: {address}")
    try:
        driver.get(f"https://www.google.com/search?q={quote_plus(address + ' residential front view')}&tbm=isch")
        time.sleep(2)
        
        # Try to click first image for high-res
        try:
            thumb = driver.find_element(By.CSS_SELECTOR, "div[data-q] img")
            thumb.click()
            time.sleep(1)
            
            # Look for large images loaded in panel
            candidates = driver.find_elements(By.CSS_SELECTOR, 'img[src^="http"]')
            for img in candidates:
                w = int(img.get_attribute("width") or 0)
                src = img.get_attribute("src")
                if w > 400 and not is_invalid_image(src):
                    return src
        except: pass
        
        # Fallback to thumbnail
        soup = BeautifulSoup(driver.page_source, 'html.parser')
        thumb = soup.select_one("div[data-q] img")
        if thumb and thumb.get('src'):
            return thumb.get('src')
            
    except Exception as e:
        print(f"   Google Error: {e}")
    return None

# --- MAIN ENDPOINT ---

class AddressRequest(BaseModel):
    address: str

@app.post("/scrape")
async def scrape_endpoint(request: AddressRequest):
    if len(request.address) < 5:
        raise HTTPException(400, "Address is too short.")
        
    driver = None
    result = {
        "address": request.address,
        "status": "FAILED",
        "source": None,
        "image_url": None,
        "view_link": None
    }
    
    try:
        driver = create_selenium_driver()
        
        # Run Scrapers in priority order
        url = scrape_redfin(driver, request.address)
        if not url: url = scrape_zillow(driver, request.address)
        if not url: url = scrape_google(driver, request.address)
        
        if url:
            result["image_url"] = url
            
            # Download file
            filename = download_image(url, request.address)
            if filename:
                result["status"] = "SUCCESS"
                # This creates a clickable link for your client
                result["view_link"] = f"/assets/{filename}"
                
                if "redfin" in url: result["source"] = "Redfin"
                elif "zillow" in url: result["source"] = "Zillow"
                else: result["source"] = "Google"
            else:
                 result["status"] = "FOUND_BUT_DOWNLOAD_FAILED"
                 
    except Exception as e:
        print(f"System Error: {e}")
        raise HTTPException(500, str(e))
    finally:
        if driver: driver.quit()
        
    if result["status"] == "FAILED":
        return JSONResponse(status_code=404, content=result)
        
    return result

# --- STARTUP ---
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)