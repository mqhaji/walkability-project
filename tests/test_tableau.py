"""Test the Tableau CSV export with invented rows, not the study database."""

import io
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd

from walkability import tableau
from walkability.config import ACS_YEAR, ZHVI_DATE

# zcta, study area, state, ZHVI, score, flag, ranks, percent-ranks.
# Chicago has a tie in score rank; New York City has one row and percent-rank 0.
ROWS = [
    ("60601", "Chicago", "IL", 300000.5, 0.2, True, 1, 2, 1.0, 0.0),
    ("60602", "Chicago", "IL", 400000.0, 0.2, False, 1, 1, 1.0, 1.0),
    ("60603", "Chicago", "IL", 350000.0, 0.1, False, 3, 2, 0.0, 0.5),
    ("01234", "New York City", "NY", 500000.0, 0.3, False, 1, 1, 0.0, 0.0),
    ("20001", "Washington DC", "DC", 250000.0, 0.25, True, 1, 1, 0.0, 0.0),
]


def reader_frames():
    """Build features and rankings with the types read_analysis_data returns."""
    keys = [row[0] for row in ROWS]
    zhvi = [row[3] for row in ROWS]
    features = pd.DataFrame(
        {
            "ZIP": pd.array(keys, dtype="string"),
            "City": pd.array(["Invented"] * len(ROWS), dtype="string"),
            "Study_Area": pd.array([row[1] for row in ROWS], dtype="string"),
            "State": pd.array([row[2] for row in ROWS], dtype="string"),
            "ZHVI_Date": ZHVI_DATE.isoformat(),
            "ZHVI": zhvi,
            "Median_Income": 50_000.0,
            "Log_ZHVI": np.log(zhvi),
            "Walkability_Score": [row[4] for row in ROWS],
            "Is_Walkable_and_Affordable": [row[5] for row in ROWS],
        }
    )
    rankings = pd.DataFrame(
        {
            "zcta": keys,
            "study_area": [row[1] for row in ROWS],
            "zillow_city": "Invented",
            "state": [row[2] for row in ROWS],
            "observation_date": [ZHVI_DATE] * len(ROWS),
            "acs_year": ACS_YEAR,
            "zhvi": zhvi,
            "walkability_score": [row[4] for row in ROWS],
            "is_walkable_and_affordable": [row[5] for row in ROWS],
            "walkability_rank": [row[6] for row in ROWS],
            "housing_value_rank": [row[7] for row in ROWS],
            "walkability_percent_rank": [row[8] for row in ROWS],
            "housing_value_percent_rank": [row[9] for row in ROWS],
            "city_mean_zhvi": 1.0,
        }
    )
    # Present the rankings in a different row order, as a real join might.
    return features, rankings.iloc[[4, 2, 0, 3, 1]].reset_index(drop=True)


def set_value(frame, key_column, key, column, value):
    frame = frame.astype({column: object})
    frame.loc[frame[key_column].eq(key), column] = value
    return frame


class BuildTests(unittest.TestCase):
    def test_builds_sorted_13_column_table_without_changing_inputs(self):
        features, rankings = reader_frames()
        before = features.copy(deep=True), rankings.copy(deep=True)
        table = tableau.build_tableau_data(features, rankings)
        self.assertEqual(list(table.columns), tableau.OUTPUT_COLUMNS)
        self.assertEqual(
            table["zcta"].tolist(), ["60601", "60602", "60603", "01234", "20001"]
        )
        first = table.iloc[0]
        self.assertEqual(first["study_area"], "Chicago")
        self.assertEqual(first["state"], "IL")
        self.assertEqual(first["observation_date"], ZHVI_DATE.isoformat())
        self.assertEqual(first["acs_year"], ACS_YEAR)
        self.assertEqual(first["zhvi"], 300000.5)
        self.assertEqual(first["log_zhvi"], np.log(300000.5))
        self.assertEqual(table["is_walkable_and_affordable"].dtype, bool)
        self.assertEqual(
            table["is_walkable_and_affordable"].tolist(),
            [True, False, False, False, True],
        )
        for column in ["acs_year", "walkability_rank", "housing_value_rank"]:
            self.assertEqual(table[column].dtype, np.int64)
        pd.testing.assert_frame_equal(features, before[0])
        pd.testing.assert_frame_equal(rankings, before[1])

    def test_ties_gaps_and_singleton_percent_ranks_are_copied(self):
        table = tableau.build_tableau_data(*reader_frames()).set_index("zcta")
        self.assertEqual(
            table.loc[["60601", "60602", "60603"], "walkability_rank"].tolist(),
            [1, 1, 3],
        )
        self.assertEqual(table.loc["01234", "walkability_percent_rank"], 0.0)
        self.assertEqual(table.loc["60602", "walkability_percent_rank"], 1.0)

    def test_row_order_of_inputs_does_not_change_result(self):
        features, rankings = reader_frames()
        expected = tableau.build_tableau_data(features, rankings)
        shuffled = tableau.build_tableau_data(
            features.iloc[::-1].reset_index(drop=True),
            rankings.sample(frac=1, random_state=3),
        )
        pd.testing.assert_frame_equal(shuffled, expected)

    def test_extra_columns_are_not_exported(self):
        features, rankings = reader_frames()
        rankings["password"] = "not exported"
        table = tableau.build_tableau_data(features, rankings)
        self.assertEqual(list(table.columns), tableau.OUTPUT_COLUMNS)

    def test_key_sets_must_match_exactly(self):
        features, rankings = reader_frames()
        cases = {
            "missing": (features.iloc[1:], rankings),
            "different keys": (
                features,
                rankings.assign(zcta=rankings["zcta"].replace({"60601": "60699"})),
            ),
            "duplicate": (
                pd.concat([features, features.iloc[[0]]], ignore_index=True),
                rankings,
            ),
        }
        for name, (left, right) in cases.items():
            with self.subTest(name), self.assertRaises(tableau.TableauExportError):
                tableau.build_tableau_data(left, right)

    def test_malformed_keys_are_rejected_not_repaired(self):
        features, rankings = reader_frames()
        for bad in ["1234", " 60601", "60601 ", "6060A", 60601, None]:
            with self.subTest(bad=bad):
                broken = set_value(rankings, "zcta", "60601", "zcta", bad)
                with self.assertRaisesRegex(tableau.TableauExportError, "five-digit"):
                    tableau.build_tableau_data(features, broken)

    def test_missing_duplicate_or_empty_inputs_are_rejected(self):
        features, rankings = reader_frames()
        duplicated = pd.concat([rankings, rankings[["zhvi"]]], axis=1)
        cases = [
            (features.drop(columns="Log_ZHVI"), rankings, "missing columns"),
            (features, rankings.drop(columns="walkability_rank"), "missing columns"),
            (features, duplicated, "duplicate column"),
            (features.iloc[:0], rankings.iloc[:0], "no rows"),
        ]
        for left, right, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(tableau.TableauExportError, message):
                    tableau.build_tableau_data(left, right)

    def test_disagreeing_shared_values_are_rejected(self):
        features, rankings = reader_frames()
        cases = [
            ("Study_Area", "Washington DC"),
            ("State", "DC"),
            ("ZHVI_Date", "2025-03-30"),
            ("ZHVI", 300001.0),
            ("Walkability_Score", 0.21),
            ("Is_Walkable_and_Affordable", False),
        ]
        for column, value in cases:
            with self.subTest(column=column):
                broken = set_value(features, "ZIP", "60601", column, value)
                with self.assertRaisesRegex(tableau.TableauExportError, "disagree"):
                    tableau.build_tableau_data(broken, rankings)

    def test_invalid_ranking_values_are_rejected(self):
        features, rankings = reader_frames()
        cases = [
            ("zhvi", np.nan),
            ("zhvi", np.inf),
            ("zhvi", -5.0),
            ("walkability_score", 1.5),
            ("walkability_rank", True),
            ("walkability_rank", 1.5),
            ("walkability_rank", 0),
            ("walkability_rank", "1"),
            ("housing_value_percent_rank", -0.1),
            ("walkability_percent_rank", None),
            ("is_walkable_and_affordable", "False"),
            ("is_walkable_and_affordable", 1),
            ("observation_date", "2025-03-31"),
            ("observation_date", datetime(2025, 3, 31)),
            ("observation_date", date(2025, 4, 30)),
            ("acs_year", ACS_YEAR - 1),
            ("acs_year", float(ACS_YEAR) + 0.5),
            ("state", "IL "),
            ("study_area", "Chicago Metro"),
            ("study_area", ""),
        ]
        for column, value in cases:
            with self.subTest(column=column, value=value):
                broken = set_value(rankings, "zcta", "20001", column, value)
                with self.assertRaises(tableau.TableauExportError):
                    tableau.build_tableau_data(features, broken)

    def test_state_must_match_study_area(self):
        features, rankings = reader_frames()
        rankings = set_value(rankings, "zcta", "20001", "state", "NY")
        features = set_value(features, "ZIP", "20001", "State", "NY")
        with self.assertRaisesRegex(tableau.TableauExportError, "state"):
            tableau.build_tableau_data(features, rankings)


class ExportTests(unittest.TestCase):
    def export(self, destination, frames=None):
        frames = reader_frames() if frames is None else frames
        with patch.object(
            tableau, "read_analysis_data", return_value=(*frames, None)
        ) as reader:
            path = tableau.export_tableau(destination, {"dbname": "test"})
        reader.assert_called_once_with({"dbname": "test"})
        return path

    def test_csv_keeps_text_keys_booleans_dates_and_exact_numbers(self):
        with TemporaryDirectory() as root:
            path = self.export(Path(root) / "export")
            self.assertEqual(path, Path(root) / "export" / tableau.CSV_NAME)
            self.assertEqual(list(path.parent.iterdir()), [path])
            raw = path.read_bytes()
            saved = pd.read_csv(path, dtype={"zcta": str}, float_precision="round_trip")
        text = raw.decode("utf-8")
        self.assertNotIn("\r", text)
        lines = text.splitlines()
        self.assertEqual(lines[0], ",".join(tableau.OUTPUT_COLUMNS))
        self.assertIn(f"01234,New York City,NY,{ZHVI_DATE.isoformat()},", text)
        self.assertEqual(len(lines), len(ROWS) + 1)
        self.assertIn(",True,", text)
        self.assertIn(",False,", text)
        # Whole numbers stay whole: no ".0" on years or ranks.
        self.assertIn(f",{ACS_YEAR},", text)
        self.assertNotIn(f",{ACS_YEAR}.0,", text)
        expected = tableau.build_tableau_data(*reader_frames())
        pd.testing.assert_frame_equal(saved, expected)

    def test_existing_destinations_are_refused_before_reading(self):
        with TemporaryDirectory() as root:
            root = Path(root)
            (root / "file").write_text("previous", encoding="utf-8")
            (root / "full").mkdir()
            (root / "full" / "keep.csv").write_text("previous", encoding="utf-8")
            (root / "empty").mkdir()
            (root / "dangling").symlink_to(root / "nowhere")
            for name in ["file", "full", "empty", "dangling"]:
                with self.subTest(name=name):
                    with patch.object(tableau, "read_analysis_data") as reader:
                        with self.assertRaises(tableau.OutputExistsError):
                            tableau.export_tableau(root / name)
                        reader.assert_not_called()
            self.assertEqual((root / "file").read_text(encoding="utf-8"), "previous")
            self.assertEqual(
                (root / "full" / "keep.csv").read_text(encoding="utf-8"), "previous"
            )
            self.assertEqual(
                sorted(p.name for p in root.iterdir()),
                ["dangling", "empty", "file", "full"],
            )

    def test_missing_parent_folders_are_created(self):
        with TemporaryDirectory() as root:
            path = self.export(Path(root) / "a" / "b" / "export")
            self.assertTrue(path.is_file())

    def test_failures_leave_no_final_or_temporary_folder(self):
        def partial_write(frame, path, **kwargs):
            Path(path).write_text("zcta\n6060", encoding="utf-8")
            raise OSError("simulated full disk")

        features, rankings = reader_frames()
        failures = {
            "reader": patch.object(
                tableau, "read_analysis_data", side_effect=RuntimeError("down")
            ),
            "builder": patch.object(
                tableau,
                "read_analysis_data",
                return_value=(features.iloc[1:], rankings, None),
            ),
            "write": patch.object(pd.DataFrame, "to_csv", partial_write),
            "rename": patch.object(
                Path, "rename", side_effect=OSError("simulated rename failure")
            ),
        }
        for name, failure in failures.items():
            with self.subTest(name=name), TemporaryDirectory() as root:
                destination = Path(root) / "export"
                with (
                    patch.object(
                        tableau,
                        "read_analysis_data",
                        return_value=(features, rankings, None),
                    ),
                    failure,
                    self.assertRaises((OSError, RuntimeError, ValueError)),
                ):
                    tableau.export_tableau(destination)
                self.assertEqual(list(Path(root).iterdir()), [])


class CommandTests(unittest.TestCase):
    def run_main(self, destination, **reader):
        output = io.StringIO()
        with (
            patch("sys.argv", ["walkability-tableau", "--output-dir", destination]),
            patch.object(tableau, "read_analysis_data", **reader) as read,
            redirect_stdout(output),
        ):
            status = tableau.main()
        return status, output.getvalue(), read

    def test_success_reports_rows_and_periods_only(self):
        with TemporaryDirectory() as root:
            destination = str(Path(root) / "export")
            status, output, _ = self.run_main(
                destination, return_value=(*reader_frames(), None)
            )
            self.assertTrue((Path(destination) / tableau.CSV_NAME).is_file())
        self.assertEqual(status, 0)
        self.assertIn(f"{len(ROWS)} rows", output)
        self.assertIn(ZHVI_DATE.isoformat(), output)
        self.assertNotIn(root, output)

    def test_failures_return_1_with_safe_messages(self):
        features, rankings = reader_frames()
        cases = {
            "database": (
                {"side_effect": RuntimeError("password=private-secret")},
                "PostgreSQL",
            ),
            "settings": (
                {"side_effect": ValueError("private-secret")},
                "PostgreSQL",
            ),
            "consistency": (
                {"return_value": (features.iloc[1:], rankings, None)},
                "different ZCTAs",
            ),
        }
        for name, (reader, message) in cases.items():
            with self.subTest(name=name), TemporaryDirectory() as root:
                status, output, _ = self.run_main(str(Path(root) / "export"), **reader)
                self.assertEqual(status, 1)
                self.assertIn(message, output)
                self.assertIn("no file was saved", output)
                self.assertNotIn("private-secret", output)
                self.assertEqual(list(Path(root).iterdir()), [])

    def test_existing_destination_returns_1_without_reading(self):
        with TemporaryDirectory() as root:
            status, output, read = self.run_main(root)
        self.assertEqual(status, 1)
        self.assertIn("already exists", output)
        read.assert_not_called()

    def test_save_failure_is_reported_as_output_problem(self):
        with (
            TemporaryDirectory() as root,
            patch.object(Path, "rename", side_effect=OSError("/private/path")),
        ):
            status, output, _ = self.run_main(
                str(Path(root) / "export"), return_value=(*reader_frames(), None)
            )
        self.assertEqual(status, 1)
        self.assertIn("Could not save the export", output)
        self.assertNotIn("/private/path", output)

    def test_unknown_arguments_are_rejected_by_argparse(self):
        with (
            patch("sys.argv", ["walkability-tableau", "--password", "x"]),
            redirect_stdout(io.StringIO()),
            patch("sys.stderr", io.StringIO()),
            self.assertRaises(SystemExit) as caught,
        ):
            tableau.main()
        self.assertEqual(caught.exception.code, 2)

    def test_module_does_not_load_models_maps_or_plots(self):
        code = (
            "import sys, walkability.tableau; "
            "print(sorted(m for m in ['sklearn', 'statsmodels', 'geopandas', "
            "'matplotlib', 'walkability.analysis', 'walkability.figures'] "
            "if m in sys.modules))"
        )
        result = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=True
        )
        self.assertEqual(result.stdout.strip(), "[]")


if __name__ == "__main__":
    unittest.main()
