"""Throttled version of run_and_log_remote.py for large lists (global, targeted_supp)
that overloaded the PH VM's local resolver (202.57.32.1) on 2026-07-10 when run
as one unbatched ooniprobe call (570 URLs fired in ~9.5 min, 226 came back
undetermined -- see logs/QUARANTINE.md).

Usage:
  python3 throttled_remote_run.py <list_name> <remote_input_file>
      [--batch-size N] [--delay SECONDS] [--dry-run] [--max-batches N]
      [--start-batch N]

  list_name         - short tag, e.g. global, targeted_supp
  remote_input_file - path to the input file ON THE VM, e.g. inputs/global.txt

Splits the remote input file into batches of --batch-size URLs (default 5)
and runs one `ooniprobe run websites --input-file <batch_file>` per batch
over SSH, sleeping --delay seconds (default 60) BETWEEN batches. The batch
size itself is the primary throttle: ooniprobe has no per-measurement pacing
flag, and it fires a batch's queries as a burst, so a small batch keeps each
burst small. The delay then keeps consecutive bursts from landing back to
back. A first attempt at this (batch_size=20, delay=90s) was rejected because
a 20-query burst is roughly the same shock to the resolver as the original
unbatched run, just chopped into pieces -- the delay between batches doesn't
shrink the burst itself.

Per-batch duration is NOT measured in advance. It is estimated in --dry-run
output using the one empirical data point available: the quarantined
2026-07-10 run averaged 570 queries / 570s = 1 query/sec. That figure was an
aggregate over one giant burst, not a per-small-batch measurement, so it is
labeled as an estimate, not a fact. Every real batch prints its own actual
measured elapsed time as it runs, so the estimate can be checked against
reality from the first batch onward.

--dry-run: fetches the real remote input file (read-only) to get an exact
URL count, prints the full batch plan, the estimated per-batch duration, the
estimated effective queries-per-second and total wall-clock runtime -- and
never calls ooniprobe. --max-batches caps how many batches actually execute
in a REAL run (useful for a short calibration run before committing to the
full list); the plan for every batch is still printed. Real full runs should
not pass --max-batches.

--start-batch N: skip real execution of batches before N (1-indexed) --
used to resume after a --max-batches calibration slice without
re-measuring the URLs the calibration already covered for real.

Only ever touches: batch files written to inputs/_throttle_batches/ on the
VM, and the one new msmts directory each batch invocation creates. Never
touches ntc_sites.txt, ntc_sites_daily.py, ntc_sites_cron.log,
ntc_sites_timeseries.csv, ntc_resolver_compare_*, or the crontab.
"""

import argparse
import os
import subprocess
import sys
import time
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
REMOTE_BATCH_DIR = f"/home/{VM_USER}/inputs/_throttle_batches"
LOCAL_FETCH_DIR = os.path.join(REPO_ROOT, "ph_vm_msmts_fetch")
EXPECTED_ASN = os.environ.get("VM_EXPECTED_ASN", "AS138915")

# Sole empirical data point available: the quarantined 2026-07-10 global run,
# 570 queries fired in ~570s. Used only to estimate a per-batch duration for
# the dry-run report -- it is an aggregate-burst rate, not a validated
# per-query rate, so treat the dry-run numbers below as an estimate to be
# confirmed by the first real batch's measured elapsed time.
EMPIRICAL_SECONDS_PER_QUERY = 1.0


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
    if "202.57.32.1" not in r.stdout:
        print("resolver 202.57.32.1 not found in remote resolv.conf, aborting:")
        print(r.stdout)
        sys.exit(1)
    if "8.8.8.8" in r.stdout:
        print("8.8.8.8 found in remote resolv.conf, aborting:")
        print(r.stdout)
        sys.exit(1)


def fetch_remote_urls(remote_input_file):
    r = ssh_run(f"cat {remote_input_file}")
    if r.returncode != 0:
        print(f"could not read {remote_input_file} on VM:")
        print(r.stderr)
        sys.exit(1)
    urls = [line for line in r.stdout.splitlines() if line.strip()]
    if not urls:
        print(f"{remote_input_file} read but contained no URLs, aborting")
        sys.exit(1)
    return urls


def make_batches(urls, batch_size):
    return [urls[i:i + batch_size] for i in range(0, len(urls), batch_size)]


def list_remote_msmts_dirs():
    r = ssh_run(f"ls {REMOTE_MSMTS_DIR}")
    if r.returncode != 0:
        return set()
    return set(r.stdout.split())


def print_plan(list_name, n_urls, batch_size, n_batches, delay, mode_label):
    est_batch_duration = batch_size * EMPIRICAL_SECONDS_PER_QUERY
    cycle = est_batch_duration + delay
    effective_qps = batch_size / cycle
    seconds_per_query = 1.0 / effective_qps
    total_runtime = n_batches * cycle - delay  # no trailing sleep after last batch

    print(f"list={list_name} n_urls={n_urls} batch_size={batch_size} "
          f"n_batches={n_batches} delay_between_batches={delay}s (mode={mode_label})")
    print(f"estimated per-batch duration: {est_batch_duration:.1f}s "
          f"(estimate only -- {batch_size} x {EMPIRICAL_SECONDS_PER_QUERY:.1f}s/query, "
          f"the 2026-07-10 incident's aggregate rate; NOT a measured per-batch figure)")
    print(f"estimated effective rate: {effective_qps:.4f} queries/sec "
          f"(~1 query per {seconds_per_query:.1f}s, averaged over the whole run)")
    print(f"estimated total wall-clock runtime: {total_runtime:.0f}s "
          f"(~{total_runtime / 60:.1f} min / ~{total_runtime / 3600:.2f} hr)")
    print("first real batch will print its own measured elapsed time, "
          "so this estimate can be checked against reality immediately.")


def run_one_batch(list_name, batch_index, batch_urls):
    """Writes the batch to the VM, runs ooniprobe on just this batch (one
    foreground call, blocking until it finishes), fetches and parses the
    resulting measurement directory. Returns (rows, elapsed_seconds)."""
    remote_batch_file = f"{REMOTE_BATCH_DIR}/{list_name}_batch{batch_index:03d}.txt"
    ssh_run(f"mkdir -p {REMOTE_BATCH_DIR}")
    batch_content = "\n".join(batch_urls) + "\n"
    write = subprocess.run(
        ["ssh", "-i", SSH_KEY, SSH_HOST, f"cat > {remote_batch_file}"],
        input=batch_content, capture_output=True, text=True,
    )
    if write.returncode != 0:
        print(f"failed to write batch file {remote_batch_file} on VM:")
        print(write.stderr)
        sys.exit(1)

    check_resolver()
    before = list_remote_msmts_dirs()
    t0 = time.time()
    result = ssh_run(f"ooniprobe run websites --input-file {remote_batch_file}", timeout=600)
    elapsed = time.time() - t0
    if result.returncode != 0:
        print(f"ooniprobe exited non-zero on batch {batch_index}:")
        print(result.stdout[-2000:])
        print(result.stderr[-2000:])
        sys.exit(result.returncode)
    check_resolver()

    after = list_remote_msmts_dirs()
    new_dirs = sorted(after - before)
    if not new_dirs:
        print(f"no new remote msmts directory found for batch {batch_index}, aborting")
        sys.exit(1)
    if len(new_dirs) > 1:
        print(f"expected exactly 1 new remote msmts directory for batch {batch_index}, "
              f"found {len(new_dirs)} -- the ntc_sites cron may have fired mid-batch. "
              f"Aborting without writing anything so its measurements don't get mislabeled:")
        for d in new_dirs:
            print(f"  {d}")
        sys.exit(1)

    category_lookup = load_category_lookup()
    os.makedirs(LOCAL_FETCH_DIR, exist_ok=True)
    rows = []
    for d in new_dirs:
        local_dir = f"{LOCAL_FETCH_DIR}/{d}"
        scp = subprocess.run(
            ["scp", "-q", "-i", SSH_KEY, "-r", f"{SSH_HOST}:{REMOTE_MSMTS_DIR}/{d}", local_dir],
            capture_output=True, text=True,
        )
        if scp.returncode != 0:
            print(f"scp failed for {d}:")
            print(scp.stderr)
            sys.exit(1)
        for fname in sorted(os.listdir(local_dir)):
            if fname.startswith("msmt-web_connectivity-") and fname.endswith(".json"):
                rows.append(parse_measurement(f"{local_dir}/{fname}", category_lookup))
    return rows, elapsed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("list_name")
    ap.add_argument("remote_input_file")
    ap.add_argument("--batch-size", type=int, default=5)
    ap.add_argument("--delay", type=float, default=60.0,
                     help="seconds to sleep BETWEEN batches")
    ap.add_argument("--dry-run", action="store_true",
                     help="print the batch plan and estimated pacing; never call ooniprobe")
    ap.add_argument("--max-batches", type=int, default=None,
                     help="in a REAL run, execute only the first N batches for real "
                          "(calibration), printing the rest of the plan without running it. "
                          "Do not pass this for a full real run.")
    ap.add_argument("--start-batch", type=int, default=1,
                     help="1-indexed batch number to resume real execution from; batches "
                          "before this are skipped (not re-measured), e.g. after a prior "
                          "--max-batches calibration slice.")
    args = ap.parse_args()

    urls = fetch_remote_urls(args.remote_input_file)
    batches = make_batches(urls, args.batch_size)
    n = len(urls)
    covered = sum(len(b) for b in batches)
    if covered != n:
        print(f"BATCH COVERAGE MISMATCH: batches cover {covered}, list has {n} -- aborting")
        sys.exit(1)

    mode_label = "DRY-RUN, no ooniprobe calls" if args.dry_run else "REAL"
    print_plan(args.list_name, n, args.batch_size, len(batches), args.delay, mode_label)
    print(f"last batch size={len(batches[-1])} "
          f"({'partial batch' if len(batches[-1]) != args.batch_size else 'full batch'})")
    print()

    if args.dry_run:
        return

    check_resolver()
    print("resolver confirmed 202.57.32.1, no 8.8.8.8 -- proceeding")
    print()

    running_total = 0
    all_rows = []
    for i, batch in enumerate(batches, 1):
        lo = running_total + 1
        running_total += len(batch)
        hi = running_total
        before_start = i < args.start_batch
        past_max = args.max_batches is not None and i > args.max_batches
        executing = not before_start and not past_max
        if before_start:
            tag = "  [not executed -- before --start-batch, already measured]"
        elif past_max:
            tag = "  [not executed -- past --max-batches]"
        else:
            tag = ""
        print(f"batch {i}/{len(batches)}: urls {lo}-{hi} (n={len(batch)}){tag}")

        if not executing:
            continue

        rows, elapsed = run_one_batch(args.list_name, i, batch)
        vantage_asn = rows[0]["probe_asn"] if rows else None
        if rows and vantage_asn != EXPECTED_ASN:
            print(f"batch {i} reports vantage {vantage_asn}, expected {EXPECTED_ASN} -- "
                  f"aborting without writing this batch, do not trust it")
            sys.exit(1)

        # checkpoint: append this batch's rows to the tidy CSV immediately,
        # so a mid-run SSH drop after this point loses nothing already measured
        tidy_rows = [{**r, "list_origin": args.list_name} for r in rows]
        append_csv(
            TIDY_CSV,
            ["input", "accessible", "blocking", "signal", "category_code",
             "list_origin", "probe_asn", "probe_cc", "test_start_time", "resolver"],
            tidy_rows,
        )
        all_rows.extend(rows)
        print(f"  batch {i} done: {len(rows)} measurements, {elapsed:.1f}s actual elapsed "
              f"({len(rows) / elapsed:.3f} queries/sec this batch) -- checkpointed to {TIDY_CSV}")

        if i < len(batches):
            print(f"  sleeping {args.delay}s before next batch...")
            time.sleep(args.delay)

    if not all_rows:
        print("no batches executed for real, nothing to summarise")
        return

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    vantage_asn = all_rows[0]["probe_asn"]
    vantage_cc = all_rows[0]["probe_cc"]
    n_accessible = sum(1 for r in all_rows if r["accessible"] is True)
    n_blocked = sum(1 for r in all_rows if r["accessible"] is False)
    n_undetermined = sum(1 for r in all_rows if r["accessible"] is None)

    append_csv(
        RUN_LOG_CSV,
        ["date", "vantage_asn", "probe_cc", "list", "n_urls", "n_accessible",
         "n_blocked", "n_undetermined", "notes"],
        [{
            "date": today, "vantage_asn": vantage_asn, "probe_cc": vantage_cc,
            "list": args.list_name, "n_urls": len(all_rows),
            "n_accessible": n_accessible, "n_blocked": n_blocked,
            "n_undetermined": n_undetermined,
            "notes": f"throttled re-run, batch_size={args.batch_size}, delay={args.delay}s",
        }],
    )

    blocked_rows = [
        {
            "date": today, "vantage_asn": vantage_asn, "list": args.list_name,
            "url": r["input"], "category_code": r["category_code"],
            "blocking_type": r["blocking"] if r["accessible"] is False else "undetermined",
            "signal": r["signal"],
        }
        for r in all_rows if r["accessible"] is not True
    ]
    if blocked_rows:
        append_csv(
            BLOCKED_DETAIL_CSV,
            ["date", "vantage_asn", "list", "url", "category_code", "blocking_type", "signal"],
            blocked_rows,
        )

    with open(MEASUREMENT_LOG, "a", encoding="utf-8") as f:
        f.write(
            f"\n{today} | PH vantage {vantage_asn} | {vantage_cc} | list={args.list_name} "
            f"(throttled, batch_size={args.batch_size}, delay={args.delay}s) | "
            f"n={len(all_rows)} | accessible={n_accessible} blocked={n_blocked} undetermined={n_undetermined}"
        )
        if blocked_rows:
            for b in blocked_rows:
                f.write(f"\n  {b['blocking_type'].upper()}: {b['url']} [{b['signal']}]")

    print()
    print(f"summary: list={args.list_name} vantage={vantage_asn} n={len(all_rows)} "
          f"accessible={n_accessible} blocked={n_blocked} undetermined={n_undetermined}")


if __name__ == "__main__":
    main()
