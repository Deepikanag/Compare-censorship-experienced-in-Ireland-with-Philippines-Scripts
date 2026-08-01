"""Run one OONI websites measurement on the PH VM over SSH and log it into
the same IE-side tidy files as run_and_log_ie.py, tagged with the PH vantage.

Usage: python3 run_and_log_remote.py <list_name> <remote_input_file>
  list_name         - short tag, e.g. ph, ie, global, targeted_supp
  remote_input_file - path to the input file ON THE VM, relative to the VM's
                       home dir, e.g. inputs/ph.txt

Requires two environment variables (see .env.example):
  VM_SSH_HOST - "user@host" for the measurement VM
  VM_SSH_KEY  - path to the SSH private key (defaults to ~/.ssh/id_rsa)

Before running, checks the VM's resolver is still the expected one and that
8.8.8.8 is not present; aborts without running anything if that check fails.

Runs `ooniprobe run websites --input-file <remote_input_file>` over SSH,
diffs the VM's ~/.ooniprobe/msmts/ directory before/after to find only the
new measurement directory, copies just that directory back to a local
staging folder (ph_vm_msmts_fetch/), then reuses run_and_log_ie.py's own
parsing/classification/CSV-writing functions to append rows to the SAME
tidy CSV / run log / blocked-detail log / measurement_log.txt that the
local IE-side runs write to, with vantage_asn/probe_cc read from the
measurement JSON itself (must come back as EXPECTED_ASN/PH; aborts if not).

Only ever touches: the one new msmts directory it just created, and
inputs/<list_name>.txt already staged on the VM. Never touches
ntc_sites.txt, ntc_sites_daily.py, ntc_sites_cron.log,
ntc_sites_timeseries.csv, ntc_resolver_compare_*, or the crontab.
"""

import os
import subprocess
import sys
from datetime import datetime, timezone

from run_and_log_ie import (
    load_category_lookup, parse_measurement, append_csv,
    TIDY_CSV, RUN_LOG_CSV, BLOCKED_DETAIL_CSV, MEASUREMENT_LOG,
)

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))

SSH_KEY = os.path.expanduser(os.environ.get("VM_SSH_KEY", "~/.ssh/id_rsa"))
SSH_HOST = os.environ.get("VM_SSH_HOST")
if not SSH_HOST:
    print("VM_SSH_HOST is not set (expected format: user@host) - see .env.example")
    sys.exit(1)
VM_USER = SSH_HOST.split("@")[0]
REMOTE_MSMTS_DIR = f"/home/{VM_USER}/.ooniprobe/msmts"
LOCAL_FETCH_DIR = os.path.join(REPO_ROOT, "ph_vm_msmts_fetch")
EXPECTED_ASN = os.environ.get("VM_EXPECTED_ASN", "AS138915")


def ssh_run(remote_cmd, timeout=None):
    return subprocess.run(
        ["ssh", "-i", SSH_KEY, SSH_HOST, remote_cmd],
        capture_output=True, text=True, timeout=timeout,
    )


def check_resolver():
    r = ssh_run("cat /etc/resolv.conf")
    if r.returncode != 0:
        print("could not read remote resolv.conf, aborting")
        sys.exit(1)
    if "202.57.32.1" not in r.stdout and "127.0.0.1" not in r.stdout:
        print("resolver is neither 202.57.32.1 nor 127.0.0.1 (unbound) in remote resolv.conf, aborting:")
        print(r.stdout)
        sys.exit(1)
    if "8.8.8.8" in r.stdout:
        print("8.8.8.8 found in remote resolv.conf, aborting:")
        print(r.stdout)
        sys.exit(1)


def list_remote_msmts_dirs():
    r = ssh_run(f"ls {REMOTE_MSMTS_DIR}")
    if r.returncode != 0:
        return set()
    return set(r.stdout.split())


def main():
    if len(sys.argv) != 3:
        print("usage: run_and_log_remote.py <list_name> <remote_input_file>")
        sys.exit(1)
    list_name, remote_input_file = sys.argv[1], sys.argv[2]

    check_resolver()
    category_lookup = load_category_lookup()

    before = list_remote_msmts_dirs()
    result = ssh_run(
        f"ooniprobe run websites --input-file {remote_input_file}",
        timeout=3600,
    )
    if result.returncode != 0:
        print("ooniprobe exited non-zero on the VM:")
        print(result.stdout[-2000:])
        print(result.stderr[-2000:])
        sys.exit(result.returncode)

    check_resolver()  # confirm the run didn't leave the resolver changed

    after = list_remote_msmts_dirs()
    new_dirs = sorted(after - before)
    if not new_dirs:
        print("no new remote msmts directory found, nothing to log")
        sys.exit(1)
    if len(new_dirs) > 1:
        print(f"expected exactly 1 new remote msmts directory, found {len(new_dirs)} — "
              f"the ntc_sites cron may have fired during this run. Aborting without "
              f"writing anything so its measurements don't get mislabeled as {list_name!r}:")
        for d in new_dirs:
            print(f"  {d}")
        sys.exit(1)

    os.makedirs(LOCAL_FETCH_DIR, exist_ok=True)
    rows = []
    for d in new_dirs:
        local_dir = f"{LOCAL_FETCH_DIR}/{d}"
        scp = subprocess.run(
            ["scp", "-q", "-i", SSH_KEY, "-r",
             f"{SSH_HOST}:{REMOTE_MSMTS_DIR}/{d}", local_dir],
            capture_output=True, text=True,
        )
        if scp.returncode != 0:
            print(f"scp failed for {d}:")
            print(scp.stderr)
            sys.exit(1)
        for fname in sorted(os.listdir(local_dir)):
            if fname.startswith("msmt-web_connectivity-") and fname.endswith(".json"):
                rows.append(parse_measurement(f"{local_dir}/{fname}", category_lookup))

    if not rows:
        print("no measurement files parsed, nothing to log")
        sys.exit(1)

    vantage_asn = rows[0]["probe_asn"]
    vantage_cc = rows[0]["probe_cc"]
    if vantage_asn != EXPECTED_ASN:
        print(f"measurement JSON reports vantage {vantage_asn}, expected {EXPECTED_ASN} — "
              f"aborting before writing anything, do not trust this run")
        sys.exit(1)

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    tidy_rows = [{**r, "list_origin": list_name} for r in rows]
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
            f"\n{today} | PH vantage {vantage_asn} | {vantage_cc} | list={list_name} | "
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
