#!/usr/bin/env python3
"""Daily NTC-sites OONI run: executes the web_connectivity test against
inputs/ntc_sites.txt, saves a dated raw log, and appends one row per URL
to a running time-series CSV. Intended to run via cron once per day."""
import subprocess, json, csv, os, datetime

HOME = os.path.expanduser("~")
INPUT_FILE = f"{HOME}/inputs/ntc_sites.txt"
TS_CSV = f"{HOME}/ntc_sites_timeseries.csv"
LOG_DIR = f"{HOME}/ntc_logs"
os.makedirs(LOG_DIR, exist_ok=True)

date_str = datetime.date.today().isoformat()
raw_log_path = f"{LOG_DIR}/ntc_sites_{date_str}.log"

# category codes as assigned in citizenlab/test-lists ph.csv at the time
# ntc_sites.txt was built (2026-07-09) - kept static so the time series
# stays comparable even if upstream categories are edited later.
CATEGORY = {
  "https://www.bulatlat.com/": "NEWS",
  "https://www.cpp.ph/": "MILX",
  "https://josemariasison.com/": "MILX",
  "https://pinoyweekly.org/": "NEWS",
  "https://liberation.ndfp.info/": "MILX",
  "https://hiyaw.org/": "POLR",
  "https://prwcinfo.wordpress.com/": "MILX",
  "https://rctundfp.wordpress.com/": "MILX",
  "https://compatriotsndf.wordpress.com/": "MILX",
  "https://saveourschoolsnetwork.wordpress.com/": "HUMR",
  "https://umapilipinas.wordpress.com/": "POLR",
  "https://ruralmissionaries.wordpress.com/": "REL",
  "https://rmp-national.weebly.com/": "HUMR",
  "https://pamalakayaweb.wordpress.com/": "POLR",
  "https://amihanwomen.org/": "HUMR",
  "https://peoplesstruggle.org/": "POLR",
  "https://www.counterpunch.org/": "NEWS",
  "https://iacenter.org/": "POLR",
  "https://monthlyreview.org/": "NEWS",
  "https://peoples-march.blogspot.com/": "POLR",
  "https://blog-by-taga-ilog-news.blogspot.com/": "NEWS",
  "http://partisan-news.blogspot.com/": "POLR",
  "https://bagongalyansangmakabayan.org/": "POLR",
  "https://peopleoverprofit.online/": "POLR",
}

proc = subprocess.run(
    ["ooniprobe", "run", "websites", "--input-file", INPUT_FILE,
     "--batch", "--no-collector"],
    capture_output=True, text=True
)
with open(raw_log_path, "w") as f:
    f.write(proc.stdout)
    f.write(proc.stderr)

rows = []
current_url = None
current_blocking = None
for line in (proc.stdout + proc.stderr).splitlines():
    try:
        rec = json.loads(line)
    except json.JSONDecodeError:
        continue
    msg = rec.get("message", "")
    if msg.startswith("processing input:"):
        current_url = msg.split("processing input:", 1)[1].strip()
        current_blocking = None
    elif msg.startswith("Blocking:"):
        current_blocking = msg.split("Blocking:", 1)[1].strip()
    elif msg.startswith("Accessible:"):
        accessible = msg.split("Accessible:", 1)[1].strip()
        if current_url:
            rows.append((date_str, current_url,
                         CATEGORY.get(current_url, "UNKNOWN"),
                         current_blocking, accessible))

file_exists = os.path.isfile(TS_CSV)
with open(TS_CSV, "a", newline="") as f:
    w = csv.writer(f)
    if not file_exists:
        w.writerow(["date", "url", "category", "blocking", "accessible"])
    w.writerows(rows)

print(f"{date_str}: {len(rows)} rows appended to {TS_CSV}")
