"""Build the profile SVGs with the authenticated GitHub CLI."""

import asyncio
import json
import shutil
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from string import Template
from subprocess import CalledProcessError
from xml.sax.saxutils import escape

from defusedxml.ElementTree import fromstring

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
TEMPLATE = Template((SCRIPTS / "profile.svg.in").read_text(encoding="utf-8"))
LAYOUTS = {
    "profile": (1088, 304, "0 0", "616 0"),
    "mobile": (496, 736, "12 0", "12 432"),
}
LONG_NAME = 10
INSET = 0.015


@dataclass(frozen=True)
class Stats:
    """Public activity totals and the eight largest languages by byte count."""

    stars: int
    commits: int
    prs: int
    issues: int
    contributed: int
    reviews: int
    followers: int
    languages: list[tuple[str, int]]

    def rank(self) -> str:
        """Match the all-time commit scale in GitHub Stats Extended."""
        score = (
            2 * (1 - 2 ** (-self.commits / 1000))
            + 3 * (1 - 2 ** (-self.prs / 50))
            + (1 - 2 ** (-self.issues / 25))
            + (1 - 2 ** (-self.reviews / 2))
            + 4 * self.stars / (50 + self.stars)
            + self.followers / (10 + self.followers)
        )
        percentile = 100 * (1 - score / 12)
        limits = (1, 12.5, 25, 37.5, 50, 62.5, 75, 87.5)
        grades = ("S", "A+", "A", "A-", "B+", "B", "B-", "C+", "C")
        return grades[bisect_left(limits, percentile)]


def summarize(pages: list[dict], commits: dict) -> Stats:
    """Combine complete GitHub responses and exclude forks from language totals."""
    if (
        not pages
        or commits["incomplete_results"]
        or any(p.get("errors") for p in pages)
    ):
        message = "Incomplete GitHub statistics"
        raise ValueError(message)
    data = pages[0]["data"]
    user = data["user"]
    activity = user["contributionsCollection"]
    reviews = activity["pullRequestReviewContributionsByRepository"]
    if activity["totalRepositoriesWithContributedPullRequestReviews"] > len(reviews):
        message = "Incomplete review history"
        raise ValueError(message)

    repos = [page["data"]["user"]["repositories"] for page in pages]
    if repos[-1]["pageInfo"]["hasNextPage"]:
        message = "Incomplete repository list"
        raise ValueError(message)

    stars = 0
    languages = Counter()
    for batch in repos:
        for repo in batch["nodes"]:
            stars += repo["stargazerCount"]
            if repo["isFork"]:
                continue
            for edge in repo["languages"]["edges"]:
                languages[edge["node"]["name"]] += edge["size"]
    if max(languages.values(), default=0) <= 0:
        message = "Missing language data"
        raise ValueError(message)

    return Stats(
        stars=stars,
        commits=commits["total_count"],
        prs=data["prs"]["issueCount"],
        issues=data["issues"]["issueCount"],
        contributed=user["repositoriesContributedTo"]["totalCount"],
        reviews=sum(
            review["contributions"]["totalCount"]
            for review in reviews
            if review["repository"]["visibility"] == "PUBLIC"
        ),
        followers=user["followers"]["totalCount"],
        languages=languages.most_common(8),
    )


async def _api(gh: str, *args: str) -> bytes:
    process = await asyncio.create_subprocess_exec(
        gh,
        "api",
        *args,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(60):
            data, _ = await process.communicate()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode:
        raise CalledProcessError(process.returncode, [gh, "api", args[0]])
    return data


async def fetch_stats() -> Stats:
    """Fetch repository pages and the public commit count in parallel."""
    gh = shutil.which("gh")
    if gh is None:
        message = "GitHub CLI (gh) was not found"
        raise FileNotFoundError(message)
    query = (SCRIPTS / "profile.graphql").read_text(encoding="utf-8")
    pages, commits = await asyncio.gather(
        _api(gh, "graphql", "--paginate", "--slurp", "-f", f"query={query}"),
        _api(gh, "search/commits?per_page=1&q=author:eluvane+is:public"),
    )
    return summarize(json.loads(pages), json.loads(commits))


def render(stats: Stats) -> dict[str, str]:
    """Render both layouts with a shared language scale."""
    total = sum(size for _, size in stats.languages)
    bars, labels, descriptions = [], [], []
    offset = 0
    for index, (name, size) in enumerate(stats.languages):
        color = f"var(--lang-{index + 1})"
        start = 424 * offset / total
        offset += size
        end = 424 * offset / total
        bars.append(
            f'<rect x="{start:.4f}" width="{end - start:.4f}" '
            f'height="12" fill="{color}"/>',
        )
        column, row = divmod(index, 4)
        fit = ""
        if len(name) >= LONG_NAME:
            fit = ' textLength="100" lengthAdjust="spacingAndGlyphs"'
        percent = f"{100 * size / total:.2f}%"
        labels.append(
            f'<g transform="translate({column * 224} {152 + row * 40})">'
            f'<circle cx="30" cy="-8" r="6" fill="{color}"/>'
            f'<text class="label" x="48"{fit}>{escape(name)}</text>'
            f'<g class="value"><text x="224">{percent}</text></g></g>',
        )
        descriptions.append(f"{name} {percent}")

    images = {}
    for layout, (width, height, activity, languages) in LAYOUTS.items():
        dx, dy = width * INSET, height * INSET
        svg = TEMPLATE.substitute(
            vars(stats),
            width=width * 3 // 4,
            height=height * 3 // 4,
            viewport=f"{-dx:g} {-dy:g} {width + 2 * dx:g} {height + 2 * dy:g}",
            activity_origin=activity,
            languages_origin=languages,
            star=f"{width // 2} {height // 2 + 8}",
            rank=stats.rank(),
            languages=escape(", ".join(descriptions)),
            bars="\n      ".join(bars),
            labels="\n    ".join(labels),
        )
        fromstring(svg, forbid_dtd=True)
        images[f"{layout}.svg"] = svg
    return images


def main() -> None:
    """Validate both images before replacing the README assets."""
    images = render(asyncio.run(fetch_stats()))

    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    for name, svg in images.items():
        (assets / name).write_text(svg, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
