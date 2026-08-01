"""Run one OONI websites measurement and log it into the IE-side tidy files.

Usage: python3 run_and_log_ie.py <list_name> <input_file>
  list_name  - short tag for which list this is, e.g. ie, ph, global, priority_check
  input_file - path passed to "ooniprobe run websites --input-file <input_file>"

For each measurement produced by the run, this script:
  1. reads the raw per-measurement JSON OONI wrote under ~/.ooniprobe/msmts/
  2. works out the OONI blocking type and, for blocked URLs, a short signal
     string describing where the anomaly showed up (DNS answer, TCP connect,
     TLS handshake, or HTTP body/status/title mismatch)
  3. looks up the URL's citizenlab category code
  4. appends one row per URL to ie_measurements_tidy.csv, one summary row to
     ie_run_log.csv, one row per blocked URL to ie_run_log_blocked_detail.csv,
     and one line to measurement_log.txt

Does not touch any PH-side file.
"""

import csv
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

DISSERT = os.path.dirname(os.path.abspath(__file__))
MSMTS_DIR = os.path.expanduser("~/.ooniprobe/msmts")
TEST_LISTS_DIR = os.environ.get(
    "TEST_LISTS_DIR", os.path.join(DISSERT, "..", "test-lists", "lists")
)
CATEGORY_SOURCES = [
    os.path.join(TEST_LISTS_DIR, "global.csv"),
    os.path.join(TEST_LISTS_DIR, "ie.csv"),
    os.path.join(TEST_LISTS_DIR, "ph.csv"),
]

TIDY_CSV = f"{DISSERT}/ie_measurements_tidy.csv"
RUN_LOG_CSV = f"{DISSERT}/ie_run_log.csv"
BLOCKED_DETAIL_CSV = f"{DISSERT}/ie_run_log_blocked_detail.csv"
MEASUREMENT_LOG = f"{DISSERT}/measurement_log.txt"


def load_category_lookup():
    lookup = {}
    for path in CATEGORY_SOURCES:
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                lookup[row["url"].rstrip("/")] = row["category_code"]
    return lookup


def list_msmts_dirs():
    return set(os.listdir(MSMTS_DIR)) if os.path.isdir(MSMTS_DIR) else set()


def run_ooniprobe(input_file):
    before = list_msmts_dirs()
    result = subprocess.run(
        ["ooniprobe", "run", "websites", "--input-file", input_file],
        capture_output=True, text=True,
    )
    after = list_msmts_dirs()
    new_dirs = sorted(after - before)
    return result, new_dirs


def classify_signal(tk):
    blocking = tk.get("blocking")
    if not blocking:
        # OONI leaves accessible/blocking as null when it cannot reach a
        # confident verdict (e.g. an ambiguous DNS or TLS failure). Still
        # surface the raw failure reason so the row is not silently blank.
        parts = []
        dns_fail = tk.get("dns_experiment_failure")
        if dns_fail:
            parts.append(dns_fail)
        http_fail = tk.get("http_experiment_failure")
        if http_fail:
            parts.append(http_fail)
        return blocking, " + ".join(parts)
    parts = []
    if blocking == "dns":
        consistency = tk.get("dns_consistency")
        if consistency:
            parts.append(f"DNS {consistency}")
        failure = tk.get("dns_experiment_failure")
        if failure:
            parts.append(failure)
        else:
            ips = set()
            for q in (tk.get("queries") or []):
                for a in (q.get("answers") or []):
                    ip = a.get("ipv4") or a.get("ipv6")
                    if ip:
                        ips.add(ip)
            if ips:
                parts.append("resolved " + ",".join(sorted(ips)))
        for t in (tk.get("tls_handshakes") or []):
            if t.get("failure"):
                parts.append(t["failure"])
                break
    elif blocking == "tcp_ip":
        for t in (tk.get("tcp_connect") or []):
            status = t.get("status") or {}
            if not status.get("success"):
                parts.append(status.get("failure") or "tcp_connect_failed")
                break
    elif blocking == "http-failure":
        failure = tk.get("http_experiment_failure")
        if failure:
            parts.append(failure)
    elif blocking == "http-diff":
        for key in ["body_length_match", "status_code_match", "headers_match", "title_match"]:
            if tk.get(key) is False:
                parts.append(f"{key}=False")
        prop = tk.get("body_proportion")
        if prop is not None:
            parts.append(f"body_proportion={prop}")
    return blocking, " + ".join(parts) if parts else str(blocking)


def parse_measurement(path, category_lookup):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    tk = d.get("test_keys", {})
    blocking, signal = classify_signal(tk)
    url = d.get("input", "")
    category = category_lookup.get(url.rstrip("/"), "UNKNOWN")
    return {
        "input": url,
        "accessible": tk.get("accessible"),
        "blocking": blocking if blocking else "",
        "signal": signal,
        "category_code": category,
        "probe_asn": d.get("probe_asn"),
        "probe_cc": d.get("probe_cc"),
        "test_start_time": d.get("measurement_start_time"),
        "resolver": tk.get("client_resolver"),
    }


def append_csv(path, fieldnames, rows):
    exists = os.path.isfile(path)
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not exists:
            writer.writeheader()
        for row in rows:
            writer.writerow(row)


def main():
    if len(sys.argv) != 3:
        print("usage: run_and_log_ie.py <list_name> <input_file>")
        sys.exit(1)
    list_name, input_file = sys.argv[1], sys.argv[2]

    category_lookup = load_category_lookup()
    result, new_dirs = run_ooniprobe(input_file)
    if result.returncode != 0:
        print("ooniprobe exited non-zero:")
        print(result.stdout[-2000:])
        print(result.stderr[-2000:])
        sys.exit(result.returncode)
    if not new_dirs:
        print("no new msmts directory found, nothing to log")
        sys.exit(1)

    rows = []
    for d in new_dirs:
        dir_path = f"{MSMTS_DIR}/{d}"
        for fname in sorted(os.listdir(dir_path)):
            if fname.startswith("msmt-web_connectivity-") and fname.endswith(".json"):
                rows.append(parse_measurement(f"{dir_path}/{fname}", category_lookup))

    if not rows:
        print("no measurement files parsed, nothing to log")
        sys.exit(1)

    vantage_asn = rows[0]["probe_asn"]
    vantage_cc = rows[0]["probe_cc"]
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    tidy_rows = []
    for r in rows:
        tidy_rows.append({**r, "list_origin": list_name})
    append_csv(
        TIDY_CSV,
        ["input", "accessible", "blocking", "signal", "category_code",
         "list_origin", "probe_asn", "probe_cc", "test_start_time", "resolver"],
        tidy_rows,
    )

    n_accessible = sum(1 for r in rows if r["accessible"] is True)
    n_blocked = sum(1 for r in rows if r["accessible"] is False)
    n_undetermined = sum(1 for r in rows if r["accessible"] is None)
    append_csv(
        RUN_LOG_CSV,
        ["date", "vantage_asn", "probe_cc", "list", "n_urls", "n_accessible", "n_blocked", "n_undetermined", "notes"],
        [{
            "date": today, "vantage_asn": vantage_asn, "probe_cc": vantage_cc,
            "list": list_name, "n_urls": len(rows),
            "n_accessible": n_accessible, "n_blocked": n_blocked,
            "n_undetermined": n_undetermined,
        }],
    )

    # covers both confirmed blocks (accessible False) and cases OONI left
    # undetermined (accessible None, e.g. an ambiguous DNS/TLS failure)
    blocked_rows = [
        {
            "date": today, "vantage_asn": vantage_asn, "list": list_name,
            "url": r["input"], "category_code": r["category_code"],
            "blocking_type": r["blocking"] if r["accessible"] is False else "undetermined",
            "signal": r["signal"],
        }
        for r in rows if r["accessible"] is not True
    ]
    if blocked_rows:
        append_csv(
            BLOCKED_DETAIL_CSV,
            ["date", "vantage_asn", "list", "url", "category_code", "blocking_type", "signal"],
            blocked_rows,
        )

    with open(MEASUREMENT_LOG, "a", encoding="utf-8") as f:
        f.write(
            f"\n{today} | IE vantage {vantage_asn} | {vantage_cc} | list={list_name} | "
            f"n={len(rows)} | accessible={n_accessible} blocked={n_blocked} undetermined={n_undetermined}"
        )
        if blocked_rows:
            for b in blocked_rows:
                f.write(f"\n  {b['blocking_type'].upper()}: {b['url']} [{b['signal']}]")

    print(f"list={list_name} vantage={vantage_asn} n={len(rows)} accessible={n_accessible} blocked={n_blocked} undetermined={n_undetermined}")
    if blocked_rows:
        for b in blocked_rows:
            print(f"  {b['blocking_type'].upper()}: {b['url']} [{b['signal']}]")


if __name__ == "__main__":
    main()
