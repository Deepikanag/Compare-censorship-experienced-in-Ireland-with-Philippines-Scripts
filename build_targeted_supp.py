"""Build the targeted supplementary list: categories outside the locked 8,
kept separate from the matrix inputs, to see if any are worth promoting later.

Reads global.csv (and ph.csv where present) from citizenlab test-lists, keeps
only rows in the 5 target categories, dedupes by URL, drops thepiratebay.org
(already covered by inputs/ie_priority_check.txt), and takes up to 12 URLs
per category. Writes inputs/targeted_supp.txt (real category_code preserved,
looked up by run_and_log_ie.py the same way as the locked-8 lists).

Does not read or write build_inputs.py, ie.txt, ph.txt, global.txt, or
ie_priority_check.txt.
"""

import csv
import os

TARGET_CATEGORIES = ["ANON", "LGBT", "HATE", "FILE", "GOVT"]
NSFW_EXCLUDE = {"PORN", "PROV", "XED", "DATE"}  # not selectable; TARGET_CATEGORIES already excludes these
MAX_PER_CATEGORY = 12
MAX_PH_RESERVED = 4  # PH-specific rows guaranteed a slot before global.csv fills the rest

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
TEST_LISTS_DIR = os.environ.get(
    "TEST_LISTS_DIR", os.path.join(REPO_ROOT, "..", "test-lists", "lists")
)

GLOBAL_CSV = os.path.join(TEST_LISTS_DIR, "global.csv")
PH_CSV = os.path.join(TEST_LISTS_DIR, "ph.csv")
EXCLUDE_URLS = {"https://thepiratebay.org/"}  # already covered by ie_priority_check.txt

OUT_PATH = os.path.join(REPO_ROOT, "inputs", "targeted_supp.txt")


def load_rows(path):
    rows_by_category = {c: [] for c in TARGET_CATEGORIES}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["category_code"] in TARGET_CATEGORIES:
                rows_by_category[row["category_code"]].append(row["url"])
    return rows_by_category


def main():
    assert not (set(TARGET_CATEGORIES) & NSFW_EXCLUDE), "target list must never include an NSFW code"

    ph_rows = load_rows(PH_CSV)
    global_rows = load_rows(GLOBAL_CSV)

    by_category = {c: [] for c in TARGET_CATEGORIES}
    source_counts = {c: {"ph": 0, "global": 0} for c in TARGET_CATEGORIES}
    seen_urls = set()

    for c in TARGET_CATEGORIES:
        # reserve up to MAX_PH_RESERVED PH-specific slots first
        for url in ph_rows[c]:
            if len(by_category[c]) >= MAX_PH_RESERVED:
                break
            if url in EXCLUDE_URLS or url in seen_urls:
                continue
            by_category[c].append(url)
            seen_urls.add(url)
            source_counts[c]["ph"] += 1
        # fill the rest from global.csv up to MAX_PER_CATEGORY
        for url in global_rows[c]:
            if len(by_category[c]) >= MAX_PER_CATEGORY:
                break
            if url in EXCLUDE_URLS or url in seen_urls:
                continue
            by_category[c].append(url)
            seen_urls.add(url)
            source_counts[c]["global"] += 1

    all_urls = [u for c in TARGET_CATEGORIES for u in by_category[c]]
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        for u in all_urls:
            f.write(u + "\n")

    print(f"=== inputs/targeted_supp.txt ({OUT_PATH}) ===")
    print(f"total URLs: {len(all_urls)}\n")
    for c in TARGET_CATEGORIES:
        urls = by_category[c]
        sc = source_counts[c]
        flag = "  <-- below target of 8-12" if len(urls) < 8 else ""
        print(f"{c}: {len(urls)} (global={sc['global']}, ph={sc['ph']}){flag}")
        for u in urls:
            print(f"    {u}")
        print()


if __name__ == "__main__":
    main()
