#!/usr/bin/env python3
"""
UB Free Food Event Scraper & Calendar Generator
=================================================
Scrapes free food events from UB's CampusLabs Engage page using Selenium,
filters for North Campus events, picks the best one, and generates
an .ics calendar file you can import into Google Calendar, Apple Calendar, etc.

Usage:
    python ub_free_food_scraper.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from dateutil import parser as dateutil_parser
from icalendar import Alarm, Calendar, Event, vText
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

# ─── Configuration ────────────────────────────────────────────────────────────

EVENTS_URL = "http://buffalo.campuslabs.com/engage/events?perks=FreeFood"
API_BASE = "https://buffalo.campuslabs.com/engage/api/discovery/event/search"
OUTPUT_DIR = Path(__file__).parent / "output"
ICS_FILENAME = "ub_free_food_event.ics"

# North Campus building codes and keywords (case-insensitive matching)
NORTH_CAMPUS_KEYWORDS = [
    # Major buildings
    "student union", "su ", "su-", "capen", "clemens", "baldy", "knox",
    "nsc", "norton", "o'brian", "obrian", "park hall", "fronczak",
    "hochstetter", "cooke", "talbert", "jarvis", "bonner", "bell hall",
    "davis hall", "furnas", "ketter", "jarvis", "slee", "baird",
    "crosby", "squire", "lockwood", "putnam", "alumni arena",
    "clark hall", "natural sciences", "math building",
    # Residence halls (North)
    "ellicott", "governors", "richmond", "spaulding", "wilkeson",
    "porter", "red jacket", "fargo", "filmore",
    "flint village", "hadley village", "creekside",
    # General identifiers
    "north campus", "north", "amherst",
    # Commons / Centers
    "commons", "one world cafe", "sizzles", "pistachios", "tikka table",
    "crossroads", "hubies", "munchies", "perks", "jamba",
    "center for the arts", "cfa", "mainstage",
    # Athletics
    "ub stadium", "university stadium", "alumni arena", "clark hall",
    # Misc
    "the courthouse",  # Located in O'Brian Hall (North Campus)
    "silverman library", "lockwood library",
]

# South Campus keywords — used to exclude
SOUTH_CAMPUS_KEYWORDS = [
    "south campus", "main street", "grover cleveland",
    "farber", "biomedical", "jacobs school of medicine",
    "downtown", "ub downtown", "77 goodell",
    "hayes hall", "wende hall", "abbott hall", "townsend hall",
    "kapoor hall", "michael hall",
]


# ─── Helpers ──────────────────────────────────────────────────────────────────

class Colors:
    """ANSI color codes for terminal output."""
    HEADER = "\033[95m"
    BLUE = "\033[94m"
    CYAN = "\033[96m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    RED = "\033[91m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    END = "\033[0m"


def print_banner():
    banner = f"""
{Colors.CYAN}{Colors.BOLD}
╔══════════════════════════════════════════════════════════════╗
║          🍕  UB Free Food Event Scraper  🌮                   ║
║          ──────────────────────────────────                  ║
║   Finds the best free food event on North Campus             ║
║   and adds it to your calendar!                              ║
╚══════════════════════════════════════════════════════════════╝
{Colors.END}"""
    print(banner)


def log(icon: str, msg: str, color: str = Colors.END):
    print(f"  {color}{icon}  {msg}{Colors.END}")


def is_north_campus(location: str) -> bool:
    """Check if a location string refers to North Campus."""
    if not location:
        return False
    location_lower = location.lower().strip()

    # Explicitly exclude South Campus locations
    for keyword in SOUTH_CAMPUS_KEYWORDS:
        if keyword in location_lower:
            return False

    # Check for North Campus indicators
    for keyword in NORTH_CAMPUS_KEYWORDS:
        if keyword in location_lower:
            return True

    # If location is a short building code (e.g., "120 Capen"), check substrings
    # Many North Campus events just list room numbers like "SU 340"
    return False


def score_event(event: dict) -> float:
    """
    Score an event to rank 'best' events higher.
    Higher score = better event.

    Factors:
      - Sooner events score higher (urgent free food!)
      - Events with clear location info score higher
      - Events with descriptions mentioning food variety score higher
    """
    score = 0.0

    # 1. Time proximity — sooner is better
    starts_on = event.get("startsOn", "")
    if starts_on:
        try:
            event_time = dateutil_parser.parse(starts_on)
            now = datetime.now(timezone.utc)
            hours_until = (event_time - now).total_seconds() / 3600
            if hours_until > 0:
                # Events happening within 24h get highest score
                score += max(0, 100 - hours_until)
            else:
                # Already started but not ended yet — decent score
                score += 50
        except (ValueError, TypeError):
            pass

    # 2. Location specificity  
    location = event.get("location", "")
    if location and len(location.strip()) > 3:
        score += 15  # Has a real location

    # 3. Description quality — more description = likely more legit event
    description = event.get("description", "")
    if description:
        desc_lower = description.lower()
        food_words = ["pizza", "food", "lunch", "dinner", "breakfast",
                      "snacks", "refreshments", "catering", "meal",
                      "chicken", "burger", "taco", "sandwich", "buffet",
                      "wings", "subs", "cookies", "drinks", "beverages"]
        food_count = sum(1 for w in food_words if w in desc_lower)
        score += food_count * 5

    # 4. Organization name present = more trustworthy
    if event.get("organizationName"):
        score += 10

    return score


# ─── Core Scraper ─────────────────────────────────────────────────────────────

def setup_driver() -> webdriver.Chrome:
    """Set up a headless Chrome Selenium driver."""
    log("🔧", "Setting up headless Chrome driver...", Colors.YELLOW)

    chrome_options = Options()
    chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument(
        "--user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
    # Suppress logging noise
    chrome_options.add_argument("--log-level=3")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-logging"])

    service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=chrome_options)
    return driver


def scrape_events(driver: webdriver.Chrome) -> List[Dict]:
    """
    Navigate to UB events page and scrape free food events.
    Uses Selenium to render the React SPA and then extracts data from the DOM,
    falling back to the internal API if DOM scraping yields no results.
    """
    log("🌐", f"Navigating to: {EVENTS_URL}", Colors.BLUE)
    driver.get(EVENTS_URL)

    # Wait for the React app to load event cards
    log("⏳", "Waiting for events to load...", Colors.DIM)
    try:
        WebDriverWait(driver, 20).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "a[href*='/engage/event/']"))
        )
        time.sleep(2)  # Extra wait for all cards to render
    except Exception:
        log("⚠️", "Timeout waiting for event cards — trying API fallback", Colors.YELLOW)

    # ── Strategy 1: DOM Scraping ──────────────────────────────────────────
    events = []
    event_cards = driver.find_elements(By.CSS_SELECTOR, "a[href*='/engage/event/']")
    log("📋", f"Found {len(event_cards)} event card(s) in the DOM", Colors.GREEN)

    for card in event_cards:
        try:
            event_data = {}

            # Title (h3 inside the card)
            try:
                title_el = card.find_element(By.TAG_NAME, "h3")
                event_data["name"] = title_el.text.strip()
            except Exception:
                event_data["name"] = "Unknown Event"

            # URL
            event_data["url"] = card.get_attribute("href") or ""

            # Date and location from divs inside the card body
            divs = card.find_elements(By.TAG_NAME, "div")
            text_divs = [d.text.strip() for d in divs if d.text.strip()]
            # Filter out the title text
            text_divs = [t for t in text_divs if t != event_data["name"]]

            if len(text_divs) >= 1:
                event_data["dateText"] = text_divs[0]  # Usually the date string
            if len(text_divs) >= 2:
                event_data["location"] = text_divs[1]  # Usually the location

            # Try to get organization from a span
            try:
                spans = card.find_elements(By.TAG_NAME, "span")
                for span in spans:
                    span_text = span.text.strip()
                    if span_text and span_text != event_data.get("name"):
                        event_data["organizationName"] = span_text
                        break
            except Exception:
                pass

            if event_data.get("name") and event_data["name"] != "Unknown Event":
                events.append(event_data)

        except Exception as e:
            log("⚠️", f"Error parsing a card: {e}", Colors.RED)

    # ── Strategy 2: API Fallback ──────────────────────────────────────────
    if not events:
        log("🔄", "DOM scraping found no events — trying API fallback...", Colors.YELLOW)
        events = scrape_via_api(driver)

    # ── Strategy 3: Scrape detail pages for richer data ───────────────────
    if events:
        log("🔍", "Enriching events with detail page data...", Colors.CYAN)
        events = enrich_events(driver, events)

    return events


def scrape_via_api(driver: webdriver.Chrome) -> List[Dict]:
    """
    Directly hit the CampusLabs API to retrieve events in JSON format.
    This is more reliable than DOM scraping.
    """
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    api_url = (
        f"{API_BASE}?"
        f"benefitNames[0]=FreeFood&"
        f"endsAfter={now_iso}&"
        f"orderByField=endsOn&"
        f"orderByDirection=ascending&"
        f"status=Approved&"
        f"take=50&"
        f"query="
    )

    log("🔗", f"Querying API: {api_url[:80]}...", Colors.BLUE)

    script = f"""
    const response = await fetch("{api_url}");
    const data = await response.json();
    return JSON.stringify(data);
    """
    try:
        result = driver.execute_script(f"return (async () => {{ {script} }})()")
        data = json.loads(result)
        items = data.get("value", data) if isinstance(data, dict) else data
        if isinstance(items, list):
            log("✅", f"API returned {len(items)} event(s)", Colors.GREEN)
            return items
        else:
            log("⚠️", f"Unexpected API response format", Colors.YELLOW)
            return []
    except Exception as e:
        log("❌", f"API fallback failed: {e}", Colors.RED)
        return []


def enrich_events(driver: webdriver.Chrome, events: List[Dict]) -> List[Dict]:
    """
    Visit each event's detail page to extract richer information
    like full description, exact location, and precise times.
    """
    enriched = []
    for i, event in enumerate(events[:15]):  # Limit to first 15 to avoid slowness
        url = event.get("url", "")
        if not url:
            enriched.append(event)
            continue

        # Ensure full URL
        if url.startswith("/"):
            url = f"https://buffalo.campuslabs.com{url}"

        try:
            driver.get(url)
            time.sleep(2)

            # Extract description
            try:
                desc_el = driver.find_element(By.CSS_SELECTOR, "div[class*='description'], div.ql-editor, div[data-testid='description']")
                event["description"] = desc_el.text.strip()
            except Exception:
                # Try alternative: look for description header then next sibling
                try:
                    all_text = driver.find_element(By.TAG_NAME, "body").text
                    if "Description" in all_text:
                        # Rough extraction
                        desc_start = all_text.find("Description")
                        desc_chunk = all_text[desc_start + len("Description"):desc_start + 500].strip()
                        event["description"] = desc_chunk
                except Exception:
                    pass

            # Extract location from detail page (more precise)
            try:
                body_text = driver.find_element(By.TAG_NAME, "body").text
                if "Location" in body_text:
                    loc_start = body_text.find("Location")
                    loc_chunk = body_text[loc_start + len("Location"):loc_start + 100].strip()
                    # Get first line as location
                    loc_line = loc_chunk.split("\n")[0].strip()
                    if loc_line:
                        event["location"] = loc_line
            except Exception:
                pass

            # Extract precise date/time from the detail page
            try:
                body_text = driver.find_element(By.TAG_NAME, "body").text
                lines = body_text.split("\n")
                for line in lines:
                    line = line.strip()
                    # Look for date patterns like "February 24, 2026 12:00PM"
                    if any(month in line for month in
                           ["January", "February", "March", "April", "May", "June",
                            "July", "August", "September", "October", "November", "December"]):
                        if any(c.isdigit() for c in line) and ("AM" in line.upper() or "PM" in line.upper()):
                            event["startsOn"] = line
                            break
            except Exception:
                pass

            enriched.append(event)
            log("  📄", f"  [{i+1}] {event.get('name', 'Unknown')[:50]}", Colors.DIM)

        except Exception as e:
            log("⚠️", f"Error enriching event: {e}", Colors.RED)
            enriched.append(event)

    return enriched


# ─── Event Selection ──────────────────────────────────────────────────────────

def filter_and_rank_events(events: List[Dict]) -> List[Dict]:
    """
    Filter events to North Campus only, then rank them by score.
    Returns the sorted list (best first).
    """
    log("🗺️", "Filtering for North Campus events...", Colors.CYAN)

    north_campus_events = []
    south_or_unknown = []

    for event in events:
        location = event.get("location", "")
        if is_north_campus(location):
            north_campus_events.append(event)
        else:
            south_or_unknown.append(event)

    log("📍", f"North Campus events: {len(north_campus_events)}", Colors.GREEN)
    log("📍", f"Other/unknown location events: {len(south_or_unknown)}", Colors.DIM)

    # If no strict North Campus events, include unknowns (might be North Campus)
    candidate_events = north_campus_events if north_campus_events else events

    # Score and rank
    scored = [(score_event(e), e) for e in candidate_events]
    scored.sort(key=lambda x: x[0], reverse=True)

    return [e for _, e in scored]


def pick_best_event(events: List[Dict]) -> Optional[Dict]:
    """Pick the single best event from the ranked list."""
    ranked = filter_and_rank_events(events)
    if not ranked:
        return None

    best = ranked[0]

    log("🏆", f"Best event selected: {best.get('name', 'Unknown')}", Colors.GREEN + Colors.BOLD)
    log("📍", f"Location: {best.get('location', 'N/A')}", Colors.CYAN)
    log("📅", f"Date: {best.get('dateText', best.get('startsOn', 'N/A'))}", Colors.CYAN)
    if best.get("organizationName"):
        log("🏢", f"Org: {best['organizationName']}", Colors.CYAN)

    # Print runner-ups
    if len(ranked) > 1:
        print(f"\n  {Colors.DIM}── Runner-ups ──{Colors.END}")
        for i, ev in enumerate(ranked[1:5], 2):
            print(f"  {Colors.DIM}  #{i}: {ev.get('name', 'Unknown')[:50]}  |  "
                  f"{ev.get('location', 'N/A')}  |  "
                  f"{ev.get('dateText', ev.get('startsOn', 'N/A'))}{Colors.END}")

    return best


# ─── Calendar Generation ─────────────────────────────────────────────────────

def create_ics_file(event: dict) -> Path:
    """
    Generate an .ics calendar file for the given event.
    Can be imported into Google Calendar, Apple Calendar, Outlook, etc.
    """
    cal = Calendar()
    cal.add("prodid", "-//UB Free Food Scraper//EN")
    cal.add("version", "2.0")
    cal.add("calscale", "GREGORIAN")
    cal.add("method", "PUBLISH")

    ical_event = Event()

    # Summary / Title
    title = event.get("name", "UB Free Food Event")
    ical_event.add("summary", f"🍕 {title}")

    # Start time
    date_str = event.get("startsOn", event.get("dateText", ""))
    start_dt = None
    if date_str:
        try:
            start_dt = dateutil_parser.parse(date_str, fuzzy=True)
        except (ValueError, TypeError):
            log("⚠️", f"Could not parse date: {date_str}", Colors.YELLOW)
            start_dt = None

    if start_dt:
        ical_event.add("dtstart", start_dt)
        # Default 1.5 hour duration for the event
        ends_on = event.get("endsOn", "")
        if ends_on:
            try:
                end_dt = dateutil_parser.parse(ends_on, fuzzy=True)
                ical_event.add("dtend", end_dt)
            except (ValueError, TypeError):
                ical_event.add("dtend", start_dt + timedelta(hours=1, minutes=30))
        else:
            ical_event.add("dtend", start_dt + timedelta(hours=1, minutes=30))
    else:
        # Fallback: set it to today
        ical_event.add("dtstart", datetime.now())
        ical_event.add("dtend", datetime.now() + timedelta(hours=1, minutes=30))
        log("⚠️", "Could not parse event time — defaulting to now", Colors.YELLOW)

    # Location
    location = event.get("location", "University at Buffalo - North Campus")
    ical_event["location"] = vText(location)

    # Description
    desc_parts = []
    if event.get("description"):
        desc_parts.append(event["description"][:500])
    if event.get("organizationName"):
        desc_parts.append(f"\nOrganized by: {event['organizationName']}")
    if event.get("url"):
        url = event["url"]
        if url.startswith("/"):
            url = f"https://buffalo.campuslabs.com{url}"
        desc_parts.append(f"\nDetails: {url}")
    desc_parts.append("\n🍕 This event has FREE FOOD!")
    desc_parts.append("Generated by UB Free Food Scraper")
    ical_event.add("description", "\n".join(desc_parts))

    # UID
    event_id = event.get("url", "").split("/")[-1] if event.get("url") else "unknown"
    ical_event.add("uid", f"ub-freefood-{event_id}@buffalo.edu")

    # Alarm (reminder 30 min before)
    alarm = Alarm()
    alarm.add("action", "DISPLAY")
    alarm.add("description", f"🍕 Free food in 30 min: {title}")
    alarm.add("trigger", timedelta(minutes=-30))
    ical_event.add_component(alarm)

    cal.add_component(ical_event)

    # Write to file
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ics_path = OUTPUT_DIR / ICS_FILENAME
    with open(ics_path, "wb") as f:
        f.write(cal.to_ical())

    return ics_path


def add_to_apple_calendar(event: dict, ics_path: Path) -> bool:
    """
    Directly add the event to Apple Calendar using AppleScript.
    Returns True if successful, False otherwise.
    """
    log("🍎", "Adding event to Apple Calendar...", Colors.CYAN + Colors.BOLD)

    # Parse dates
    date_str = event.get("startsOn", event.get("dateText", ""))
    start_dt = None
    end_dt = None
    if date_str:
        try:
            start_dt = dateutil_parser.parse(date_str, fuzzy=True)
        except (ValueError, TypeError):
            start_dt = None

    if not start_dt:
        start_dt = datetime.now()

    ends_on = event.get("endsOn", "")
    if ends_on:
        try:
            end_dt = dateutil_parser.parse(ends_on, fuzzy=True)
        except (ValueError, TypeError):
            end_dt = start_dt + timedelta(hours=1, minutes=30)
    else:
        end_dt = start_dt + timedelta(hours=1, minutes=30)

    # Format dates for AppleScript: "February 25, 2026 2:00:00 PM"
    start_str = start_dt.strftime("%B %d, %Y %I:%M:%S %p")
    end_str = end_dt.strftime("%B %d, %Y %I:%M:%S %p")

    title = event.get("name", "UB Free Food Event")
    location = event.get("location", "University at Buffalo - North Campus")

    # Build description
    desc_parts = []
    if event.get("description"):
        # Take first 200 chars of description to keep it concise
        clean_desc = event["description"][:200].replace('"', "'").replace('\\', '').replace('\n', ' ')
        desc_parts.append(clean_desc)
    if event.get("organizationName"):
        desc_parts.append(f"Organized by: {event['organizationName']}")
    if event.get("url"):
        url = event["url"]
        if url.startswith("/"):
            url = f"https://buffalo.campuslabs.com{url}"
        desc_parts.append(f"Details: {url}")
    desc_parts.append("FREE FOOD! - Added by UB Free Food Scraper")
    description = " | ".join(desc_parts).replace('"', "'")

    # Escape for AppleScript
    title_safe = title.replace('"', "'")
    location_safe = location.replace('"', "'")

    applescript = f'''
    tell application "Calendar"
        tell calendar "Home"
            set newEvent to make new event with properties {{\
                summary:"{title_safe}", \
                start date:date "{start_str}", \
                end date:date "{end_str}", \
                location:"{location_safe}", \
                description:"{description}"\
            }}
            -- Add 30 minute reminder
            tell newEvent
                make new display alarm at end of display alarms with properties {{trigger interval:-30}}
            end tell
        end tell
    end tell
    '''

    try:
        result = subprocess.run(
            ["osascript", "-e", applescript],
            capture_output=True, text=True, timeout=15
        )
        if result.returncode == 0:
            log("✅", "Event added to Apple Calendar (Home)!", Colors.GREEN + Colors.BOLD)
            log("📅", f"  {title_safe}", Colors.GREEN)
            log("📍", f"  {location_safe}", Colors.GREEN)
            log("🕐", f"  {start_str} → {end_str}", Colors.GREEN)
            log("🔔", "  30-minute reminder set!", Colors.GREEN)
            return True
        else:
            log("⚠️", f"AppleScript error: {result.stderr.strip()}", Colors.YELLOW)
            return False
    except subprocess.TimeoutExpired:
        log("⚠️", "AppleScript timed out", Colors.YELLOW)
        return False
    except FileNotFoundError:
        log("⚠️", "osascript not found — not on macOS?", Colors.YELLOW)
        return False
    except Exception as e:
        log("⚠️", f"Could not add to Apple Calendar: {e}", Colors.YELLOW)
        return False


def open_ics_file(ics_path: Path) -> bool:
    """
    Open the .ics file with the system default handler.
    On macOS this opens Apple Calendar's import dialog.
    """
    try:
        subprocess.run(["open", str(ics_path)], check=True, timeout=10)
        log("✅", "Opened .ics file — Apple Calendar should prompt to add it!", Colors.GREEN)
        return True
    except Exception as e:
        log("⚠️", f"Could not open .ics file: {e}", Colors.YELLOW)
        return False


# ─── Pretty Print Results ────────────────────────────────────────────────────

def print_all_events(events: List[Dict]):
    """Print a nice summary table of all scraped events."""
    print(f"\n  {Colors.BOLD}{Colors.CYAN}{'─' * 60}{Colors.END}")
    print(f"  {Colors.BOLD}{Colors.CYAN}  All Scraped Free Food Events ({len(events)} total){Colors.END}")
    print(f"  {Colors.BOLD}{Colors.CYAN}{'─' * 60}{Colors.END}")

    for i, event in enumerate(events, 1):
        name = event.get("name", "Unknown")[:45]
        loc = event.get("location", "N/A")[:25]
        date = event.get("dateText", event.get("startsOn", "N/A"))[:30]
        nc = "✅ North" if is_north_campus(event.get("location", "")) else "❓ Other"

        print(f"\n  {Colors.BOLD}  #{i}{Colors.END} {Colors.GREEN}{name}{Colors.END}")
        print(f"       📍 {loc}  ({nc})")
        print(f"       📅 {date}")
        if event.get("organizationName"):
            print(f"       🏢 {event['organizationName'][:40]}")

    print(f"\n  {Colors.CYAN}{'─' * 60}{Colors.END}\n")


# ─── Main Entry Point ────────────────────────────────────────────────────────

def main():
    print_banner()

    driver = None
    try:
        # Step 1: Set up Selenium
        driver = setup_driver()
        log("✅", "Chrome driver ready!\n", Colors.GREEN)

        # Step 2: Scrape events
        log("📡", "Scraping UB free food events...", Colors.BLUE + Colors.BOLD)
        events = scrape_events(driver)

        if not events:
            log("😢", "No free food events found. Check back later!", Colors.RED)
            return

        # Step 3: Display all events
        print_all_events(events)

        # Step 4: Pick the best North Campus event
        print(f"  {Colors.BOLD}{Colors.YELLOW}🎯 Selecting the best North Campus event...{Colors.END}\n")
        best_event = pick_best_event(events)

        if not best_event:
            log("😢", "No suitable North Campus events found.", Colors.RED)
            return

        # Step 5: Generate calendar file
        print(f"\n  {Colors.BOLD}{Colors.YELLOW}📅 Generating calendar file...{Colors.END}\n")
        ics_path = create_ics_file(best_event)
        log("✅", f"Calendar file saved to: {ics_path}", Colors.GREEN + Colors.BOLD)

        # Step 6: Add to Apple Calendar directly
        print(f"\n  {Colors.BOLD}{Colors.YELLOW}🍎 Adding to Apple Calendar...{Colors.END}\n")
        added = add_to_apple_calendar(best_event, ics_path)

        if not added:
            # Fallback: open the .ics file so macOS Calendar prompts import
            log("🔄", "Falling back to opening .ics file...", Colors.YELLOW)
            open_ics_file(ics_path)

        # Print the file path prominently
        print(f"\n  {Colors.BOLD}{Colors.GREEN}{'━' * 60}{Colors.END}")
        print(f"  {Colors.BOLD}{Colors.GREEN}  📁 .ics backup: {ics_path.resolve()}{Colors.END}")
        print(f"  {Colors.BOLD}{Colors.GREEN}{'━' * 60}{Colors.END}")

        print(f"\n  {Colors.DIM}The .ics file is also saved if you want to import to Google Calendar.{Colors.END}")
        print(f"  {Colors.DIM}Google Calendar: Settings → Import & Export → Import .ics file{Colors.END}\n")

    except KeyboardInterrupt:
        log("⚠️", "Interrupted by user.", Colors.YELLOW)
    except Exception as e:
        log("❌", f"Fatal error: {e}", Colors.RED)
        import traceback
        traceback.print_exc()
    finally:
        if driver:
            driver.quit()
            log("🔒", "Browser closed.", Colors.DIM)


if __name__ == "__main__":
    main()
