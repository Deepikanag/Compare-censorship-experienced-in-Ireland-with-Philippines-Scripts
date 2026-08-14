# Ireland vs Philippines internet censorship measurement

Measurement scripts for a dissertation comparing internet censorship between
Ireland and the Philippines, using the OONI (Open Observatory of Network
Interference) Probe CLI's Web Connectivity test. The study measures a fixed
set of URL lists from five network vantage points (two Irish fixed-line
networks, one Irish mobile network, one Irish public wifi network, and one
Philippine datacentre VM) and compares blocking outcomes by category and by
network.

URL lists are drawn from the [Citizen Lab test-lists
project](https://github.com/citizenlab/test-lists), the same curated list
OONI Probe itself uses by default (confirmed against OONI's check-in API).

## What each script does

| Script | Purpose |
|---|---|
| `build_inputs.py` | Filters the Citizen Lab global/IE/PH lists down to a fixed set of locked categories and writes the resulting URL lists to `inputs/`. |
| `build_targeted_supp.py` | Builds a smaller supplementary list covering categories outside the locked set, kept separate from the main comparison. |
| `run_and_log_ie.py` | Runs one measurement list locally via `ooniprobe`, parses OONI's raw output, classifies each blocked/undetermined URL by layer and cause, and appends the result to the shared CSV/log files. |
| `run_and_log_remote.py` | Same as above, but runs the measurement on a remote vantage over SSH (used for the Philippines-side datacentre VM). Checks the remote resolver configuration before running and aborts if it looks wrong. |
| `throttled_remote_run.py` | A batched/rate-limited variant of the remote runner, for large lists on a vantage whose resolver can't handle a large burst of queries at once. |
| `ntc_sites_daily.py` | Runs a fixed list of Philippines NTC-flagged sites once a day (intended for a cron job) and appends the result to a running time-series file, to distinguish a persistent block from a one-off failure. |
| `ooni_explorer_residential_compare.csv` | Aggregate OONI archive counts for the 24 NTC-listed sites across four Philippine consumer networks, in two windows. Its companion `ooni_control_baseline_compare.csv` holds the matched apolitical control set on the same networks and windows. |

## How the input lists are built

1. Clone [`citizenlab/test-lists`](https://github.com/citizenlab/test-lists)
   as a sibling directory of this repo (or set `TEST_LISTS_DIR`, see
   `.env.example`).
2. Run `python3 build_inputs.py` to produce the category-filtered global/IE/PH
   lists under `inputs/`.
3. Run `python3 build_targeted_supp.py` to produce the supplementary list.

## Running a measurement

Local vantage:
```
python3 run_and_log_ie.py <list_name> inputs/<list_name>.txt
```

Remote vantage (set `VM_SSH_HOST` and optionally `VM_SSH_KEY` first — see
`.env.example`):
```
python3 run_and_log_remote.py <list_name> inputs/<list_name>.txt
```

Every run appends to the same set of shared files: a per-URL tidy record, a
per-run summary log, a blocked/undetermined-URL detail log, and a plain-text
measurement log — so results from every vantage and every list land in one
consistent set of tables.

## Data

The `data/` directory contains the processed measurement tables the dissertation
draws on, so the results can be checked independently:

| File | What it is |
|---|---|
| `ie_measurements_tidy.csv` | Per-URL outcome for every Irish measurement (one row per URL per vantage per run): accessibility, blocking type, category, vantage ASN, and resolver. |
| `ie_run_log_blocked_detail.csv` | Per-URL detail for the blocked and undetermined cases, with the corrected classification applied and the original value retained for audit. |
| `ie_run_log.csv` | Per-run summary log across the Irish vantages. |
| `ntc_sites_timeseries.csv` | Daily datacentre-vantage measurements of the NTC-flagged sites across the collection window. |
| `ntc_resolver_compare_119.93.198.69_2026-07-09.csv` | One-day comparison of the NTC sites against an in-country PLDT resolver. |
| `ooni_control_baseline_compare.csv` | Baseline comparison against OONI control data. |

### A note on IP addresses

Resolver addresses that identify a private subscriber connection (the home,
mobile and public-Wi-Fi vantages) have been replaced with RFC1918 private
addresses (`10.0.0.0`, `10.0.0.1`, `10.0.0.2`) in `ie_measurements_tidy.csv`.
Addresses that are part of the reported findings (DNS-hijack redirect targets in
the `signal` column) and infrastructure that is disclosed in the dissertation
itself (the datacentre-vantage resolver `202.57.32.1`, the academic-network
resolver `134.226.251.229`, which serves an institution rather than a
subscriber line, and the surveyed PLDT resolver `119.93.198.69`) are retained
unchanged. Raw OONI measurement archives
and per-run operational logs are not published; they are held with the
dissertation materials.
