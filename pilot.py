#!/usr/bin/env python3
import time
import json
from sodapy import Socrata
import polars as pl

# ── CONFIG ────────────────────────────────────────────────────────────────────
DATASET_ID   = "9rtk-3fkw"
PAGE_SIZE    = 2000               # rows per page
TOTAL_ROWS   = 34302              # per the dataset metadata
OUTPUT_JSON  = "ida_pilot_all.json"
SLEEP_SEC    = 1.0                # pause between requests
APP_TOKEN    = None               # replace with your app token if you get one
# ──────────────────────────────────────────────────────────────────────────────

# 1) fetch everything serially
client = Socrata("data.ny.gov", APP_TOKEN)
all_records = []
for offset in range(0, TOTAL_ROWS, PAGE_SIZE):
    print(f"Fetching offset {offset}…")
    page = client.get(DATASET_ID, limit=PAGE_SIZE, offset=offset)
    all_records.extend(page)
    time.sleep(SLEEP_SEC)

# write out the full JSON
with open(OUTPUT_JSON, "w") as f:
    json.dump(all_records, f, indent=2)
print(f"Saved {len(all_records)} records to {OUTPUT_JSON}")

# 2) load into a Polars DataFrame
# Note: if the file is huge, you could stream with pl.read_ndjson
with open(OUTPUT_JSON, "r") as f:
    data = json.load(f)
df = pl.DataFrame(data)

print("DataFrame shape:", df.shape)
# now you can filter on 'project_name' or write to CSV/parquet etc:
#df.write_feather("pilot_data.feather")

