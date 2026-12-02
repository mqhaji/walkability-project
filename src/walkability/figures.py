"""Save study charts and maps without opening a display window."""

from pathlib import Path

import pandas as pd
import seaborn as sns
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from walkability.config import ACS_YEAR, ZHVI_DATE

# Source credit printed on the charts that are published in docs/figures.
SOURCE_LINES = (
    f"Data Provided by Zillow Group (ZHVI, {ZHVI_DATE:%B} {ZHVI_DATE.day}, "
    f"{ZHVI_DATE.year}).",
    f"Commuting estimates: U.S. Census Bureau, {ACS_YEAR} ACS five-year estimates.",
)
SOURCE_NOTE = " ".join(SOURCE_LINES)


class GeometryInputError(ValueError):
    """The requested maps have missing, unreadable or incomplete shapes."""


def _figure(size: tuple[float, float]) -> Figure:
    figure = Figure(figsize=size)
    FigureCanvasAgg(figure)
    return figure


def _save(figure: Figure, destination: Path, caption: str) -> None:
    figure.text(0.5, 0.02, caption, ha="center", va="bottom", fontsize=9, wrap=True)
    figure.tight_layout(rect=(0, 0.13, 1, 1))
    try:
        figure.savefig(destination, dpi=160)
    finally:
        figure.clear()


def save_city_relationships(features: pd.DataFrame, output_dir: Path) -> None:
    """Plot the same score and log-housing-value rows together and by city.

    All panels use the same axes. Correlations describe the plotted rows;
    no regression lines or additional models are fitted.
    """
    colors = {
        "Chicago": "#0072B2",
        "New York City": "#D55E00",
        "Washington DC": "#009E73",
    }
    figure = _figure((10, 8))
    axes = figure.subplots(2, 2, sharex=True, sharey=True)
    panels = [("All three cities", features)] + [
        (city, features.loc[features["Study_Area"].eq(city)]) for city in colors
    ]
    for ax, (title, observations) in zip(axes.flat, panels):
        for city, group in observations.groupby("Study_Area", sort=True):
            ax.scatter(
                group["Walkability_Score"],
                group["Log_ZHVI"],
                color=colors[city],
                label=city.replace("Washington DC", "Washington, DC"),
                s=23,
                alpha=0.7,
                edgecolors="none",
            )
        correlation = "r not available"
        if (
            len(observations) >= 2
            and observations["Walkability_Score"].nunique() > 1
            and observations["Log_ZHVI"].nunique() > 1
        ):
            value = observations["Walkability_Score"].corr(observations["Log_ZHVI"])
            correlation = f"r = {value:.2f}"
        label = title.replace("Washington DC", "Washington, DC")
        ax.set_title(f"{label} | n = {len(observations)} | {correlation}", fontsize=11)
        ax.grid(alpha=0.18)
        ax.set_axisbelow(True)
    axes[0, 0].legend(fontsize=8, loc="lower right", frameon=False)
    for ax in axes[-1]:
        ax.set_xlabel("Commute-mode walkability score")
    for ax in axes[:, 0]:
        ax.set_ylabel("Natural log of ZHVI")
    figure.suptitle("The pooled relationship does not hold in every city", fontsize=15)
    _save(
        figure,
        output_dir / "city_relationships.png",
        "Each point is one ZIP/ZCTA; all panels use the same scales.\n"
        "r is the Pearson correlation, not an adjusted or causal effect.\n"
        + SOURCE_NOTE,
    )


def save_diagnostics(
    features: pd.DataFrame,
    results: dict[str, pd.DataFrame | pd.Series],
    output_dir: Path,
) -> None:
    """Save five charts from the analysis columns and existing model results.

    The output folder must already exist. Cluster assignments must match all
    analysis rows so a join cannot silently leave observations out of a plot.
    """
    clustered = features.merge(
        results["cluster_assignments"], on=["Study_Area", "ZIP"], validate="one_to_one"
    )
    if len(clustered) != len(features) or len(clustered) != len(
        results["cluster_assignments"]
    ):
        raise ValueError(
            "Cluster assignments must cover every analytical observation exactly once."
        )
    columns = [
        "Log_ZHVI",
        "Walkability_Score",
        "Income_to_Rent",
        "Home_Value_to_Income",
        "Walk_Share",
        "Transit_Share",
        "Bike_Share",
        "Car_Share",
        "Commute_Min",
        "Rent_Share",
        "Owner_Share",
        "College_Grad_Share",
        "Population_k",
    ]
    figure = _figure((12, 10))
    ax = figure.subplots()
    sns.heatmap(
        features[columns].corr(),
        annot=True,
        cmap="coolwarm",
        fmt=".2f",
        square=True,
        cbar_kws={"shrink": 0.7},
        ax=ax,
    )
    ax.set_title("Housing and mobility correlations")
    _save(
        figure,
        output_dir / "correlations.png",
        "Pairwise associations describe this sample; they do not establish causal effects.",
    )

    figure = _figure((11, 5))
    axes = figure.subplots(1, 2)
    quality = results["cluster_quality"]
    panels = [("inertia", "KMeans dispersion"), ("silhouette", "KMeans separation")]
    for ax, (column, title) in zip(axes, panels):
        ax.plot(quality["k"], quality[column], marker="o")
        ax.set(title=title, xlabel="Number of clusters", ylabel=column.capitalize())
    _save(
        figure,
        output_dir / "cluster_diagnostics.png",
        "Compare dispersion and separation across candidate cluster counts; clustering is exploratory.",
    )

    figure = _figure((10, 7))
    ax = figure.subplots()
    sns.scatterplot(
        data=clustered,
        x="Walkability_Score",
        y="Log_ZHVI",
        hue="Cluster",
        palette="Set2",
        s=60,
        edgecolor="k",
        ax=ax,
    )
    ax.set(
        title="Exploratory ZIP/ZCTA profiles",
        xlabel="Walkability score",
        ylabel="Log ZHVI",
    )
    _save(
        figure,
        output_dir / "cluster_profiles.png",
        "Colors identify four-feature KMeans profiles, not ranked neighborhood types or causal groups.",
    )

    figure = _figure((9, 7))
    ax = figure.subplots()
    results["lasso_coefficients"].sort_values().plot.barh(ax=ax)
    ax.axvline(0, color="black", linewidth=1)
    ax.set(
        title="Lasso coefficients after city-grouped penalty selection",
        xlabel="Coefficient on standardized predictor",
    )
    _save(
        figure,
        output_dir / "lasso_coefficients.png",
        "Full-sample coefficients describe the fitted model; held-out-city predictions measure transfer.",
    )
    save_city_relationships(features, output_dir)


def save_maps(features: pd.DataFrame, geometry_path: Path, output_dir: Path) -> int:
    """Match one Census shape to each analysis row and use a shared color scale."""
    import geopandas as gpd

    try:
        geometry = gpd.read_file(geometry_path)
    except (OSError, RuntimeError, ValueError):
        raise GeometryInputError(
            "Could not read ZCTA geometry. Check --geometry-file and keep the "
            "shapefile and its sidecar files together; see README.md."
        ) from None
    if "ZCTA5CE20" not in geometry:
        raise GeometryInputError("Geometry must contain the ZCTA5CE20 field.")
    geometry["ZIP"] = geometry["ZCTA5CE20"].astype("string").str.zfill(5)
    geometry = geometry.loc[geometry["ZIP"].isin(features["ZIP"]), ["ZIP", "geometry"]]
    if geometry["ZIP"].duplicated().any() or set(geometry["ZIP"]) != set(
        features["ZIP"]
    ):
        raise GeometryInputError(
            "Each analytical ZCTA must match exactly one geometry."
        )
    mapped = geometry.merge(features, on="ZIP", validate="one_to_one")
    if mapped.geometry.isna().any() or mapped.geometry.is_empty.any():
        raise GeometryInputError("Analytical ZCTAs must have nonempty geometry.")
    if not mapped.geometry.is_valid.all():
        raise GeometryInputError(
            "Analytical ZCTAs contain invalid geometry; check the source file."
        )
    low, high = features["Walkability_Score"].agg(["min", "max"])
    cities = [
        ("Chicago", "chicago"),
        ("New York City", "new_york_city"),
        ("Washington DC", "washington_dc"),
    ]
    for city, slug in cities:
        subset = mapped.loc[mapped["Study_Area"].eq(city)]
        if subset.empty:
            raise GeometryInputError("A study area has no mapped observations.")
        figure = _figure((8, 8))
        ax = figure.subplots()
        subset.plot(
            column="Walkability_Score",
            cmap="YlGnBu",
            linewidth=0.3,
            edgecolor="white",
            legend=True,
            vmin=low,
            vmax=high,
            ax=ax,
        )
        ax.set_title(f"Commute-mode walkability in {city}")
        ax.set_axis_off()
        _save(
            figure,
            output_dir / f"map_{slug}.png",
            "Retained ZCTAs use the same score scale across cities; boundaries do not define neighborhoods.",
        )
    return len(mapped)
