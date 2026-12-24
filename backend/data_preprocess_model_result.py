import json
import numpy as np
import pandas as pd
from xgboost import XGBClassifier

cols_to_drop = ["No", "Serial No"]


def drop_columns_if_present(
    df: pd.DataFrame, columns: list[str]
) -> pd.DataFrame:
    """Remove specified columns if they exist in the DataFrame."""
    return df.drop(columns=columns, errors="ignore")


def number_duplicate_columns(
    df: pd.DataFrame,
    target_col: str = "測試時間",
    as_int: bool = True,
) -> pd.DataFrame:
    """Set values in the 1st target_col to 1, 2nd to 2, ..., kth to k."""
    match_count = 0
    new_columns: dict[int, pd.Series] = {}

    for col_idx, col_name in enumerate(df.columns):
        col_series = df.iloc[:, col_idx]
        if str(col_name).strip() == target_col:
            match_count += 1
            val = match_count if as_int else str(match_count)
            dtype = "int64" if as_int else "string"
            new_columns[col_idx] = pd.Series(
                [val] * len(df),
                index=df.index,
                dtype=dtype,
            )
        else:
            # Keep original series; cast to object if needed to avoid duplicate-name issues
            new_columns[col_idx] = col_series.reset_index(drop=True)
            new_columns[col_idx].index = df.index

    # Construct a fresh DataFrame preserving exact column order and duplicate names
    result = pd.DataFrame(new_columns)
    result.columns = df.columns
    return result

def round_numeric_to_3dp(df: pd.DataFrame, decimals: int = 3) -> pd.DataFrame:
    """Round numeric columns to `decimals` decimal places while keeping non-numeric text safe."""
    df = df.copy()

    for col_idx, col_name in enumerate(df.columns):
        col_series = df.iloc[:, col_idx]

        # If already numeric (int / float), round directly
        if pd.api.types.is_numeric_dtype(col_series):
            df.iloc[:, col_idx] = col_series.round(decimals)
        else:
            # Try converting strings/objects that represent numbers; keep original if mostly text
            converted = pd.to_numeric(col_series, errors="coerce")
            if converted.notna().any():
                # Only overwrite entries that actually parsed as numbers
                df.iloc[:, col_idx] = converted.round(decimals).combine_first(col_series)

    return df

    
def map_test_result_columns(
    df: pd.DataFrame, target_col: str = "測試結果"
) -> pd.DataFrame:
    """Convert PASS -> 1 and FAIL -> 0 in all columns matching `target_col`."""
    mapping = {"PASS": 1, "FAIL": 0}
    columns_out: dict[int, pd.Series] = {}

    for col_idx, col_name in enumerate(df.columns):
        series = df.iloc[:, col_idx].reset_index(drop=True)
        series.index = df.index

        if str(col_name).strip() == target_col:
            cleaned = series.astype(str).str.strip().str.upper()
            mapped = cleaned.map(mapping)
            # Keep original value if it wasn't PASS or FAIL (e.g., NaN or custom status)
            columns_out[col_idx] = mapped.combine_first(series)
        else:
            columns_out[col_idx] = series

    result = pd.DataFrame(columns_out)
    result.columns = df.columns
    return result

def rename_by_fixed_block(
    df: pd.DataFrame, block_size: int = 45, prefix: str = "para"
) -> pd.DataFrame:
    """Rename columns in fixed blocks: para1_1..para45_1, para1_2..para45_2, etc."""
    df = df.copy()
    new_names: list[str] = []

    for idx in range(len(df.columns)):
        block_num = (idx // block_size) + 1   # 1, 2, 3, ...
        param_num = (idx % block_size) + 1   # 1..45, 1..45, ...
        new_names.append(f"{prefix}{param_num}_{block_num}")

    df.columns = new_names
    return df

def set_first_row_as_header(
    # sheets: dict[str, pd.DataFrame] | None = None,
    # sheet_name: str | None = None,
    df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Use row 0 as column names, remove row 0, and reset row indices."""
    # if df is None:
    #     if sheets is None or sheet_name is None:
    #         raise ValueError("Provide either `df` or both `sheets` and `sheet_name`.")
    #     df = sheets[sheet_name]

    if df.empty:
        return df.copy()

    new_columns = df.iloc[0].astype(str).str.strip()
    df_out = df.iloc[1:].reset_index(drop=True)
    df_out.columns = new_columns
    return df_out

def predict_target1_percentage(
    df_raw: pd.DataFrame,
    cols_to_drop: list[str] | None = None,
    row_idx: int = 0,
    model_path: str = "phm\\backend\\xgb_model.bin",
    meta_path: str = "phm\\backend\\model_meta.json",
    model: XGBClassifier | None = None,
    meta: dict | None = None,
    n_params_per_block: int = 45,
    as_percent_string: bool = False,
) -> float | str:
    """Run preprocessing on a raw DataFrame and return target 1 probability percentage."""
    if df_raw.empty:
        raise ValueError("`df_raw` is empty.")
    if not (0 <= row_idx < len(df_raw)):
        raise IndexError(f"`row_idx` {row_idx} out of range for DataFrame of length {len(df_raw)}.")

    # 1. Preprocess raw DataFrame using your existing pipeline functions
    df_setrow = set_first_row_as_header(df_raw)
    df_cleaned = drop_columns_if_present(df_setrow, cols_to_drop or [])
    df_numbered = number_duplicate_columns(
        df_cleaned, target_col="測試時間", as_int=True
    )
    df_rounded = round_numeric_to_3dp(df_numbered, decimals=3)
    df_mapped = map_test_result_columns(df_rounded, target_col="測試結果")
    df_renamed = rename_by_fixed_block(df_mapped)

    # 2. Load metadata and trained model if not already passed in
    if meta is None:
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)

    if model is None:
        model = XGBClassifier()
        model.load_model(model_path)
        model.set_params(device="cpu")

    stable_features = meta["stable_features"]

    # 3. Select a single row and align strictly to `stable_features`
    single_row = df_renamed.iloc[[row_idx]].apply(pd.to_numeric, errors="coerce").round(3).copy()
    for feat in stable_features:
        if feat not in single_row.columns:
            single_row[feat] = np.nan

    X_one = single_row[stable_features]

    # 4. Compute probability of target 1 as percentage (0 to 100)
    prob_1 = float(model.predict_proba(X_one)[0, 1])
    pct_value = round(prob_1 * 100.0, 2)

    if as_percent_string:
        return f"{pct_value:.2f}%"
    return pct_value
	
	
	
	
df = pd.read_excel("phm\\backend\\df_test_raw.xlsx")

# Returns a float percentage, e.g., 92.35 (meaning 92.35%)
pct = predict_target1_percentage(
    df_raw=df,
    cols_to_drop=cols_to_drop,
    row_idx=0,
    model_path="phm\\backend\\xgb_model.bin",
    meta_path="phm\\backend\\model_meta.json",
)
print(f"Target 1 probability: {pct:.2f}%")

# Or return a formatted string directly, e.g., "92.35%"
pct_str = predict_target1_percentage(
    df_raw=df,
    cols_to_drop=cols_to_drop,
    row_idx=0,
    as_percent_string=True,
)
print(pct_str)