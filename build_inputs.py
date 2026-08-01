"""Build category-filtered input lists for the IE/PH measurement matrix.

Reads citizenlab test-lists CSVs (global.csv, ie.csv, ph.csv), keeps only
rows whose category_code is one of the 8 locked categories, and writes one
URL per line to dissertation/inputs/<name>.txt. Prints a per-category count
for each output list so the counts can be checked before any measurement
runs.

Expects the citizenlab/test-lists repo cloned as a sibling directory of this
repo (i.e. ../test-lists relative to this file), or set TEST_LISTS_DIR to
point elsewhere.
"""

import csv
import os

LOCKED_CATEGORIES = ["POLR", "NEWS", "CULTR", "REL", "GAME", "GMB", "MILX", "HUMR"]

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
TEST_LISTS_DIR = os.environ.get(
    "TEST_LISTS_DIR", os.path.join(REPO_ROOT, "..", "test-lists", "lists")
)

SOURCES = {
    "global": os.path.join(TEST_LISTS_DIR, "global.csv"),
    "ie": os.path.join(TEST_LISTS_DIR, "ie.csv"),
    "ph": os.path.join(TEST_LISTS_DIR, "ph.csv"),
}

OUT_DIR = os.path.join(REPO_ROOT, "inputs")


def build_list(name, source_path):
    counts = {c: 0 for c in LOCKED_CATEGORIES}
    urls = []
    with open(source_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            code = row["category_code"]
            if code in LOCKED_CATEGORIES:
                urls.append(row["url"])
                counts[code] += 1
    out_path = f"{OUT_DIR}/{name}.txt"
    with open(out_path, "w", encoding="utf-8") as f:
        for u in urls:
            f.write(u + "\n")
    return urls, counts, out_path


if __name__ == "__main__":
    for name, path in SOURCES.items():
        urls, counts, out_path = build_list(name, path)
        print(f"=== {name}.txt ({out_path}) ===")
        print(f"total URLs: {len(urls)}")
        for c in LOCKED_CATEGORIES:
            print(f"  {c}: {counts[c]}")
        print()
