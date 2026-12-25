import json
import joblib
import numpy as np
import pandas as pd
from pathlib import Path

import warnings
warnings.filterwarnings("ignore")
 

EXPECTED_TOTAL_VALUES = 1350
GROUP_SIZE = 45
NUM_GROUPS = 30
BACKEND_DIR = Path(__file__).resolve().parent
REALTIME_INPUT_FILE = BACKEND_DIR / "scripts" / "ti_realtime_30x45.txt"


def generate_1350_column_names(n_params: int = 45, n_blocks: int = 30) -> list[str]:
    """Generate para1_1 ... para45_30 in block-major order (1,350 columns)."""
    return [
        f"para{p}_{b}"
        for b in range(1, n_blocks + 1)
        for p in range(1, n_params + 1)
    ]


def _parse_pass_fail(val) -> float:
    """Convert PASS/FAIL (or 1/0) to 1.0/0.0, preserving NaN on missing/unknown values."""
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return np.nan
    s = str(val).strip().upper()
    if s in {"PASS", "1", "1.0", "TRUE"}:
        return 1.0
    if s in {"FAIL", "0", "0.0", "FALSE"}:
        return 0.0
    num = pd.to_numeric(s, errors="coerce")
    return float(num) if pd.notna(num) else np.nan


def preprocess_auto_extracted_row(raw_line_or_path: str) -> pd.DataFrame:
    """
    Validate a single-row 1,350-value comma-separated input (text string or .txt file path),
    sort 45-item groups by timestamp ascending (earliest=1 .. latest=30), encode 44th slot
    as 1..30 and 45th slot PASS/FAIL as 1/0, round to 3 decimal places, and return a
    1x1350 DataFrame with para1_1 ... para45_30 columns.
    """
    if "\n" not in raw_line_or_path and len(raw_line_or_path) < 4096:
        try:
            with open(raw_line_or_path, "r", encoding="utf-8") as f:
                content = f.read()
        except OSError:
            content = raw_line_or_path
    else:
        content = raw_line_or_path
 
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    if len(lines) != 1:
        raise ValueError(
            f"Expected single-row input data, but found {len(lines)} non-empty lines."
        )
 
    tokens = [tok.strip() for tok in lines[0].split(",")]
    if len(tokens) != EXPECTED_TOTAL_VALUES:
        raise ValueError(
            f"Expected exactly {EXPECTED_TOTAL_VALUES} comma-separated values for 1 row, "
            f"got {len(tokens)}."
        )
 
    groups = [
        tokens[i * GROUP_SIZE : (i + 1) * GROUP_SIZE]
        for i in range(NUM_GROUPS)
    ]
 
    parsed_timestamps = pd.to_datetime(
        [g[43] for g in groups],
        format="%d/%m/%Y %H:%M",
        errors="coerce",
    )
 
    # Sort groups by timestamp ascending: earliest timestamp first (rank 1), latest last (rank 30)
    sort_keys = [
        (0, ts.timestamp()) if pd.notna(ts) else (1, idx)
        for idx, ts in enumerate(parsed_timestamps)
    ]
    sorted_groups = [
        grp for _, grp in sorted(zip(sort_keys, groups), key=lambda pair: pair[0])
    ]
 
    ordered_values_1350: list[float] = []
    for rank_ascending, grp in enumerate(sorted_groups, start=1):
        processed_grp: list[float] = []
 
        # Slots 0..42 (values 1..43): numeric rounded to 3 decimal places
        for v in grp[:43]:
            num = pd.to_numeric(v, errors="coerce")
            processed_grp.append(round(float(num), 3) if pd.notna(num) else np.nan)
 
        # Slot 43 (44th value): ascending time rank 1 (earliest) .. 30 (latest)
        processed_grp.append(float(rank_ascending))
 
        # Slot 44 (45th value): PASS -> 1.0, FAIL -> 0.0
        processed_grp.append(_parse_pass_fail(grp[44]))
 
        ordered_values_1350.extend(processed_grp)
 
    col_names = generate_1350_column_names(n_params=GROUP_SIZE, n_blocks=NUM_GROUPS)
    return pd.DataFrame([ordered_values_1350], columns=col_names)
	
	
def score_preprocessed_1350_row(
    df_1350: pd.DataFrame,
    bundle_path: str | Path | None = None,
    features_path: str | Path | None = None,
    healthy_threshold_pct: float = 75.0,
) -> dict:
    if len(df_1350) != 1:
        raise ValueError(f"Expected 1 row in df_1350, got {len(df_1350)}.")

    bundle_path = Path(bundle_path) if bundle_path is not None else (
        BACKEND_DIR / "gt1_health_model_bundle.joblib"
    )
    features_path = Path(features_path) if features_path is not None else (
        BACKEND_DIR / "selected_54_features.json"
    )

    bundle = joblib.load(bundle_path)
    pipeline = bundle["pipeline"]

    with open(features_path, "r", encoding="utf-8") as f:
        feature_names_54 = json.load(f)

    missing = [c for c in feature_names_54 if c not in df_1350.columns]
    if missing:
        raise ValueError(f"Missing required columns: {missing}")

    X_54 = df_1350[feature_names_54].astype(float)
    nan_count_54 = int(X_54.isna().sum(axis=1).iloc[0])

    issue_prob = float(pipeline.predict_proba(X_54)[0, 1])
    health_pct = round((1.0 - issue_prob) * 100.0, 2)
    is_healthy = health_pct >= healthy_threshold_pct

    return {
        "status": "HEALTHY" if is_healthy else "ISSUE",
        "status_label": (
            f"Healthy ({health_pct:.2f}% >= {healthy_threshold_pct:.0f}%)"
            if is_healthy
            else f"Issue ({health_pct:.2f}% < {healthy_threshold_pct:.0f}%)"
        ),
        "health_pct": health_pct,
        "issue_prob_pct": round(issue_prob * 100.0, 2),
        "healthy_threshold_pct": healthy_threshold_pct,
        "feature_names": feature_names_54,
        "selected_inputs_54": X_54.iloc[0].to_dict(),
        "nan_count_in_54": nan_count_54,
    }


def score_latest_realtime_row(
    input_path: str | Path = REALTIME_INPUT_FILE,
    healthy_threshold_pct: float = 75.0,
) -> dict:
    input_path = Path(input_path)
    with input_path.open("rb") as stream:
        stream.seek(0, 2)
        position = stream.tell()
        trailing_data = b""
        latest_line = ""
        while position > 0:
            chunk_size = min(8192, position)
            position -= chunk_size
            stream.seek(position)
            trailing_data = stream.read(chunk_size) + trailing_data
            lines = trailing_data.splitlines()
            for line in reversed(lines[1:]):
                if line.strip():
                    latest_line = line.decode("utf-8").strip()
                    break
            if latest_line:
                break
            if position == 0 and lines and lines[0].strip():
                latest_line = lines[0].decode("utf-8").strip()
                break
            trailing_data = lines[0] if lines else trailing_data

    if not latest_line:
        raise ValueError(f"No extracted data rows found in {input_path}.")

    preprocessed = preprocess_auto_extracted_row(latest_line)
    return score_preprocessed_1350_row(
        preprocessed, healthy_threshold_pct=healthy_threshold_pct
    )


if __name__ == "__main__":
    res = score_latest_realtime_row()
    print(res["health_pct"])