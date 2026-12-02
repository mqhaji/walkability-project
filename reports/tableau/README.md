# Tableau Public report: data guide

The Tableau Public dashboard for this project lets readers choose cities,
compare summaries and inspect individual ZIP/ZCTAs. It reads one CSV file
exported from the study database. **The dashboard is not yet published.** This
guide describes the file, how to import it and how to check the result.

The dashboard shows unadjusted, descriptive comparisons only. The adjusted
models and the predictions for a city left out of training are explained in
the [root README](../../README.md); the dashboard links to them and does not
recalculate them.

## Make the file

```
python -m walkability.tableau --output-dir outputs/tableau-export
```

The command needs the loaded study database described in the root README. It
writes `zcta_dashboard.csv` into a new folder; the folder must not exist yet.
Nothing is uploaded: publishing to Tableau is a separate, manual step.

## The 13 columns

One row per analyzed ZIP/ZCTA: 248 rows for the current study data, sorted by
study area and then ZIP/ZCTA. Every field has a value.

| Column | Meaning | Type in Tableau |
|---|---|---|
| `zcta` | Five-digit ZIP/ZCTA key. Keep the leading zeros. | String |
| `study_area` | `Chicago`, `New York City` or `Washington DC` | String |
| `state` | `IL`, `NY` or `DC` | String |
| `observation_date` | Date of the Zillow ZHVI observation (2025-03-31). Not the export date. | Date |
| `acs_year` | End year of the five-year ACS estimates (2022) | Whole number, used as a label |
| `zhvi` | Zillow Home Value Index in dollars | Decimal |
| `log_zhvi` | Natural log of `zhvi`, the vertical axis of the scatterplot | Decimal |
| `walkability_score` | Commute-mode proxy: 0.5 × walk share + 0.4 × transit share + 0.1 × bicycle share, from 0 to 1 | Decimal |
| `is_walkable_and_affordable` | True when housing value is below **and** the proxy is above the medians of all 248 rows. A relative screen, not a measure of household affordability. | Boolean |
| `walkability_rank` | Rank of the proxy within the row's city sample; 1 is highest. Equal values share a rank. | Whole number |
| `housing_value_rank` | Rank of `zhvi` within the row's city sample; 1 is most expensive | Whole number |
| `walkability_percent_rank` | Position of the proxy within the city sample, 0 to 1 | Decimal, shown as a percentage |
| `housing_value_percent_rank` | Position of `zhvi` within the city sample, 0 to 1; higher means more expensive | Decimal, shown as a percentage |

The flag and the ranks are calculated once, in SQL, over the full sample. They
stay the same whichever cities the dashboard shows. Ranks cover each city's
analyzed rows, not every ZIP code in the city.

## Import into Tableau

1. Connect to `zcta_dashboard.csv` as a text file. It is the only data source;
   no joins are needed.
2. On the data source page, set `zcta` to **String** before building anything.
   A CSV file carries no column types, and a number type would drop leading
   zeros.
3. Check that `observation_date` is a date, `is_walkable_and_affordable` is a
   Boolean with both True and False values, and the ranks are whole numbers.
4. Use `log_zhvi` as it is. Do not switch the axis to a logarithmic scale; the
   value is already a natural log.

The summary cards use these calculations:

| Card | Tableau calculation |
|---|---|
| ZIP/ZCTAs shown | `COUNTD([zcta])` |
| Median ZIP-level home value | `MEDIAN([zhvi])` |
| Median commute-mode proxy | `MEDIAN([walkability_score])` |
| Correlation in selection (unadjusted) | `IF COUNTD([zcta]) >= 2 AND MIN([walkability_score]) < MAX([walkability_score]) AND MIN([log_zhvi]) < MAX([log_zhvi]) THEN CORR([walkability_score], [log_zhvi]) END` |

The correlation is left blank when it is undefined: fewer than two rows, or a
measure with no variation.

## Refresh

The dashboard shows a snapshot; it never connects to the database. To refresh
it after the study data changes:

1. Export to a new folder with the command above.
2. In Tableau, point the data source at the new file and refresh the extract.
3. Check every city selection against new reference values calculated from
   the new file.
4. Republish, and update the snapshot record below.

## Reference values

Calculated from the exported file, outside Tableau, for each city selection.
The dashboard should show the same counts, medians and correlations. Medians
and correlations for two cities use the combined rows; they are not averages of
the single-city values.

| Selection | Rows | Flagged rows | Median ZHVI | Median proxy | Correlation |
|---|---:|---:|---:|---:|---:|
| All three cities | 248 | 51 | $657,360 | 0.210 | 0.39 |
| Chicago | 55 | 6 | $308,234 | 0.111 | 0.11 |
| New York City | 171 | 39 | $725,256 | 0.243 | 0.07 |
| Washington DC | 22 | 6 | $583,074 | 0.157 | −0.54 |
| Chicago + New York City | 226 | 45 | $663,337 | 0.214 | 0.46 |
| Chicago + Washington DC | 77 | 12 | $343,920 | 0.119 | 0.12 |
| New York City + Washington DC | 193 | 45 | $715,046 | 0.238 | 0.05 |

Chicago and New York City together show a higher correlation (0.46) than either
city alone (0.11 and 0.07). Combining cities whose housing values sit at
different levels can create a pattern that no single city shows.

Rows for spot checks:

| ZIP/ZCTA | City | Proxy rank | Housing-value rank | Flagged |
|---|---|---:|---:|---|
| 60606 | Chicago | 1 | 32 | True |
| 60654 | Chicago | 7 | 18 | False |
| 10005 | New York City | 1 | 31 | False |
| 10452 | New York City | 5 | 169 | True |
| 20006 | Washington DC | 1 | 22 | True |
| 20001 | Washington DC | 7 | 8 | False |

The proxy ranges from 0.028 to 0.355 and `log_zhvi` from 11.64 to 15.03, so
fixed axes of 0 to 0.40 and 11.5 to 15.2 show every row.

## Snapshot record

| Item | Value |
|---|---|
| Export checked | 2026-12-02 |
| Rows | 248 (Chicago 55, New York City 171, Washington DC 22) |
| Source periods | ZHVI 2025-03-31; 2022 ACS five-year estimates |
| SHA256 of `zcta_dashboard.csv` | `4167a782bfb6958751584a3b6f7ac012217211fc74a12ad7c3e6ee98376c72e9` |
| Published dashboard | Not yet published |

Every exported value was compared with the database reader and matched
exactly. ZCTAs `10037` and `60602` are not in the file: their ACS median home
value is unavailable, so the shared analysis rules exclude them.

## Sources

**Data Provided by Zillow Group** — ZHVI, March 31, 2025
([Zillow Research](https://www.zillow.com/research/data/)).
Commuting estimates: U.S. Census Bureau, 2022 ACS five-year estimates
([ACS](https://www.census.gov/programs-surveys/acs)).
This product uses the Census Bureau Data API but is not endorsed or certified by the Census Bureau.
This is an independent analysis, with no Zillow affiliation or endorsement.
