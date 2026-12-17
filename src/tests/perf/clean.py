"""Delete the RunbookLogs rows written by the perf tests (local Azurite only).

Rows are matched by Name (the Trigger id and the alert target the k6 payload
uses), so real data is left alone. Needs: pip install azure-data-tables
"""

import os
import sys

from azure.data.tables import TableClient

# Azurite's public, well-known development account.
DEV_CONN = (
    "DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;"
    "AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/"
    "K1SZFPTOtr/KBHBeksoGMGw==;"
    "TableEndpoint=http://localhost:10002/devstoreaccount1"
)
NAMES = [n for n in os.getenv("PERF_NAMES", "perf-unmatched,perf-vm").split(",") if n]
TABLE = os.getenv("TABLE_NAME", "RunbookLogs")

conn = os.getenv("PERF_STORAGE_CONNECTION", DEV_CONN)
if "devstoreaccount1" not in conn:
    sys.exit("Refusing to clean: not the local Azurite account.")

table = TableClient.from_connection_string(conn, TABLE)
flt = " or ".join(f"Name eq '{n}'" for n in NAMES)
by_partition: dict[str, list[str]] = {}
for e in table.query_entities(flt, select=["PartitionKey", "RowKey"]):
    by_partition.setdefault(e["PartitionKey"], []).append(e["RowKey"])

total = 0
for pk, rows in by_partition.items():
    for i in range(0, len(rows), 100):
        end = i + 100
        chunk = rows[i:end]
        table.submit_transaction(
            [("delete", {"PartitionKey": pk, "RowKey": r}) for r in chunk]
        )
        total += len(chunk)
print(f"deleted {total} perf rows from {TABLE}")
