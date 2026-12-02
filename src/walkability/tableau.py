"""Export the analyzed ZIP/ZCTA rows to one CSV file for Tableau Public.

The export copies values the SQL views already calculated. It does not load
source data, call Census, fit models or upload anything. Tableau reads the
saved file as a snapshot; there is no live connection to the database.
"""

import argparse
import re
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from walkability.config import ACS_YEAR, PROJECT_ROOT, ZHVI_DATE
from walkability.database import read_analysis_data

CSV_NAME = "zcta_dashboard.csv"
OUTPUT_COLUMNS = [
    "zcta",
    "study_area",
    "state",
    "observation_date",
    "acs_year",
    "zhvi",
    "log_zhvi",
    "walkability_score",
    "is_walkable_and_affordable",
    "walkability_rank",
    "housing_value_rank",
    "walkability_percent_rank",
    "housing_value_percent_rank",
]
FEATURE_COLUMNS = [
    "ZIP",
    "Study_Area",
    "State",
    "ZHVI_Date",
    "ZHVI",
    "Log_ZHVI",
    "Walkability_Score",
    "Is_Walkable_and_Affordable",
]
RANKING_COLUMNS = [
    "zcta",
    "study_area",
    "state",
    "observation_date",
    "acs_year",
    "zhvi",
    "walkability_score",
    "is_walkable_and_affordable",
    "walkability_rank",
    "housing_value_rank",
    "walkability_percent_rank",
    "housing_value_percent_rank",
]
# Each study area belongs to exactly one state, as in sql/schema.sql.
STUDY_STATES = {"Chicago": "IL", "New York City": "NY", "Washington DC": "DC"}
ZCTA_PATTERN = re.compile(r"[0-9]{5}")


class TableauExportError(ValueError):
    """The analysis rows failed a check; the message names only the problem."""


class OutputExistsError(TableauExportError):
    """The chosen output path already exists and must not be overwritten."""


def _require_columns(frame: pd.DataFrame, columns: list[str], label: str) -> None:
    if frame.columns.duplicated().any():
        raise TableauExportError(f"{label}: duplicate column names.")
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise TableauExportError(f"{label}: missing columns {missing}.")
    if frame.empty:
        raise TableauExportError(f"{label}: no rows to export.")


def _keys(values: pd.Series, label: str) -> pd.Index:
    """Accept only five-digit text keys; never pad or convert them."""
    valid = values.map(
        lambda value: isinstance(value, str) and bool(ZCTA_PATTERN.fullmatch(value))
    )
    if not valid.all():
        raise TableauExportError(f"{label}: ZCTA keys must be five-digit text.")
    if values.duplicated().any():
        raise TableauExportError(f"{label}: duplicate ZCTA keys.")
    return pd.Index(values.astype(str), name="zcta")


def _is_number(value) -> bool:
    return isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(
        value, (bool, np.bool_)
    )


def _numbers(values: pd.Series, label: str) -> pd.Series:
    """Return finite float values; reject missing, Boolean and text values."""
    if values.isna().any() or not values.map(_is_number).all():
        raise TableauExportError(f"{label}: expected nonmissing numbers.")
    result = values.astype("float64")
    if not np.isfinite(result).all():
        raise TableauExportError(f"{label}: values must be finite.")
    return result


def _ranks(values: pd.Series, label: str) -> pd.Series:
    result = _numbers(values, label)
    if result.le(0).any() or result.mod(1).ne(0).any():
        raise TableauExportError(f"{label}: ranks must be positive whole numbers.")
    return result.astype("int64")


def _shares(values: pd.Series, label: str) -> pd.Series:
    result = _numbers(values, label)
    if not result.between(0, 1).all():
        raise TableauExportError(f"{label}: values must be within 0 to 1.")
    return result


def _booleans(values: pd.Series, label: str) -> pd.Series:
    if not values.map(lambda value: isinstance(value, (bool, np.bool_))).all():
        raise TableauExportError(f"{label}: expected True or False values.")
    return values.astype(bool)


def _labels(values: pd.Series, label: str) -> pd.Series:
    if not values.map(
        lambda value: isinstance(value, str) and bool(value.strip())
    ).all():
        raise TableauExportError(f"{label}: expected nonblank text.")
    return values.astype(str)


def build_tableau_data(features: pd.DataFrame, rankings: pd.DataFrame) -> pd.DataFrame:
    """Join the reader's two tables by ZCTA and return the 13 export columns.

    Pass the features and rankings returned by database.read_analysis_data.
    Values both tables contain must agree. Ranks and the flag are copied as
    stored, never recalculated. Rows are sorted by study area and ZCTA. The
    inputs are not changed.
    """
    _require_columns(features, FEATURE_COLUMNS, "Features")
    _require_columns(rankings, RANKING_COLUMNS, "Rankings")
    feature_rows = features[FEATURE_COLUMNS].copy()
    ranking_rows = rankings[RANKING_COLUMNS].copy()
    feature_rows.index = _keys(feature_rows.pop("ZIP"), "Features")
    ranking_rows.index = _keys(ranking_rows.pop("zcta"), "Rankings")
    if set(feature_rows.index) != set(ranking_rows.index):
        raise TableauExportError("Features and rankings cover different ZCTAs.")
    # Align by key, not by row order.
    feature_rows = feature_rows.loc[ranking_rows.index]

    study_area = _labels(ranking_rows["study_area"], "study_area")
    state = _labels(ranking_rows["state"], "state")
    if not study_area.isin(list(STUDY_STATES)).all():
        raise TableauExportError("study_area: unexpected study-area label.")
    if not state.eq(study_area.map(STUDY_STATES)).all():
        raise TableauExportError("state: does not match the study area.")

    dates = ranking_rows["observation_date"]
    valid_dates = dates.map(
        # A datetime is also a date; require a plain date on the study day.
        lambda value: type(value) is date and value == ZHVI_DATE
    )
    if not valid_dates.all():
        raise TableauExportError(
            f"observation_date: expected the study date {ZHVI_DATE.isoformat()}."
        )
    observation_date = dates.map(lambda value: value.isoformat())

    acs_year = _ranks(ranking_rows["acs_year"], "acs_year")
    if not acs_year.eq(ACS_YEAR).all():
        raise TableauExportError(f"acs_year: expected {ACS_YEAR}.")

    zhvi = _numbers(ranking_rows["zhvi"], "zhvi")
    if not zhvi.gt(0).all():
        raise TableauExportError("zhvi: values must be positive.")
    score = _shares(ranking_rows["walkability_score"], "walkability_score")
    flag = _booleans(
        ranking_rows["is_walkable_and_affordable"], "is_walkable_and_affordable"
    )

    shared = [
        ("Study_Area", study_area, "study_area"),
        ("State", state, "state"),
        ("ZHVI_Date", observation_date, "observation_date"),
    ]
    for feature_column, values, label in shared:
        if not feature_rows[feature_column].astype(str).eq(values).all():
            raise TableauExportError(f"{label}: features and rankings disagree.")
    if not np.array_equal(_numbers(feature_rows["ZHVI"], "ZHVI"), zhvi):
        raise TableauExportError("zhvi: features and rankings disagree.")
    if not np.array_equal(
        _numbers(feature_rows["Walkability_Score"], "Walkability_Score"), score
    ):
        raise TableauExportError("walkability_score: features and rankings disagree.")
    feature_flag = _booleans(
        feature_rows["Is_Walkable_and_Affordable"], "Is_Walkable_and_Affordable"
    )
    if not feature_flag.eq(flag).all():
        raise TableauExportError(
            "is_walkable_and_affordable: features and rankings disagree."
        )

    table = pd.DataFrame(
        {
            "zcta": ranking_rows.index.to_numpy(dtype=object),
            "study_area": study_area.to_numpy(dtype=object),
            "state": state.to_numpy(dtype=object),
            "observation_date": observation_date.to_numpy(dtype=object),
            "acs_year": acs_year.to_numpy(),
            "zhvi": zhvi.to_numpy(),
            "log_zhvi": _numbers(feature_rows["Log_ZHVI"], "Log_ZHVI").to_numpy(),
            "walkability_score": score.to_numpy(),
            "is_walkable_and_affordable": flag.to_numpy(),
            "walkability_rank": _ranks(
                ranking_rows["walkability_rank"], "walkability_rank"
            ).to_numpy(),
            "housing_value_rank": _ranks(
                ranking_rows["housing_value_rank"], "housing_value_rank"
            ).to_numpy(),
            "walkability_percent_rank": _shares(
                ranking_rows["walkability_percent_rank"], "walkability_percent_rank"
            ).to_numpy(),
            "housing_value_percent_rank": _shares(
                ranking_rows["housing_value_percent_rank"],
                "housing_value_percent_rank",
            ).to_numpy(),
        },
        columns=OUTPUT_COLUMNS,
    )
    return table.sort_values(["study_area", "zcta"]).reset_index(drop=True)


def _require_new(destination: Path) -> None:
    if destination.exists() or destination.is_symlink():
        raise OutputExistsError(
            "Output destination already exists; choose a new --output-dir."
        )


def _export(
    output_dir: Path, settings: dict[str, str] | None
) -> tuple[Path, pd.DataFrame]:
    output_dir = Path(output_dir)
    # Refuse an existing destination before reading the database.
    _require_new(output_dir)
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    features, rankings, _ = read_analysis_data(settings)
    table = build_tableau_data(features, rankings)
    # Write beside the destination so the finished folder can be renamed in place.
    with TemporaryDirectory(
        prefix=f".{output_dir.name}-incomplete-", dir=output_dir.parent
    ) as temporary:
        staging = Path(temporary) / "results"
        staging.mkdir()
        table.to_csv(
            staging / CSV_NAME, index=False, encoding="utf-8", lineterminator="\n"
        )
        _require_new(output_dir)
        staging.rename(output_dir)
    return output_dir / CSV_NAME, table


def export_tableau(output_dir: Path, settings: dict[str, str] | None = None) -> Path:
    """Read the analysis data once and save zcta_dashboard.csv in a new folder.

    The folder must not exist yet. The file is written to a temporary folder
    first and moved into place only when it is complete. Without settings,
    the project's usual database connection settings are used. Returns the
    path of the saved CSV file.
    """
    return _export(output_dir, settings)[0]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export the analyzed ZIP/ZCTA rows to one CSV file for Tableau."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "outputs" / "tableau",
        help="New folder for zcta_dashboard.csv; it must not exist yet.",
    )
    args = parser.parse_args()
    try:
        path, table = _export(args.output_dir, None)
    except OutputExistsError:
        print("Output destination already exists; choose a new --output-dir.")
        return 1
    except TableauExportError as error:
        # These messages name only the failed check, never data or settings.
        print(f"Export stopped; no file was saved. {error}")
        return 1
    except OSError:
        print(
            "Could not save the export. Check folder permissions and disk space; "
            "no completed export folder was created."
        )
        return 1
    except (RuntimeError, ValueError):
        print(
            "Export stopped; no file was saved. Check the PostgreSQL settings in "
            ".env, the database service and the loaded study data."
        )
        return 1
    print(
        f"Saved {path.name}: {len(table)} rows, ZHVI {ZHVI_DATE.isoformat()}, "
        f"{ACS_YEAR} ACS five-year estimates."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
