"""Purpose: one-off dev helper: filter the multi-ticker Kaggle CSV to NVDA with the spec's six columns."""
import sys

import pandas as pd

src, out = sys.argv[1], sys.argv[2]
df = pd.read_csv(src)
df = df[df["Name"] == "NVDA"].drop(columns="Name").sort_values("date")
df.to_csv(out, index=False)
print(f"{len(df)} rows {df.date.min()}..{df.date.max()} nulls={int(df.isna().sum().sum())} dup_dates={int(df.date.duplicated().sum())}")
