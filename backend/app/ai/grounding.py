"""Checks that numbers in generated text come from real data.

A model asked to describe products or listings may invent a price, a capacity or a
warranty period. Text is compared against the data it was given (catalogue rows,
retrieved knowledge and what the user typed): any multi-digit number it contains that is
absent from all of them is reported. This is a coarse safety net, not proof of
correctness: it cannot catch a wrong claim that reuses a legitimate number.
"""

import re
from collections.abc import Iterator

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _normalise(token: str) -> str:
    token = token.replace(",", "")
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token


def number_spans(text: str) -> Iterator[tuple[str, int, int]]:
    """(normalised number, start, end) for every number in `text`."""
    for match in _NUMBER.finditer(text):
        yield _normalise(match.group()), match.start(), match.end()


def numbers_in(text: str) -> set[str]:
    return {_normalise(m) for m in _NUMBER.findall(text)}


def ungrounded_numbers(
    generated: str,
    sources: list[str],
    allowed: set[int] | None = None,
    min_digits: int = 2,
) -> set[str]:
    """Numbers (of at least `min_digits` digits) in `generated` found in none of `sources`.

    The default ignores single digits (list numbers, "3 products"); text that must not
    contain any unsupported figure, such as a listing description, passes 1. `allowed`
    lists extra integers that are legitimate counts, for example the products found.
    """
    known: set[str] = set()
    for source in sources:
        known |= numbers_in(source)
    permitted = {str(value) for value in (allowed or set())}
    return {
        number
        for number in numbers_in(generated)
        if len(number.replace(".", "")) >= min_digits
        and number not in known
        and number not in permitted
    }
