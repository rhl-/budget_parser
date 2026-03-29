import polars as pl
import requests
import os
import time

# === CONFIG ===
ENDPOINT = "https://data.ny.gov/resource/7vem-aaz7.json"
BATCH_SIZE = 50000
TOTAL_ROWS = 18853347
RATE_LIMIT_SECONDS = 0.34  # ~3 requests per second
PROGRESS_FILE = "progress.txt"
TEMP_DIR = "property_batches"  # Directory to store batch feather files

# === SETUP ===
os.makedirs(TEMP_DIR, exist_ok=True)

# Load progress if exists
if os.path.exists(PROGRESS_FILE):
    with open(PROGRESS_FILE, "r") as f:
        start_offset = int(f.read())
    print(f"Resuming from offset {start_offset}")
else:
    start_offset = 0
    print("Starting from scratch...")

# === DOWNLOAD LOOP ===
for offset in range(start_offset, TOTAL_ROWS, BATCH_SIZE):
    print(f"Fetching rows {offset} to {offset + BATCH_SIZE}...")

    params = {
        "$limit": BATCH_SIZE,
        "$offset": offset
    }
    response = requests.get(ENDPOINT, params=params)
    response.raise_for_status()
    batch_json = response.json()

    if batch_json:  # Save non-empty batches
        batch_df = pl.DataFrame(batch_json)
        batch_file = os.path.join(TEMP_DIR, f"batch_{offset:08d}.feather")
        batch_df.write_ipc(batch_file)
        print(f"Saved batch to {batch_file}")

    # Update progress
    with open(PROGRESS_FILE, "w") as f:
        f.write(str(offset + BATCH_SIZE))

    time.sleep(RATE_LIMIT_SECONDS)

print(f"All batches downloaded and saved to '{TEMP_DIR}' directory.")
print("You can now read all feather files together.")
