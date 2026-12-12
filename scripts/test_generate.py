"""Check public statistics and the SVGs embedded in the README."""

import unittest

from defusedxml.ElementTree import fromstring

from scripts.generate import ROOT, Stats, render, summarize


def _repo(stars: int, languages: dict[str, int], *, fork: bool = False) -> dict:
    edges = [{"node": {"name": name}, "size": size} for name, size in languages.items()]
    return {"stargazerCount": stars, "isFork": fork, "languages": {"edges": edges}}


def _page(*repos: dict, more: bool = False) -> dict:
    reviews = [
        {"repository": {"visibility": "PUBLIC"}, "contributions": {"totalCount": 1}},
        {"repository": {"visibility": "PRIVATE"}, "contributions": {"totalCount": 9}},
    ]
    user = {
        "repositories": {"pageInfo": {"hasNextPage": more}, "nodes": repos},
        "followers": {"totalCount": 0},
        "repositoriesContributedTo": {"totalCount": 3},
        "contributionsCollection": {
            "totalRepositoriesWithContributedPullRequestReviews": len(reviews),
            "pullRequestReviewContributionsByRepository": reviews,
        },
    }
    data = {"user": user, "prs": {"issueCount": 135}, "issues": {"issueCount": 0}}
    return {"data": data}


class ProfileTests(unittest.TestCase):
    """Exercise the generator with offline GitHub responses."""

    def test_public_totals_across_pages(self) -> None:
        """Count stars on forks and exclude private reviews and fork languages."""
        pages = [
            _page(_repo(2, {"C": 40, "Python": 30}), more=True),
            _page(_repo(1, {"C": 20}), _repo(1, {"Rust": 999}, fork=True)),
        ]
        actual = summarize(pages, {"total_count": 94, "incomplete_results": False})
        expected = Stats(4, 94, 135, 0, 3, 1, 0, [("C", 60), ("Python", 30)])
        if actual != expected:
            self.fail(f"Expected {expected}, got {actual}")

    def test_partial_responses_are_rejected(self) -> None:
        """Reject truncated API results before producing any assets."""
        valid = _page(_repo(0, {"C": 20}))
        partial = _page(_repo(0, {"C": 20}))
        activity = partial["data"]["user"]["contributionsCollection"]
        activity["totalRepositoriesWithContributedPullRequestReviews"] += 1
        for pages, incomplete, reason in [
            ([], False, "Incomplete GitHub statistics"),
            ([valid], True, "Incomplete GitHub statistics"),
            ([{"errors": ["timeout"]}], False, "Incomplete GitHub statistics"),
            ([partial], False, "Incomplete review history"),
            ([_page(more=True)], False, "Incomplete repository list"),
            ([_page()], False, "Missing language data"),
        ]:
            commits = {"total_count": 0, "incomplete_results": incomplete}
            with self.subTest(pages=pages, incomplete=incomplete):
                try:
                    summarize(pages, commits)
                except ValueError as error:
                    if str(error) != reason:
                        self.fail(f"Expected {reason}, got {error}")
                else:
                    self.fail("Incomplete data accepted")

    def test_chart_uses_top_eight_only(self) -> None:
        """Scale all eight segments against the displayed language total."""
        sizes = {f"L{i}": i for i in range(1, 10)}
        commits = {"total_count": 0, "incomplete_results": False}
        stats = summarize([_page(_repo(1, sizes))], commits)
        root = fromstring(render(stats)["profile.svg"])
        bars = root.findall(".//{*}g[@clip-path='url(#meter)']/{*}rect")
        width = float(root.find(".//{*}clipPath[@id='meter']/{*}rect").get("width"))
        widths = [float(bar.get("width")) for bar in bars]
        top = range(9, 1, -1)
        expected = [round(width * size / sum(top), 4) for size in top]
        if widths != expected or round(sum(widths) - width, 3) != 0:
            self.fail(f"Expected {expected}, got {widths}")
        summary = root.findtext("{*}desc")
        if "L9 20.45%" not in summary or "L1 " in summary:
            self.fail(summary)

    def test_readme_selects_layout_by_width_only(self) -> None:
        """Keep GitHub's theme switcher from overriding the width condition."""
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        source = 'media="(max-width: 960px)" srcset="assets/mobile.svg"'
        if source not in readme or 'src="assets/profile.svg"' not in readme:
            self.fail("Missing responsive profile image")
        if "prefers-color-scheme" in readme:
            self.fail("The theme must be selected inside each SVG")

    def test_both_layouts_support_both_themes(self) -> None:
        """Keep both themes transparent and preserve escaped language names."""
        stats = Stats(4, 94, 135, 0, 3, 0, 0, [("C", 3), ("A&B", 1)])
        images = render(stats)
        if images.keys() != {"profile.svg", "mobile.svg"}:
            self.fail(f"Unexpected image names {list(images)}")
        summaries = set()
        for name, svg in images.items():
            root = fromstring(svg)
            if "eluvane" in svg or root.find("{*}rect") is not None:
                self.fail(f"Unexpected username or background in {name}")
            style = root.findtext("{*}style")
            light, _, dark = style.partition("@media (prefers-color-scheme: dark)")
            if "#191e3d" not in light or "#f3f5ff" not in dark:
                self.fail(f"Missing theme in {name}")
            summaries.add(root.findtext("{*}desc"))
        if len(summaries) != 1:
            self.fail(f"Layouts disagree {summaries}")
        summary = summaries.pop()
        if (
            stats.rank() != "C+"
            or "C+" not in summary
            or "C 75.00%, A&B 25.00%" not in summary
        ):
            self.fail(summary)

    def test_rank_sits_just_below_center_in_both_layouts(self) -> None:
        """Keep the rank eight units below center at the shared display scale."""
        stats = Stats(4, 94, 135, 0, 3, 0, 0, [("C", 1)])
        for name, svg in render(stats).items():
            root = fromstring(svg)
            x, y, width, height = map(float, root.get("viewBox").split())
            badge = root.find("{*}g/{*}text[@class='rank']/..")
            center = f"translate({x + width / 2:g} {y + height / 2 + 8:g})"
            if badge.get("transform") != center:
                self.fail(f"Misaligned rank in {name}")
            display = (int(root.get("width")), int(root.get("height")))
            expected = tuple(round(n * 0.75 / 1.03, 4) for n in (width, height))
            if display != expected:
                self.fail(f"Wrong display size in {name}")


if __name__ == "__main__":
    unittest.main()
