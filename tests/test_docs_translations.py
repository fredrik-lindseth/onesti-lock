"""The Norwegian README and user guide say the same as the English ones.

The prose cannot be compared, but its skeleton can: headings, links, images,
code blocks, tables and footnotes. A section, link or example that is changed
in one edition only turns up here. Links to a heading are compared by which
heading they reach, since its name is translated, and followed for real, so an
anchor that leads nowhere fails too.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
# English page, Norwegian page.
EDITIONS = {"README.md": "README.nb.md", "docs/user-guide.md": "docs/user-guide.nb.md"}
IMAGES = {"images/unlock-notification.svg": "images/unlock-notification.nb.svg"}
ENGLISH = {norwegian: english for english, norwegian in (EDITIONS | IMAGES).items()}
PAIRS = [pytest.param(english, norwegian, id=english) for english, norwegian in EDITIONS.items()]

FENCE = re.compile(r"^(```.*?^```)$", re.MULTILINE | re.DOTALL)
HEADING = re.compile(r"^(#+) +(.+?)\s*$", re.MULTILINE)
TARGET = re.compile(r"\]\(([^)\s]+)\)|<img[^>]* src=\"([^\"]+)\"")
INLINE_CODE = re.compile(r"`([^`\n]+)`")


def _read(page: str) -> str:
    return (REPO / page).read_text(encoding="utf-8")


def _prose(text: str) -> str:
    return FENCE.sub("", text)


def _headings(text: str) -> list[tuple[str, str]]:
    return HEADING.findall(_prose(text))


def _anchors(text: str) -> list[str]:
    """The anchor GitHub gives each heading, in order."""
    found: list[str] = []
    for _, title in _headings(text):
        title = re.sub(r"<[^>]+>", "", title)
        title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title).strip().lower()
        slug = re.sub(r"[^\w\- ]", "", title).replace(" ", "-")
        repeats = sum(re.fullmatch(rf"{re.escape(slug)}(-\d+)?", earlier) is not None for earlier in found)
        found.append(f"{slug}-{repeats}" if repeats else slug)
    return found


def _links(page: str) -> list[str]:
    """Every link and image target, as written."""
    return [link or image for link, image in TARGET.findall(_prose(_read(page)))]


def _destination(page: str, target: str) -> tuple[str, int | str | None]:
    """Where a target leads: the file in its English edition, and which heading."""
    if re.match(r"[a-z]+:", target):
        return target, None
    path, _, anchor = target.partition("#")
    file = ((REPO / page).parent / path).resolve().relative_to(REPO).as_posix() if path else page
    assert (REPO / file).exists(), f"{page} links to {target}, which does not exist"
    if not anchor:
        return ENGLISH.get(file, file), None
    anchors = _anchors(_read(file))
    assert anchor in anchors, f"{page} links to {target}, and {file} has no such heading"
    return ENGLISH.get(file, file), anchors.index(anchor)


def _tables(text: str) -> list[int]:
    """The number of rows in each table."""
    return [len(block.splitlines()) for block in re.findall(r"(?:^\|.*\n?)+", _prose(text), re.MULTILINE)]


@pytest.mark.parametrize(("english", "norwegian"), PAIRS)
def test_the_headings_have_the_same_structure(english: str, norwegian: str) -> None:
    levels = [[len(marks) for marks, _ in _headings(_read(page))] for page in (english, norwegian)]
    assert levels[0] == levels[1]


@pytest.mark.parametrize(("english", "norwegian"), PAIRS)
def test_the_links_lead_to_the_same_places(english: str, norwegian: str) -> None:
    """Sorted, since a translated sentence may name two things in the other order."""
    found = [sorted(map(repr, (_destination(page, link) for link in _links(page)))) for page in (english, norwegian)]
    assert found[0] == found[1]


@pytest.mark.parametrize(("english", "norwegian"), PAIRS)
def test_the_code_blocks_are_the_same(english: str, norwegian: str) -> None:
    assert FENCE.findall(_read(english)) == FENCE.findall(_read(norwegian))


@pytest.mark.parametrize(("english", "norwegian"), PAIRS)
def test_the_names_in_code_type_are_the_same(english: str, norwegian: str) -> None:
    """Actions, attributes and entity ids are not translated."""
    assert set(INLINE_CODE.findall(_prose(_read(english)))) == set(INLINE_CODE.findall(_prose(_read(norwegian))))


@pytest.mark.parametrize(("english", "norwegian"), PAIRS)
def test_the_tables_and_footnotes_match(english: str, norwegian: str) -> None:
    assert _tables(_read(english)) == _tables(_read(norwegian))
    footnotes = [sorted(re.findall(r"\[\^\w+\]:?", _read(page))) for page in (english, norwegian)]
    assert footnotes[0] == footnotes[1]


@pytest.mark.parametrize(("english", "norwegian"), PAIRS)
def test_each_edition_opens_with_a_link_to_the_other_and_keeps_to_its_own(english: str, norwegian: str) -> None:
    for page, other, label in ((english, norwegian, "Norsk"), (norwegian, english, "English")):
        switch = f"[{label}]({Path(other).name})"
        assert _read(page).splitlines()[2] == switch
        others = set(EDITIONS.values()) | set(IMAGES.values()) if page == english else set(EDITIONS) | set(IMAGES)
        strays = [
            link
            for link in _links(page)[_links(page).index(Path(other).name) + 1 :]
            if not re.match(r"[a-z]+:|#", link)
            and ((REPO / page).parent / link.partition("#")[0]).resolve().relative_to(REPO).as_posix() in others
        ]
        assert strays == [], f"{page} sends the reader to the other language"


@pytest.mark.parametrize(("page", "language"), [("README.md", "en"), ("README.nb.md", "nb")])
def test_the_readme_uses_the_words_on_the_screen(page: str, language: str) -> None:
    """The menu under Configure and the notifications form, as that language shows them."""
    path = REPO / "custom_components" / "onesti_lock" / "translations" / f"{language}.json"
    strings = json.loads(path.read_text(encoding="utf-8"))
    steps = strings["options"]["step"]
    shown = [
        *steps["init"]["menu_options"].values(),
        *steps["notifications"]["data"].values(),
        *strings["selector"]["notify_level"]["options"].values(),
    ]
    text = _read(page)
    assert [label for label in shown if f"**{label}**" not in text and f"→ {label}**" not in text] == []


def test_the_guard_against_a_dead_anchor_sees_one() -> None:
    with pytest.raises(AssertionError, match="no such heading"):
        _destination("README.nb.md", "#security")
