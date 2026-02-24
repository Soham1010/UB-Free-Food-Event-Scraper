#!/usr/bin/env python3
"""
UB Free Food – Mobile Web App
==============================
A Flask web app that scrapes UB free food events and displays them
in a beautiful mobile-friendly interface. Works on iPhone & Android.

Usage:
    python3 app.py
    Then open http://localhost:5050 on your phone (same WiFi network)
"""
from __future__ import annotations

import json
import os
import socket
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Optional

from dateutil import parser as dateutil_parser
from flask import Flask, Response, jsonify, render_template_string
from icalendar import Alarm, Calendar, Event, vText
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

app = Flask(__name__)

# ─── Cache ────────────────────────────────────────────────────────────────────
# Cache events so we don't re-scrape on every request
_cached_events = []
_cache_time = None
CACHE_DURATION = timedelta(minutes=30)

# ─── Config ───────────────────────────────────────────────────────────────────
EVENTS_URL = "http://buffalo.campuslabs.com/engage/events?perks=FreeFood"

NORTH_CAMPUS_KEYWORDS = [
    "student union", "su ", "su-", "capen", "clemens", "baldy", "knox",
    "nsc", "norton", "o'brian", "obrian", "park hall", "fronczak",
    "hochstetter", "cooke", "talbert", "jarvis", "bonner", "bell hall",
    "davis hall", "furnas", "ketter", "slee", "baird",
    "crosby", "squire", "lockwood", "putnam", "alumni arena",
    "clark hall", "natural sciences", "math building",
    "ellicott", "governors", "richmond", "spaulding", "wilkeson",
    "porter", "red jacket", "fargo", "filmore",
    "flint village", "hadley village", "creekside",
    "north campus", "north", "amherst",
    "commons", "one world cafe", "sizzles", "pistachios", "tikka table",
    "crossroads", "hubies", "munchies", "perks", "jamba",
    "center for the arts", "cfa", "mainstage",
    "ub stadium", "university stadium",
    "the courthouse", "silverman library", "lockwood library",
]

SOUTH_CAMPUS_KEYWORDS = [
    "south campus", "main street", "grover cleveland",
    "farber", "biomedical", "jacobs school of medicine",
    "downtown", "ub downtown", "77 goodell",
    "hayes hall", "wende hall", "abbott hall", "townsend hall",
    "kapoor hall", "michael hall",
]


# ─── Scraper Logic ────────────────────────────────────────────────────────────

def is_north_campus(location):
    if not location:
        return False
    loc = location.lower().strip()
    for kw in SOUTH_CAMPUS_KEYWORDS:
        if kw in loc:
            return False
    for kw in NORTH_CAMPUS_KEYWORDS:
        if kw in loc:
            return True
    return False


def score_event(event):
    score = 0.0
    starts_on = event.get("startsOn", "")
    if starts_on:
        try:
            event_time = dateutil_parser.parse(starts_on)
            now = datetime.now(timezone.utc)
            hours_until = (event_time - now).total_seconds() / 3600
            if hours_until > 0:
                score += max(0, 100 - hours_until)
            else:
                score += 50
        except (ValueError, TypeError):
            pass
    location = event.get("location", "")
    if location and len(location.strip()) > 3:
        score += 15
    description = event.get("description", "")
    if description:
        food_words = ["pizza", "food", "lunch", "dinner", "breakfast",
                      "snacks", "refreshments", "catering", "meal",
                      "chicken", "burger", "taco", "sandwich", "buffet",
                      "wings", "subs", "cookies", "drinks", "beverages"]
        score += sum(5 for w in food_words if w in description.lower())
    if event.get("organizationName"):
        score += 10
    return score


def setup_driver():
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
    chrome_options.add_argument("--log-level=3")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-logging"])

    # In Docker/Linux, Chrome is pre-installed — use it directly
    import shutil
    if shutil.which("google-chrome") or shutil.which("google-chrome-stable"):
        chrome_options.binary_location = (
            shutil.which("google-chrome") or shutil.which("google-chrome-stable")
        )
        try:
            return webdriver.Chrome(options=chrome_options)
        except Exception:
            pass

    # Fallback: use webdriver-manager (local dev on macOS)
    service = Service(ChromeDriverManager().install())
    return webdriver.Chrome(service=service, options=chrome_options)


def scrape_events_fresh():
    """Scrape events from UB and return a list of dicts."""
    print("🔧 Setting up Chrome driver...")
    driver = setup_driver()
    print("✅ Driver ready, navigating...")

    try:
        driver.get(EVENTS_URL)
        try:
            WebDriverWait(driver, 20).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, "a[href*='/engage/event/']"))
            )
            time.sleep(2)
        except Exception:
            pass

        events = []
        cards = driver.find_elements(By.CSS_SELECTOR, "a[href*='/engage/event/']")
        print(f"📋 Found {len(cards)} event cards")

        for card in cards:
            try:
                ev = {}
                try:
                    ev["name"] = card.find_element(By.TAG_NAME, "h3").text.strip()
                except Exception:
                    ev["name"] = "Unknown Event"
                ev["url"] = card.get_attribute("href") or ""
                divs = [d.text.strip() for d in card.find_elements(By.TAG_NAME, "div") if d.text.strip()]
                divs = [t for t in divs if t != ev["name"]]
                if divs:
                    ev["dateText"] = divs[0]
                if len(divs) >= 2:
                    ev["location"] = divs[1]
                try:
                    for span in card.find_elements(By.TAG_NAME, "span"):
                        t = span.text.strip()
                        if t and t != ev.get("name"):
                            ev["organizationName"] = t
                            break
                except Exception:
                    pass
                if ev.get("name") and ev["name"] != "Unknown Event":
                    events.append(ev)
            except Exception:
                pass

        # Enrich with detail pages
        print("🔍 Enriching events with details...")
        for i, ev in enumerate(events[:15]):
            url = ev.get("url", "")
            if not url:
                continue
            if url.startswith("/"):
                url = f"https://buffalo.campuslabs.com{url}"
            try:
                driver.get(url)
                time.sleep(2)
                body = driver.find_element(By.TAG_NAME, "body").text

                # Description
                if "Description" in body:
                    ds = body.find("Description")
                    ev["description"] = body[ds + len("Description"):ds + 500].strip()

                # Location
                if "Location" in body:
                    ls = body.find("Location")
                    loc_chunk = body[ls + len("Location"):ls + 100].strip()
                    loc_line = loc_chunk.split("\n")[0].strip()
                    if loc_line:
                        ev["location"] = loc_line

                # Date/time
                for line in body.split("\n"):
                    line = line.strip()
                    months = ["January", "February", "March", "April", "May", "June",
                              "July", "August", "September", "October", "November", "December"]
                    if any(m in line for m in months):
                        if any(c.isdigit() for c in line) and ("AM" in line.upper() or "PM" in line.upper()):
                            ev["startsOn"] = line
                            break

                print(f"  📄 [{i+1}] {ev.get('name', '')[:50]}")
            except Exception:
                pass

        return events
    finally:
        driver.quit()
        print("🔒 Browser closed.")


def get_events():
    """Return cached events or scrape fresh."""
    global _cached_events, _cache_time
    now = datetime.now()
    if _cached_events and _cache_time and (now - _cache_time) < CACHE_DURATION:
        return _cached_events
    _cached_events = scrape_events_fresh()
    _cache_time = now
    return _cached_events


def parse_event_datetime(event):
    """Parse event datetime, return (start_dt, end_dt) or (None, None)."""
    date_str = event.get("startsOn", event.get("dateText", ""))
    if not date_str:
        return None, None
    try:
        start_dt = dateutil_parser.parse(date_str, fuzzy=True)
        ends_str = event.get("endsOn", "")
        if ends_str:
            try:
                end_dt = dateutil_parser.parse(ends_str, fuzzy=True)
            except (ValueError, TypeError):
                end_dt = start_dt + timedelta(hours=1, minutes=30)
        else:
            end_dt = start_dt + timedelta(hours=1, minutes=30)
        return start_dt, end_dt
    except (ValueError, TypeError):
        return None, None


def make_gcal_url(event):
    """Generate a Google Calendar add-event URL."""
    title = event.get("name", "UB Free Food Event")
    location = event.get("location", "")
    start_dt, end_dt = parse_event_datetime(event)

    if start_dt and end_dt:
        fmt = "%Y%m%dT%H%M%S"
        dates = f"{start_dt.strftime(fmt)}/{end_dt.strftime(fmt)}"
    else:
        now = datetime.now()
        end = now + timedelta(hours=1, minutes=30)
        fmt = "%Y%m%dT%H%M%S"
        dates = f"{now.strftime(fmt)}/{end.strftime(fmt)}"

    desc_parts = []
    if event.get("description"):
        desc_parts.append(event["description"][:200])
    desc_parts.append("🍕 FREE FOOD!")
    if event.get("url"):
        url = event["url"]
        if url.startswith("/"):
            url = f"https://buffalo.campuslabs.com{url}"
        desc_parts.append(url)

    params = {
        "action": "TEMPLATE",
        "text": f"🍕 {title}",
        "dates": dates,
        "location": location,
        "details": "\n".join(desc_parts),
    }
    return "https://www.google.com/calendar/render?" + urllib.parse.urlencode(params)


def _make_ical_event(event):
    """Create a single iCalendar VEVENT component for an event."""
    ical_event = Event()
    title = event.get("name", "UB Free Food Event")
    ical_event.add("summary", f"🍕 {title}")

    start_dt, end_dt = parse_event_datetime(event)
    if start_dt:
        ical_event.add("dtstart", start_dt)
        ical_event.add("dtend", end_dt or start_dt + timedelta(hours=1, minutes=30))
    else:
        ical_event.add("dtstart", datetime.now())
        ical_event.add("dtend", datetime.now() + timedelta(hours=1, minutes=30))

    location = event.get("location", "University at Buffalo")
    ical_event["location"] = vText(location)

    desc_parts = []
    if event.get("description"):
        desc_parts.append(event["description"][:300])
    if event.get("organizationName"):
        desc_parts.append(f"Organized by: {event['organizationName']}")
    if event.get("url"):
        url = event["url"]
        if url.startswith("/"):
            url = f"https://buffalo.campuslabs.com{url}"
        desc_parts.append(f"Details: {url}")
    desc_parts.append("🍕 FREE FOOD!")
    ical_event.add("description", "\n".join(desc_parts))

    eid = event.get("url", "").split("/")[-1] if event.get("url") else "unknown"
    ical_event.add("uid", f"ub-freefood-{eid}@buffalo.edu")

    alarm = Alarm()
    alarm.add("action", "DISPLAY")
    alarm.add("description", f"🍕 Free food in 30 min: {title}")
    alarm.add("trigger", timedelta(minutes=-30))
    ical_event.add_component(alarm)

    return ical_event


def make_ics_data(events_list):
    """Generate .ics binary data for one or more events (combined into one file)."""
    if not isinstance(events_list, list):
        events_list = [events_list]

    cal = Calendar()
    cal.add("prodid", "-//UB Free Food Scraper//EN")
    cal.add("version", "2.0")
    cal.add("calscale", "GREGORIAN")
    cal.add("method", "PUBLISH")

    for event in events_list:
        cal.add_component(_make_ical_event(event))

    return cal.to_ical()


# ─── HTML Template ────────────────────────────────────────────────────────────

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
    <meta name="apple-mobile-web-app-capable" content="yes">
    <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
    <meta name="theme-color" content="#0f0f23">
    <title>🍕 UB Free Food Finder</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }

        :root {
            --bg: #0f0f23;
            --surface: #1a1a2e;
            --surface2: #16213e;
            --accent: #e94560;
            --accent2: #0f3460;
            --green: #00d26a;
            --gold: #ffc107;
            --text: #e8e8f0;
            --text-dim: #8888aa;
            --radius: 16px;
            --safe-top: env(safe-area-inset-top, 0px);
        }

        body {
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
            background: var(--bg);
            color: var(--text);
            min-height: 100vh;
            min-height: 100dvh;
            padding-top: var(--safe-top);
            -webkit-font-smoothing: antialiased;
        }

        /* ── Header ── */
        .header {
            position: sticky;
            top: 0;
            z-index: 100;
            background: linear-gradient(135deg, #0f0f23ee, #1a1a2eee);
            backdrop-filter: blur(20px);
            -webkit-backdrop-filter: blur(20px);
            padding: 20px 16px 14px;
            border-bottom: 1px solid rgba(233, 69, 96, 0.2);
        }

        .header h1 {
            font-size: 22px;
            font-weight: 800;
            background: linear-gradient(135deg, #e94560, #ff6b6b, #ffc107);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            background-clip: text;
            letter-spacing: -0.5px;
        }

        .header p {
            font-size: 12px;
            color: var(--text-dim);
            margin-top: 3px;
        }

        .header-row {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-top: 10px;
            gap: 8px;
            flex-wrap: wrap;
        }

        .stats {
            display: flex;
            gap: 8px;
        }

        .stat-pill {
            background: rgba(233, 69, 96, 0.15);
            border: 1px solid rgba(233, 69, 96, 0.25);
            padding: 4px 10px;
            border-radius: 20px;
            font-size: 11px;
            font-weight: 500;
            color: #ff8a9e;
        }

        .stat-pill.green {
            background: rgba(0, 210, 106, 0.15);
            border-color: rgba(0, 210, 106, 0.25);
            color: #66ffaa;
        }

        .stat-pill.gold {
            background: rgba(255, 193, 7, 0.15);
            border-color: rgba(255, 193, 7, 0.3);
            color: #ffd54f;
        }

        /* ── Filter / Select Bar ── */
        .toolbar {
            display: flex;
            gap: 8px;
            padding: 12px 16px;
            overflow-x: auto;
            -webkit-overflow-scrolling: touch;
        }

        .toolbar::-webkit-scrollbar { display: none; }

        .chip {
            padding: 7px 14px;
            border-radius: 20px;
            font-size: 12px;
            font-weight: 600;
            border: 1px solid rgba(255,255,255,0.12);
            background: var(--surface);
            color: var(--text-dim);
            cursor: pointer;
            white-space: nowrap;
            transition: all 0.2s;
            -webkit-tap-highlight-color: transparent;
        }

        .chip:active { transform: scale(0.95); }

        .chip.active {
            background: rgba(233, 69, 96, 0.2);
            border-color: rgba(233, 69, 96, 0.5);
            color: #ff8a9e;
        }

        .chip.select-all {
            background: rgba(0, 210, 106, 0.12);
            border-color: rgba(0, 210, 106, 0.3);
            color: #66ffaa;
        }

        .chip.select-all.active {
            background: rgba(0, 210, 106, 0.3);
            border-color: rgba(0, 210, 106, 0.6);
        }

        /* ── Event Cards (Checklist) ── */
        .events-list {
            padding: 0 16px 160px;
            display: flex;
            flex-direction: column;
            gap: 10px;
        }

        .event-card {
            background: var(--surface);
            border-radius: var(--radius);
            padding: 14px 14px 14px 52px;
            border: 2px solid rgba(255,255,255,0.04);
            transition: all 0.25s ease;
            position: relative;
            cursor: pointer;
            -webkit-tap-highlight-color: transparent;
            user-select: none;
        }

        .event-card.selected {
            border-color: rgba(0, 210, 106, 0.5);
            background: rgba(0, 210, 106, 0.06);
            box-shadow: 0 0 20px rgba(0, 210, 106, 0.08);
        }

        .event-card:active {
            transform: scale(0.985);
        }

        /* Custom checkbox */
        .checkbox-area {
            position: absolute;
            left: 0;
            top: 0;
            bottom: 0;
            width: 52px;
            display: flex;
            align-items: center;
            justify-content: center;
        }

        .custom-check {
            width: 24px;
            height: 24px;
            border-radius: 8px;
            border: 2px solid rgba(255,255,255,0.15);
            display: flex;
            align-items: center;
            justify-content: center;
            transition: all 0.25s ease;
            font-size: 14px;
        }

        .event-card.selected .custom-check {
            background: var(--green);
            border-color: var(--green);
            box-shadow: 0 0 12px rgba(0, 210, 106, 0.4);
        }

        /* Campus badge */
        .nc-badge {
            position: absolute;
            top: 10px;
            right: 10px;
            font-size: 9px;
            font-weight: 700;
            padding: 2px 7px;
            border-radius: 5px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }

        .nc-badge.north {
            background: rgba(0, 210, 106, 0.15);
            color: #66ffaa;
            border: 1px solid rgba(0, 210, 106, 0.3);
        }

        .nc-badge.other {
            background: rgba(136, 136, 170, 0.1);
            color: #6666888;
            border: 1px solid rgba(136, 136, 170, 0.15);
        }

        .event-card h3 {
            font-size: 15px;
            font-weight: 600;
            line-height: 1.3;
            margin-bottom: 8px;
            padding-right: 55px;
        }

        .event-card .meta-row {
            display: flex;
            align-items: center;
            gap: 6px;
            font-size: 12px;
            color: var(--text-dim);
            margin-bottom: 3px;
        }

        .event-card .meta-row .icon {
            width: 14px;
            text-align: center;
            flex-shrink: 0;
            font-size: 11px;
        }

        .event-card .detail-link {
            display: inline-block;
            margin-top: 8px;
            font-size: 11px;
            color: #82b1ff;
            text-decoration: none;
            opacity: 0.7;
        }

        .event-card .detail-link:hover { opacity: 1; }

        /* ── Sticky Action Bar ── */
        .action-bar {
            position: fixed;
            bottom: 0;
            left: 0;
            right: 0;
            z-index: 200;
            background: linear-gradient(to top, #0f0f23, #0f0f23f5, #0f0f23dd, transparent);
            padding: 20px 16px 16px;
            padding-bottom: max(16px, env(safe-area-inset-bottom));
            transform: translateY(100%);
            transition: transform 0.35s cubic-bezier(0.4, 0, 0.2, 1);
        }

        .action-bar.visible {
            transform: translateY(0);
        }

        .action-bar-inner {
            display: flex;
            gap: 10px;
            max-width: 500px;
            margin: 0 auto;
        }

        .action-btn {
            flex: 1;
            padding: 14px 10px;
            border-radius: 14px;
            font-size: 14px;
            font-weight: 700;
            border: none;
            cursor: pointer;
            text-align: center;
            transition: all 0.2s;
            text-decoration: none;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 6px;
        }

        .action-btn:active { transform: scale(0.96); }

        .action-btn.apple-btn {
            background: linear-gradient(135deg, #00d26a, #00b359);
            color: white;
            box-shadow: 0 4px 18px rgba(0, 210, 106, 0.35);
        }

        .action-btn.google-btn {
            background: linear-gradient(135deg, #4285f4, #356ac3);
            color: white;
            box-shadow: 0 4px 18px rgba(66, 133, 244, 0.35);
        }

        .selected-count {
            text-align: center;
            margin-bottom: 10px;
            font-size: 13px;
            color: #66ffaa;
            font-weight: 600;
        }

        /* ── Refresh ── */
        .refresh-row {
            padding: 8px 16px 4px;
            display: flex;
            justify-content: flex-end;
        }

        .btn-refresh {
            background: rgba(233, 69, 96, 0.12);
            color: #ff8a9e;
            padding: 7px 14px;
            border-radius: 10px;
            font-size: 12px;
            font-weight: 600;
            border: 1px solid rgba(233, 69, 96, 0.25);
            cursor: pointer;
            transition: all 0.2s;
        }

        .btn-refresh:active { transform: scale(0.95); }

        /* ── Loading ── */
        .loading-screen {
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            min-height: 60vh;
            gap: 20px;
            padding: 20px;
            text-align: center;
        }

        .loading-spinner {
            width: 48px;
            height: 48px;
            border: 3px solid rgba(233, 69, 96, 0.2);
            border-top-color: #e94560;
            border-radius: 50%;
            animation: spin 0.8s linear infinite;
        }

        @keyframes spin { to { transform: rotate(360deg); } }

        .loading-screen p { color: var(--text-dim); font-size: 14px; }
        .loading-screen .progress-text { color: #ff8a9e; font-weight: 500; }

        /* ── Toast ── */
        .toast {
            position: fixed;
            top: 20px;
            left: 50%;
            transform: translateX(-50%) translateY(-100px);
            background: #1a1a2e;
            border: 1px solid rgba(0, 210, 106, 0.3);
            color: #66ffaa;
            padding: 12px 24px;
            border-radius: 14px;
            font-size: 14px;
            font-weight: 600;
            z-index: 999;
            transition: transform 0.4s cubic-bezier(0.4, 0, 0.2, 1);
            box-shadow: 0 8px 30px rgba(0, 0, 0, 0.4);
        }

        .toast.show {
            transform: translateX(-50%) translateY(0);
        }

        /* ── Animations ── */
        .fade-in { animation: fadeIn 0.4s ease-out; }

        @keyframes fadeIn {
            from { opacity: 0; transform: translateY(8px); }
            to { opacity: 1; transform: translateY(0); }
        }

        .event-card {
            animation: slideUp 0.35s ease-out;
            animation-fill-mode: both;
        }

        @keyframes slideUp {
            from { opacity: 0; transform: translateY(16px); }
            to { opacity: 1; transform: translateY(0); }
        }
    </style>
</head>
<body>

<div id="toast" class="toast"></div>

<div id="app">
    <div id="loading" class="loading-screen">
        <div class="loading-spinner"></div>
        <p class="progress-text">🍕 Hunting for free food...</p>
        <p>Scraping UB events — this takes ~30 seconds the first time</p>
    </div>
    <div id="content" style="display:none;"></div>
</div>

<!-- Action Bar (slides up when events selected) -->
<div id="actionBar" class="action-bar">
    <div class="selected-count" id="selectedLabel">0 events selected</div>
    <div class="action-bar-inner">
        <button class="action-btn apple-btn" onclick="addToIphone()">🍎 iPhone / Apple</button>
        <button class="action-btn google-btn" onclick="addToGoogle()">📱 Google Calendar</button>
    </div>
</div>

<script>
let allEvents = [];
let selectedSet = new Set();
let currentFilter = 'all'; // 'all' | 'north'

function showToast(msg) {
    const t = document.getElementById('toast');
    t.textContent = msg;
    t.classList.add('show');
    setTimeout(() => t.classList.remove('show'), 2500);
}

function updateActionBar() {
    const bar = document.getElementById('actionBar');
    const label = document.getElementById('selectedLabel');
    const count = selectedSet.size;

    if (count > 0) {
        bar.classList.add('visible');
        label.textContent = count === 1 ? '1 event selected' : `${count} events selected`;
    } else {
        bar.classList.remove('visible');
    }

    // Update card visuals
    document.querySelectorAll('.event-card').forEach(card => {
        const idx = parseInt(card.dataset.index);
        if (selectedSet.has(idx)) {
            card.classList.add('selected');
            card.querySelector('.custom-check').textContent = '✓';
        } else {
            card.classList.remove('selected');
            card.querySelector('.custom-check').textContent = '';
        }
    });

    // Update select-all chip
    const saChip = document.getElementById('selectAllChip');
    if (saChip) {
        const visible = getVisibleIndices();
        const allSelected = visible.length > 0 && visible.every(i => selectedSet.has(i));
        saChip.classList.toggle('active', allSelected);
        saChip.textContent = allSelected ? '☑ Deselect All' : '☐ Select All';
    }

    // Update header count
    const countPill = document.getElementById('selectedPill');
    if (countPill) {
        countPill.textContent = `${count} selected`;
        countPill.style.display = count > 0 ? '' : 'none';
    }
}

function getVisibleIndices() {
    return Array.from(document.querySelectorAll('.event-card'))
        .filter(c => c.style.display !== 'none')
        .map(c => parseInt(c.dataset.index));
}

function toggleEvent(index) {
    if (selectedSet.has(index)) {
        selectedSet.delete(index);
    } else {
        selectedSet.add(index);
    }
    updateActionBar();
}

function toggleSelectAll() {
    const visible = getVisibleIndices();
    const allSelected = visible.every(i => selectedSet.has(i));
    if (allSelected) {
        visible.forEach(i => selectedSet.delete(i));
    } else {
        visible.forEach(i => selectedSet.add(i));
    }
    updateActionBar();
}

function setFilter(filter) {
    currentFilter = filter;
    document.querySelectorAll('.event-card').forEach(card => {
        if (filter === 'all') {
            card.style.display = '';
        } else if (filter === 'north') {
            card.style.display = card.dataset.north === 'true' ? '' : 'none';
        }
    });

    document.getElementById('filterAll').classList.toggle('active', filter === 'all');
    document.getElementById('filterNorth').classList.toggle('active', filter === 'north');
}

function addToIphone() {
    if (selectedSet.size === 0) { showToast('Select at least one event!'); return; }
    const indices = Array.from(selectedSet).join(',');
    window.location.href = `/ics/multi?indices=${indices}`;
    showToast(`📅 Downloading ${selectedSet.size} event(s)...`);
}

function addToGoogle() {
    if (selectedSet.size === 0) { showToast('Select at least one event!'); return; }
    const indices = Array.from(selectedSet);
    // Open first in same tab, rest in new tabs
    indices.forEach((idx, i) => {
        const ev = allEvents[idx];
        if (ev && ev._gcalUrl) {
            if (i === 0) {
                window.open(ev._gcalUrl, '_blank');
            } else {
                setTimeout(() => window.open(ev._gcalUrl, '_blank'), i * 300);
            }
        }
    });
    showToast(`📱 Opening Google Calendar for ${selectedSet.size} event(s)`);
}

async function loadEvents() {
    const loading = document.getElementById('loading');
    const content = document.getElementById('content');

    try {
        const res = await fetch('/api/events');
        const data = await res.json();

        if (!data.events || data.events.length === 0) {
            content.innerHTML = `
                <div class="loading-screen">
                    <p style="font-size:48px;">😢</p>
                    <p class="progress-text">No free food events found</p>
                    <p>Check back later!</p>
                    <button class="btn-refresh" onclick="location.reload()" style="margin-top:16px;">
                        🔄 Try Again
                    </button>
                </div>
            `;
            loading.style.display = 'none';
            content.style.display = 'block';
            return;
        }

        allEvents = data.events;
        const northCount = allEvents.filter(e => e._isNorth).length;

        let html = '';

        // Header
        html += `
            <div class="header fade-in">
                <h1>🍕 UB Free Food Finder</h1>
                <p>Tap events to select, then add to your calendar</p>
                <div class="header-row">
                    <div class="stats">
                        <span class="stat-pill">${allEvents.length} events</span>
                        <span class="stat-pill green">${northCount} North Campus</span>
                        <span class="stat-pill gold" id="selectedPill" style="display:none;">0 selected</span>
                    </div>
                    <button class="btn-refresh" onclick="doRefresh()">🔄 Refresh</button>
                </div>
            </div>
        `;

        // Toolbar
        html += `
            <div class="toolbar">
                <div class="chip select-all" id="selectAllChip" onclick="toggleSelectAll()">☐ Select All</div>
                <div class="chip active" id="filterAll" onclick="setFilter('all')">All Events</div>
                <div class="chip" id="filterNorth" onclick="setFilter('north')">🏫 North Campus</div>
            </div>
        `;

        // Events checklist
        html += `<div class="events-list">`;
        allEvents.forEach((ev, i) => {
            const delay = Math.min(i * 0.04, 0.6);
            const detailUrl = ev.url
                ? (ev.url.startsWith('/') ? 'https://buffalo.campuslabs.com' + ev.url : ev.url)
                : '';

            html += `
                <div class="event-card"
                     data-index="${i}"
                     data-north="${ev._isNorth}"
                     onclick="toggleEvent(${i})"
                     style="animation-delay: ${delay}s;">

                    <div class="checkbox-area">
                        <div class="custom-check"></div>
                    </div>

                    <span class="nc-badge ${ev._isNorth ? 'north' : 'other'}">
                        ${ev._isNorth ? '✅ North' : '📍 Other'}
                    </span>

                    <h3>${ev.name || 'Event'}</h3>
                    <div class="meta-row"><span class="icon">📅</span>${ev._dateDisplay || 'See details'}</div>
                    <div class="meta-row"><span class="icon">📍</span>${ev.location || 'TBD'}</div>
                    ${ev.organizationName ? `<div class="meta-row"><span class="icon">🏢</span>${ev.organizationName}</div>` : ''}
                    ${detailUrl ? `<a class="detail-link" href="${detailUrl}" target="_blank" onclick="event.stopPropagation()">🔗 View on UBLinked</a>` : ''}
                </div>
            `;
        });
        html += `</div>`;

        loading.style.display = 'none';
        content.innerHTML = html;
        content.style.display = 'block';

    } catch (err) {
        document.getElementById('loading').innerHTML = `
            <p style="font-size:48px;">❌</p>
            <p class="progress-text">Something went wrong</p>
            <p>${err.message}</p>
            <button class="btn-refresh" onclick="location.reload()" style="margin-top:16px;">🔄 Try Again</button>
        `;
    }
}

async function doRefresh() {
    const content = document.getElementById('content');
    const loading = document.getElementById('loading');
    content.style.display = 'none';
    loading.style.display = 'flex';
    loading.innerHTML = `
        <div class="loading-spinner"></div>
        <p class="progress-text">🔄 Refreshing events...</p>
        <p>Scraping latest data from UB...</p>
    `;
    selectedSet.clear();
    updateActionBar();
    await fetch('/api/refresh', { method: 'POST' });
    await loadEvents();
}

loadEvents();
</script>

</body>
</html>
"""


# ─── Flask Routes ─────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)


@app.route("/api/events")
def api_events():
    events = get_events()

    for i, ev in enumerate(events):
        ev["_isNorth"] = is_north_campus(ev.get("location", ""))
        ev["_gcalUrl"] = make_gcal_url(ev)
        ev["_index"] = i
        date_str = ev.get("startsOn", ev.get("dateText", ""))
        if date_str:
            lines = date_str.split("\n")
            for line in lines:
                line = line.strip()
                months = ["January", "February", "March", "April", "May", "June",
                          "July", "August", "September", "October", "November", "December"]
                if any(m in line for m in months):
                    ev["_dateDisplay"] = line
                    break
            else:
                ev["_dateDisplay"] = lines[0][:60] if lines else "See details"
        else:
            ev["_dateDisplay"] = "See details"

    return jsonify({"events": events})


@app.route("/api/refresh", methods=["POST"])
def api_refresh():
    global _cached_events, _cache_time
    _cached_events = []
    _cache_time = None
    return jsonify({"status": "cleared"})


@app.route("/ics/<int:index>")
def download_ics_single(index):
    """Download .ics for a single event."""
    events = get_events()
    if index < 0 or index >= len(events):
        return "Event not found", 404
    ev = events[index]
    ics_data = make_ics_data(ev)
    title_slug = ev.get("name", "event").replace(" ", "_")[:30]
    return Response(
        ics_data,
        mimetype="text/calendar",
        headers={"Content-Disposition": f"attachment; filename=ub_free_food_{title_slug}.ics"}
    )


@app.route("/ics/multi")
def download_ics_multi():
    """Download a combined .ics file for multiple selected events."""
    from flask import request
    indices_str = request.args.get("indices", "")
    if not indices_str:
        return "No events selected", 400

    events = get_events()
    try:
        indices = [int(x) for x in indices_str.split(",")]
    except ValueError:
        return "Invalid indices", 400

    selected = [events[i] for i in indices if 0 <= i < len(events)]
    if not selected:
        return "No valid events found", 404

    ics_data = make_ics_data(selected)
    count = len(selected)
    return Response(
        ics_data,
        mimetype="text/calendar",
        headers={"Content-Disposition": f"attachment; filename=ub_free_food_{count}_events.ics"}
    )


# ─── Main ─────────────────────────────────────────────────────────────────────

def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "localhost"


if __name__ == "__main__":
    local_ip = get_local_ip()
    port = 5050

    print(f"""
\033[96m\033[1m
╔══════════════════════════════════════════════════════════════╗
║          🍕  UB Free Food — Mobile Web App  📱               ║
╠══════════════════════════════════════════════════════════════╣
║                                                              ║
║  Open on your phone (same WiFi):                             ║
║                                                              ║
║    📱  http://{local_ip}:{port:<24}                ║
║                                                              ║
║  Or on this computer:                                        ║
║                                                              ║
║    💻  http://localhost:{port:<30}               ║
║                                                              ║
╚══════════════════════════════════════════════════════════════╝
\033[0m""")

    app.run(host="0.0.0.0", port=port, debug=False)
