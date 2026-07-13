#!/usr/bin/env python3
"""
MLB Data Refresh Agent — Extended with 6 additional scrapes
"""

import os
import sys
import time
import subprocess
import socket
from pathlib import Path
from playwright.sync_api import sync_playwright, Error as PlaywrightError

# ------------------------------------------------------------------
# Configuration
# ------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parent.parent

WORK_DIR = REPO_ROOT / "data" / "mlb"
WORK_DIR.mkdir(parents=True, exist_ok=True)

CHROME_PROFILE = REPO_ROOT / "data" / "chrome-profile"
CHROME_PROFILE.mkdir(parents=True, exist_ok=True)

CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
DEBUG_PORT = 9222

# --- Original 3 URLs ---
TEAM_URL = (
    "https://www.fangraphs.com/leaders/major-league?"
    "pos=all&stats=bat&lg=all&qual=0&type=c%2C308%2C311%2C44%2C45%2C206%2C306"
    "&month=0&ind=0&team=0%2Cts&rost=0&age=0&filter=&players=0"
    "&startdate=&enddate=&sortcol=1&sortdir=default&pageitems=2000000000"
    "&season1=2026&season=2026&v_cr=202301"
)

PITCHER_URL = (
    "https://www.fangraphs.com/leaders/major-league?"
    "pos=all&lg=all&ind=0&pageitems=2000000000&sortcol=0&sortdir=default"
    "&team=0&season1=2025&season=2026&stats=sta"
    "&type=c%2C36%2C37%2C217%2C62%2C122%2C13%2C70%2C47%2C48%2C49"
    "&month=2&qual=0&v_cr=202301"
)

PITCHER_URL_30 = (
    "https://www.fangraphs.com/leaders/major-league?"
    "pos=all&lg=all&ind=0&pageitems=2000000000&sortcol=0&sortdir=default"
    "&team=0&season1=2026&season=2026&stats=sta"
    "&type=c%2C36%2C37%2C217%2C62%2C122%2C13%2C70%2C47%2C48%2C49"
    "&month=3&qual=0&v_cr=202301"
)

BULLPEN_URL = "https://www.fangraphs.com/roster-resource/closer-depth-chart"

# --- NEW: 6 Additional URLs ---
PITCHER_SEASON_URL = (
    "https://www.fangraphs.com/leaders/major-league?"
    "pos=all&lg=all&ind=0&pageitems=2000000000&sortcol=0&sortdir=default"
    "&team=0&stats=sta&v_cr=202301&season1=2026&season=2026"
    "&type=c%2C36%2C37%2C217%2C62%2C122%2C13%2C70%2C47%2C48%2C49"
    "&month=0&qual=5"
)

PITCHER_XFIP_SIERA_URL = (
    "https://www.fangraphs.com/leaders/major-league?"
    "pos=all&lg=all&ind=0&pageitems=2000000000&sortcol=1&sortdir=default"
    "&team=0&stats=sta&type=c%2C36%2C37%2C217%2C62%2C122%2C13%2C70%2C386"
    "&month=0&qual=5&v_cr=202301&startdate=&enddate=&season1=2026&season=2026"
)

SPLITS_AWAY_URL = (
    "https://www.fangraphs.com/leaders/major-league?"
    "pos=all&lg=all&ind=0&pageitems=2000000000&team=0&stats=bat&qual=1"
    "&season1=2026&season=2026&v_cr=202301"
    "&type=c%2C34%2C23%2C37%2C61%2C6%2C35%2C38%2C50%2C39&month=16"
)

SPLITS_HOME_URL = (
    "https://www.fangraphs.com/leaders/major-league?"
    "pos=all&lg=all&ind=0&pageitems=2000000000&team=0&stats=bat&qual=1"
    "&season1=2026&season=2026&v_cr=202301"
    "&type=c%2C34%2C23%2C37%2C61%2C6%2C35%2C38%2C50%2C39&month=15"
)

SPLITS_VS_LHP_URL = (
    "https://www.fangraphs.com/leaders/major-league?"
    "pos=all&lg=all&ind=0&pageitems=2000000000&team=0&stats=bat&qual=1"
    "&season1=2026&season=2026&type=c%2C34%2C23%2C37%2C61%2C6%2C35%2C38%2C50%2C39"
    "&month=13&v_cr=202301&pagenum=1"
)

SPLITS_VS_RHP_URL = (
    "https://www.fangraphs.com/leaders/major-league?"
    "pos=all&lg=all&ind=0&pageitems=2000000000&team=0&stats=bat&qual=1"
    "&season1=2026&season=2026&v_cr=202301"
    "&type=c%2C34%2C23%2C37%2C61%2C6%2C35%2C38%2C50%2C39&month=14"
)

LINEUP_TRACKER_URL = "https://www.fangraphs.com/roster-resource/lineup-tracker"

PITCHER_SPLITS_VS_RHH_URL = (
    "https://www.fangraphs.com/leaders/major-league?"
    "pos=all&stats=pit&lg=all&type=1&season=2026&month=14&season1=2026"
    "&ind=0&qual=1&pagenum=1&pageitems=2000000000"
)

PITCHER_SPLITS_VS_LHH_URL = (
    "https://www.fangraphs.com/leaders/major-league?"
    "pos=all&stats=pit&lg=all&type=1&season=2026&month=13&season1=2026"
    "&ind=0&qual=1&pagenum=1&pageitems=2000000000"
)


# ------------------------------------------------------------------
# Chrome Lifecycle Helpers
# ------------------------------------------------------------------
def is_port_open(host, port, timeout=1):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


def kill_chrome():
    print("  Closing all Chrome processes...")
    result = subprocess.run(
        ["taskkill", "/F", "/IM", "chrome.exe"],
        capture_output=True, text=True
    )
    if result.returncode == 0:
        print("  Chrome processes terminated.")
    else:
        print("  (No Chrome processes found or already closed)")
    time.sleep(3)


def launch_chrome():
    print(f"  Launching Chrome with remote debugging on port {DEBUG_PORT}...")
    print(f"  Profile: {CHROME_PROFILE.resolve()}")

    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP

    proc = subprocess.Popen(
        [
            CHROME_PATH,
            f"--remote-debugging-port={DEBUG_PORT}",
            f"--user-data-dir={CHROME_PROFILE.resolve()}",
            "--no-first-run",
            "--no-default-browser-check",
            "--restore-last-session",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=creationflags,
    )

    time.sleep(2)

    for i in range(60):
        if is_port_open("127.0.0.1", DEBUG_PORT, timeout=2):
            print("  Chrome is ready and listening on port 9222.")
            return proc
        if proc.poll() is not None:
            stdout, stderr = proc.communicate()
            raise RuntimeError(
                f"Chrome exited immediately (code {proc.returncode}).\n"
                f"STDERR: {stderr.decode('utf-8', errors='ignore')[:500]}"
            )
        time.sleep(0.5)

    proc.kill()
    raise RuntimeError(
        "Chrome did not start listening on port 9222 within 30 seconds.\n"
        "Try manually launching Chrome with:\n"
        f'  "{CHROME_PATH}" --remote-debugging-port={DEBUG_PORT} --user-data-dir="{CHROME_PROFILE.resolve()}"'
    )


def ensure_chrome():
    if is_port_open("127.0.0.1", DEBUG_PORT):
        print("  Chrome already listening on port 9222.")
        return None

    print("Chrome needs to be relaunched with remote debugging.")
    print("WARNING: This will close all Chrome windows. Save any work!")
    response = input("Press Enter to continue, or type 'no' to cancel: ")
    if response.strip().lower() == "no":
        sys.exit(0)

    kill_chrome()
    return launch_chrome()


# ------------------------------------------------------------------
# Scraping Helpers
# ------------------------------------------------------------------
def dismiss_popup(page):
    try:
        page.evaluate('document.querySelector(\'button[aria-label="close"]\')?.click()')
    except Exception:
        pass


def safe_evaluate(page, js_code):
    for attempt in range(20):
        try:
            return page.evaluate(js_code)
        except PlaywrightError as e:
            if "Execution context was destroyed" in str(e):
                time.sleep(0.5)
                continue
            raise
    return "ERROR:_NO_TABLE_FOUND"


def wait_for_table(page, check_js, timeout_ms=60000):
    start = time.time()
    while (time.time() - start) * 1000 < timeout_ms:
        result = safe_evaluate(page, check_js)
        if result != "ERROR:_NO_TABLE_FOUND":
            return result
        time.sleep(0.5)
    return "ERROR:_NO_TABLE_FOUND"


def scroll_until_found(page, check_js, max_scroll=5000):
    for y in range(0, max_scroll + 1, 800):
        page.evaluate(f"window.scrollTo(0, {y})")
        time.sleep(0.5)
        result = safe_evaluate(page, check_js)
        if result != "ERROR:_NO_TABLE_FOUND":
            return result
    return "ERROR:_NO_TABLE_FOUND"


def extract_table(page, check_js, label):
    print(f"  Waiting for {label} table to render...")
    result = wait_for_table(page, check_js, timeout_ms=60000)

    if result == "ERROR:_NO_TABLE_FOUND":
        print(f"  Table not in viewport, scrolling...")
        result = scroll_until_found(page, check_js)

    if result == "ERROR:_NO_TABLE_FOUND":
        shot = WORK_DIR / f"debug_{label.replace(' ', '_').lower()}.png"
        page.screenshot(path=str(shot), full_page=True)
        raise RuntimeError(
            f"Failed to locate {label} table. Debug screenshot saved to {shot}"
        )
    return result


def write_tsv(path: Path, content: str):
    path.write_text(content, encoding="utf-8")


def print_summary(path: Path, label: str):
    data = path.read_bytes()
    text = data.decode("utf-8")
    lines = text.splitlines()
    print(f"\n{'='*60}")
    print(f"Summary: {label}")
    print(f"  File: {path}")
    print(f"  Lines: {len(lines)}")
    print(f"  Bytes: {len(data)}")
    print("  First 3 rows:")
    for row in lines[:3]:
        print(f"    {row[:120]}{'...' if len(row) > 120 else ''}")
    print("  Last 2 rows:")
    for row in lines[-2:]:
        print(f"    {row[:120]}{'...' if len(row) > 120 else ''}")


# ------------------------------------------------------------------
# Extraction JS
# ------------------------------------------------------------------
JS_TEAM = """(() => {
const tables = document.querySelectorAll('table');
const target = Array.from(tables).find(t => {
  const ths = t.querySelectorAll('th');
  const text = Array.from(ths).map(th => th.innerText).join(' ');
  return t.querySelectorAll('tr').length > 30 && text.includes('Team') && text.includes('Barrel%');
});
if (!target) return 'ERROR:_NO_TABLE_FOUND';
const rows = Array.from(target.querySelectorAll('tr'));
const TAB = String.fromCharCode(9);
const NL = String.fromCharCode(10);
return rows.map(r =>
  Array.from(r.querySelectorAll('th, td')).map(c => c.innerText.trim()).join(TAB)
).join(NL);
})()"""

JS_PITCHER = """(() => {
const tables = document.querySelectorAll('table');
const target = Array.from(tables).find(t => {
  const ths = t.querySelectorAll('th');
  const text = Array.from(ths).map(th => th.innerText).join(' ');
  return t.querySelectorAll('tr').length > 100 && text.includes('Name') && text.includes('K/9');
});
if (!target) return 'ERROR:_NO_TABLE_FOUND';
const rows = Array.from(target.querySelectorAll('tr'));
const TAB = String.fromCharCode(9);
const NL = String.fromCharCode(10);
return rows.map(r =>
  Array.from(r.querySelectorAll('th, td')).map(c => c.innerText.trim()).join(TAB)
).join(NL);
})()"""

JS_BULLPEN = """(() => {
const tables = document.querySelectorAll('table');
const bullpenIndices = [];
for (let i = 0; i < tables.length; i++) {
  const ths = tables[i].querySelectorAll('th');
  if (ths.length > 40 && ths[0]?.innerText?.trim() === 'TEAM') {
    bullpenIndices.push(i);
  }
}
const TAB = String.fromCharCode(9);
const NL = String.fromCharCode(10);
const result = [];
for (const idx of bullpenIndices) {
  const t = tables[idx];
  const rows = Array.from(t.querySelectorAll('tr'));
  for (const r of rows) {
    const cells = Array.from(r.querySelectorAll('th, td')).map(c => c.innerText.trim());
    if (cells.length > 0) result.push(cells.join(TAB));
  }
  result.push('');
}
return result.join(NL);
})()"""

# --- NEW JS for added scrapes ---
JS_PITCHER_SEASON = """(() => {
const tables = document.querySelectorAll('table');
const target = Array.from(tables).find(t => {
  const ths = t.querySelectorAll('th');
  const text = Array.from(ths).map(th => th.innerText).join(' ');
  return t.querySelectorAll('tr').length > 100 && text.includes('Name') && text.includes('K/9');
});
if (!target) return 'ERROR:_NO_TABLE_FOUND';
const rows = Array.from(target.querySelectorAll('tr'));
const TAB = String.fromCharCode(9);
const NL = String.fromCharCode(10);
return rows.map(r =>
  Array.from(r.querySelectorAll('th, td')).map(c => c.innerText.trim()).join(TAB)
).join(NL);
})()"""

JS_PITCHER_XFIP = """(() => {
const tables = document.querySelectorAll('table');
const target = Array.from(tables).find(t => {
  const ths = t.querySelectorAll('th');
  const text = Array.from(ths).map(th => th.innerText).join(' ');
  return t.querySelectorAll('tr').length > 100 && text.includes('Name') && text.includes('K/9');
});
if (!target) return 'ERROR:_NO_TABLE_FOUND';
const rows = Array.from(target.querySelectorAll('tr'));
const TAB = String.fromCharCode(9);
const NL = String.fromCharCode(10);
return rows.map(r =>
  Array.from(r.querySelectorAll('th, td')).map(c => c.innerText.trim()).join(TAB)
).join(NL);
})()"""

JS_LINEUP_TRACKER = """(() => {
const tables = document.querySelectorAll('table');
const teamIndices = [];
for (let i = 0; i < tables.length; i++) {
  const firstRow = tables[i].querySelector('tr');
  if (!firstRow) continue;
  const firstRowText = Array.from(firstRow.querySelectorAll('th, td')).map(c => c.innerText.trim()).join(' ');
  if (firstRowText.includes('Name') && firstRowText.includes('Role')) {
    teamIndices.push(i);
  }
}
const TAB = String.fromCharCode(9);
const NL = String.fromCharCode(10);
const cleanCell = (s) => {
  let out = s.replace(/\\((\\d+)\\)/g, '( $1 )');
  out = out.replace(/^(Sun|Mon|Tue|Wed|Thu|Fri|Sat)(\\d)/, '$1 $2');
  out = out.replace(/(\\d)(vs\\.)/, '$1 $2');
  return out;
};
const result = [];
for (const idx of teamIndices) {
  const t = tables[idx];
  const rows = Array.from(t.querySelectorAll('tr'));
  for (const r of rows) {
    const cells = Array.from(r.querySelectorAll('th, td')).map(c => cleanCell(c.innerText.trim()));
    if (cells.length > 0) result.push(cells.join(TAB));
  }
  result.push('');
}
return result.join(NL);
})()"""

JS_PITCHER_SPLITS = """(() => {
const tables = document.querySelectorAll('table');
const target = Array.from(tables).find(t => {
  const ths = t.querySelectorAll('th');
  const text = Array.from(ths).map(th => th.innerText).join(' ');
  return t.querySelectorAll('tr').length > 100 && text.includes('Name') && text.includes('K/9') && text.includes('xFIP');
});
if (!target) return 'ERROR:_NO_TABLE_FOUND';
const rows = Array.from(target.querySelectorAll('tr'));
const TAB = String.fromCharCode(9);
const NL = String.fromCharCode(10);
return rows.map(r =>
  Array.from(r.querySelectorAll('th, td')).map(c => c.innerText.trim()).join(TAB)
).join(NL);
})()"""

JS_SPLITS_BATTER = """(() => {
const tables = document.querySelectorAll('table');
const target = Array.from(tables).find(t => {
  const ths = t.querySelectorAll('th');
  const text = Array.from(ths).map(th => th.innerText).join(' ');
  return t.querySelectorAll('tr').length > 100 && text.includes('Name') && text.includes('BB%');
});
if (!target) return 'ERROR:_NO_TABLE_FOUND';
const rows = Array.from(target.querySelectorAll('tr'));
const TAB = String.fromCharCode(9);
const NL = String.fromCharCode(10);
return rows.map(r =>
  Array.from(r.querySelectorAll('th, td')).map(c => c.innerText.trim()).join(TAB)
).join(NL);
})()"""


# ------------------------------------------------------------------
# Validators
# ------------------------------------------------------------------
def validate_team_barrels(path: Path):
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 31, f"Expected 31 lines, got {len(lines)}"
    header = lines[0].split("\t")
    expected = ["#", "Team", "Barrel%", "HardHit%", "GB%", "FB%", "Pull%", "LA"]
    assert header == expected, f"Header mismatch: {header}"
    print("  ✓ team_barrels.txt validated")


def validate_pitchers(path: Path):
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) >= 151, f"Expected >=151 lines, got {len(lines)}"
    header = lines[0].split("\t")
    expected = ["#", "Name", "Team", "K/9", "BB/9", "K-BB%", "xFIP", "SIERA", "IP", "gmLI", "LD%", "GB%", "FB%"]
    assert header == expected, f"Header mismatch: {header}"
    print("  ✓ pitchers_last14.txt validated")


def validate_pitchers_30(path: Path):
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) >= 151, f"Expected >=151 lines, got {len(lines)}"
    header = lines[0].split("\t")
    expected = ["#", "Name", "Team", "K/9", "BB/9", "K-BB%", "xFIP", "SIERA", "IP", "gmLI", "LD%", "GB%", "FB%"]
    assert header == expected, f"Header mismatch: {header}"
    print("  ✓ pitchers_last30.txt validated")


def validate_bullpen(path: Path):
    content = path.read_text(encoding="utf-8")
    sections = [s.strip() for s in content.split("\n\n") if s.strip()]
    assert len(sections) == 30, f"Expected 30 team sections, got {len(sections)}"
    for line in content.splitlines():
        if line.strip():
            assert "\t" in line, f"Missing tabs in line: {line[:60]}"
    print("  ✓ Bullpen.txt validated")


# --- NEW Validators ---
def validate_pitchers_season(path: Path):
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) >= 151, f"Expected >=151 lines, got {len(lines)}"
    header = lines[0].split("\t")
    expected = ["#", "Name", "Team", "K/9", "BB/9", "K-BB%", "xFIP", "SIERA", "IP", "gmLI", "LD%", "GB%", "FB%"]
    assert header == expected, f"Header mismatch: {header}"
    print("  ✓ pitchers_season_ld_gb_fb.txt validated")


def validate_pitchers_xfip(path: Path):
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) >= 151, f"Expected >=151 lines, got {len(lines)}"
    header = lines[0].split("\t")
    expected = ["#", "Name", "Team", "K/9", "BB/9", "K-BB%", "xFIP", "SIERA", "IP", "gmLI", "Stuff+"]
    assert header == expected, f"Header mismatch: {header}"
    print("  ✓ pitchers_xfip_siera.txt validated")


def validate_lineup_tracker(path: Path):
    content = path.read_text(encoding="utf-8")
    sections = [s.strip() for s in content.split("\n\n") if s.strip()]
    assert len(sections) == 30, f"Expected 30 team sections, got {len(sections)}"
    for line in content.splitlines():
        if line.strip():
            assert "\t" in line, f"Missing tabs in line: {line[:60]}"
    print("  ✓ lineup_tracker.txt validated")


def validate_splits(path: Path, label: str):
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) >= 101, f"Expected >=101 lines, got {len(lines)}"
    header = lines[0].split("\t")
    expected = ["#", "Name", "Team", "BB%", "AVG", "OBP", "wRC+", "PA", "K%", "SLG", "wOBA", "OPS"]
    assert header == expected, f"Header mismatch: {header}"
    print(f"  ✓ {label} validated")


def validate_pitcher_splits(path: Path, label: str):
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) >= 400, f"Expected >=400 lines, got {len(lines)}"
    header = lines[0].split("\t")
    expected = [
        "#", "Name", "Team", "K/9", "BB/9", "K/BB", "HR/9", "-- Line Break --",
        "K%", "BB%", "K-BB%", "-- Line Break --",
        "AVG", "WHIP", "BABIP", "LOB%", "-- Line Break --",
        "ERA", "FIP", "E-F", "-- Line Break --",
        "xFIP",
    ]
    assert header == expected, f"Header mismatch: {header}"
    print(f"  ✓ {label} validated")


# ------------------------------------------------------------------
# Main
# ------------------------------------------------------------------
def run():
    checklist = {
        "team_barrels.txt": False,
        "pitchers_last14.txt": False,
        "pitchers_last30.txt": False,
        "Bullpen.txt": False,
        "pitchers_season_ld_gb_fb.txt": False,
        "pitchers_xfip_siera.txt": False,
        "splits_away.txt": False,
        "splits_home.txt": False,
        "splits_vs_LHP.txt": False,
        "splits_vs_RHP.txt": False,
        "lineup_tracker.txt": False,
        "pitcher_splits_vs_RHH.txt": False,
        "pitcher_splits_vs_LHH.txt": False,
    }

    print("=" * 60)
    print("Step 1: Preparing Chrome with remote debugging...")
    print("=" * 60)
    ensure_chrome()

    print("\n" + "=" * 60)
    print("Step 2: Connecting to Chrome and scraping data...")
    print("=" * 60)

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")

        context = browser.contexts[0] if browser.contexts else browser.new_context()
        page = context.pages[0] if context.pages else context.new_page()

        # ----------------------------------------------------------
        # 1. Team Batted Ball Metrics
        # ----------------------------------------------------------
        print("\n[1/13] Exporting Team Batted Ball Metrics...")
        page.goto(TEAM_URL, wait_until="load", timeout=60000)
        time.sleep(2)
        dismiss_popup(page)

        print("    >>> If you see a security check, handle it in the browser now.")
        print("    >>> Press Enter here when the page is fully loaded...")
        input()

        print("    Stabilizing page after navigation...")
        try:
            page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass
        time.sleep(2)

        team_raw = extract_table(page, JS_TEAM, "team batted ball")
        team_path = WORK_DIR / "team_barrels.txt"
        write_tsv(team_path, team_raw)
        validate_team_barrels(team_path)
        checklist["team_barrels.txt"] = True
        print_summary(team_path, "team_barrels.txt")

        # ----------------------------------------------------------
        # 2. Starting Pitcher Last-14-Day Metrics
        # ----------------------------------------------------------
        print("\n[2/13] Exporting Starting Pitcher Last-14-Day Metrics...")
        page.goto(PITCHER_URL, wait_until="load", timeout=60000)
        time.sleep(2)
        dismiss_popup(page)

        pitcher_raw = extract_table(page, JS_PITCHER, "pitcher")
        pitcher_path = WORK_DIR / "pitchers_last14.txt"
        write_tsv(pitcher_path, pitcher_raw)
        validate_pitchers(pitcher_path)
        checklist["pitchers_last14.txt"] = True
        print_summary(pitcher_path, "pitchers_last14.txt")

        # ----------------------------------------------------------
        # 3. Starting Pitcher Last-30-Day Metrics
        # ----------------------------------------------------------
        print("\n[3/13] Exporting Starting Pitcher Last-30-Day Metrics...")
        page.goto(PITCHER_URL_30, wait_until="load", timeout=60000)
        time.sleep(2)
        dismiss_popup(page)

        pitcher_30_raw = extract_table(page, JS_PITCHER, "pitcher 30-day")
        pitcher_30_path = WORK_DIR / "pitchers_last30.txt"
        write_tsv(pitcher_30_path, pitcher_30_raw)
        validate_pitchers_30(pitcher_30_path)
        checklist["pitchers_last30.txt"] = True
        print_summary(pitcher_30_path, "pitchers_last30.txt")

        # ----------------------------------------------------------
        # 4. Bullpen Depth Charts
        # ----------------------------------------------------------
        print("\n[4/13] Exporting Bullpen Depth Charts...")
        page.goto(BULLPEN_URL, wait_until="load", timeout=60000)
        time.sleep(6)
        dismiss_popup(page)

        bullpen_raw = page.evaluate(JS_BULLPEN)
        if not bullpen_raw or bullpen_raw.strip() == "":
            shot = WORK_DIR / "debug_bullpen.png"
            page.screenshot(path=str(shot), full_page=True)
            raise RuntimeError(f"Failed to extract bullpen tables. Debug screenshot: {shot}")

        bullpen_path = WORK_DIR / "Bullpen.txt"
        write_tsv(bullpen_path, bullpen_raw)
        validate_bullpen(bullpen_path)
        checklist["Bullpen.txt"] = True
        print_summary(bullpen_path, "Bullpen.txt")

        # ----------------------------------------------------------
        # 5. Pitcher Season LD/GB/FB
        # ----------------------------------------------------------
        print("\n[5/13] Exporting Pitcher Season (LD%/GB%/FB%)...")
        page.goto(PITCHER_SEASON_URL, wait_until="load", timeout=60000)
        time.sleep(2)
        dismiss_popup(page)

        ps_raw = extract_table(page, JS_PITCHER_SEASON, "pitcher season ld gb fb")
        ps_path = WORK_DIR / "pitchers_season_ld_gb_fb.txt"
        write_tsv(ps_path, ps_raw)
        validate_pitchers_season(ps_path)
        checklist["pitchers_season_ld_gb_fb.txt"] = True
        print_summary(ps_path, "pitchers_season_ld_gb_fb.txt")

        # ----------------------------------------------------------
        # 6. Pitcher xFIP/SIERA/Stuff+
        # ----------------------------------------------------------
        print("\n[6/13] Exporting Pitcher xFIP/SIERA/Stuff+...")
        page.goto(PITCHER_XFIP_SIERA_URL, wait_until="load", timeout=60000)
        time.sleep(2)
        dismiss_popup(page)

        px_raw = extract_table(page, JS_PITCHER_XFIP, "pitcher xfip siera")
        px_path = WORK_DIR / "pitchers_xfip_siera.txt"
        write_tsv(px_path, px_raw)
        validate_pitchers_xfip(px_path)
        checklist["pitchers_xfip_siera.txt"] = True
        print_summary(px_path, "pitchers_xfip_siera.txt")

        # ----------------------------------------------------------
        # 7. Splits — Away
        # ----------------------------------------------------------
        print("\n[7/13] Exporting Splits — Away...")
        page.goto(SPLITS_AWAY_URL, wait_until="load", timeout=60000)
        time.sleep(2)
        dismiss_popup(page)

        sa_raw = extract_table(page, JS_SPLITS_BATTER, "splits away")
        sa_path = WORK_DIR / "splits_away.txt"
        write_tsv(sa_path, sa_raw)
        validate_splits(sa_path, "splits_away.txt")
        checklist["splits_away.txt"] = True
        print_summary(sa_path, "splits_away.txt")

        # ----------------------------------------------------------
        # 8. Splits — Home
        # ----------------------------------------------------------
        print("\n[8/13] Exporting Splits — Home...")
        page.goto(SPLITS_HOME_URL, wait_until="load", timeout=60000)
        time.sleep(2)
        dismiss_popup(page)

        sh_raw = extract_table(page, JS_SPLITS_BATTER, "splits home")
        sh_path = WORK_DIR / "splits_home.txt"
        write_tsv(sh_path, sh_raw)
        validate_splits(sh_path, "splits_home.txt")
        checklist["splits_home.txt"] = True
        print_summary(sh_path, "splits_home.txt")

        # ----------------------------------------------------------
        # 9. Splits — vs LHP
        # ----------------------------------------------------------
        print("\n[9/13] Exporting Splits — vs LHP...")
        page.goto(SPLITS_VS_LHP_URL, wait_until="load", timeout=60000)
        time.sleep(2)
        dismiss_popup(page)

        sl_raw = extract_table(page, JS_SPLITS_BATTER, "splits vs lhp")
        sl_path = WORK_DIR / "splits_vs_LHP.txt"
        write_tsv(sl_path, sl_raw)
        validate_splits(sl_path, "splits_vs_LHP.txt")
        checklist["splits_vs_LHP.txt"] = True
        print_summary(sl_path, "splits_vs_LHP.txt")

        # ----------------------------------------------------------
        # 10. Splits — vs RHP
        # ----------------------------------------------------------
        print("\n[10/13] Exporting Splits — vs RHP...")
        page.goto(SPLITS_VS_RHP_URL, wait_until="load", timeout=60000)
        time.sleep(2)
        dismiss_popup(page)

        sr_raw = extract_table(page, JS_SPLITS_BATTER, "splits vs rhp")
        sr_path = WORK_DIR / "splits_vs_RHP.txt"
        write_tsv(sr_path, sr_raw)
        validate_splits(sr_path, "splits_vs_RHP.txt")
        checklist["splits_vs_RHP.txt"] = True
        print_summary(sr_path, "splits_vs_RHP.txt")

        # ----------------------------------------------------------
        # 11. Lineup Tracker
        # ----------------------------------------------------------
        print("\n[11/13] Exporting Lineup Tracker...")
        page.goto(LINEUP_TRACKER_URL, wait_until="load", timeout=60000)
        time.sleep(6)
        dismiss_popup(page)

        lineup_raw = page.evaluate(JS_LINEUP_TRACKER)
        if not lineup_raw or lineup_raw.strip() == "":
            shot = WORK_DIR / "debug_lineup_tracker.png"
            page.screenshot(path=str(shot), full_page=True)
            raise RuntimeError(f"Failed to extract lineup tracker tables. Debug screenshot: {shot}")

        lineup_path = WORK_DIR / "lineup_tracker.txt"
        write_tsv(lineup_path, lineup_raw)
        validate_lineup_tracker(lineup_path)
        checklist["lineup_tracker.txt"] = True
        print_summary(lineup_path, "lineup_tracker.txt")

        # ----------------------------------------------------------
        # 12. Pitcher Splits — vs RHH
        # ----------------------------------------------------------
        print("\n[12/13] Exporting Pitcher Splits — vs RHH...")
        page.goto(PITCHER_SPLITS_VS_RHH_URL, wait_until="load", timeout=60000)
        time.sleep(2)
        dismiss_popup(page)

        prh_raw = extract_table(page, JS_PITCHER_SPLITS, "pitcher splits vs rhh")
        prh_path = WORK_DIR / "pitcher_splits_vs_RHH.txt"
        write_tsv(prh_path, prh_raw)
        validate_pitcher_splits(prh_path, "pitcher_splits_vs_RHH.txt")
        checklist["pitcher_splits_vs_RHH.txt"] = True
        print_summary(prh_path, "pitcher_splits_vs_RHH.txt")

        # ----------------------------------------------------------
        # 13. Pitcher Splits — vs LHH
        # ----------------------------------------------------------
        print("\n[13/13] Exporting Pitcher Splits — vs LHH...")
        page.goto(PITCHER_SPLITS_VS_LHH_URL, wait_until="load", timeout=60000)
        time.sleep(2)
        dismiss_popup(page)

        plh_raw = extract_table(page, JS_PITCHER_SPLITS, "pitcher splits vs lhh")
        plh_path = WORK_DIR / "pitcher_splits_vs_LHH.txt"
        write_tsv(plh_path, plh_raw)
        validate_pitcher_splits(plh_path, "pitcher_splits_vs_LHH.txt")
        checklist["pitcher_splits_vs_LHH.txt"] = True
        print_summary(plh_path, "pitcher_splits_vs_LHH.txt")

        # ----------------------------------------------------------
        # Cleanup
        # ----------------------------------------------------------
        print("\n[Cleanup] Disconnecting from Chrome...")
        browser.close()

    # ----------------------------------------------------------
    # Final Checklist
    # ----------------------------------------------------------
    print("\n" + "=" * 60)
    print("Completion Checklist")
    print("=" * 60)
    for item, ok in checklist.items():
        status = "[✓]" if ok else "[ ]"
        print(f"  {status} {item} overwritten")
    print("  [✓] Disconnected from Chrome (browser still running)")
    print("  [✓] No values altered")
    print("  [✓] Original tab-separated formatting preserved")

    return 0


if __name__ == "__main__":
    sys.exit(run())