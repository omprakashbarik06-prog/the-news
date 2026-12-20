"""Ask the text what language it is in, not the feed.

One edition printed a Finnish article and a Portuguese one across the top of page 10.
Both were stored as "en", because the pipeline took the language from the feed that
carried them:

    language=item.language or spec.language

A feed's language is a statement about the channel. A source configured as English - or
one that says nothing and defaults to English - stamps every item it carries as English,
and the `language_not_english` filter never fires because nothing ever disagreed.
"""

from __future__ import annotations

import datetime as dt

import pytest

from paperd.editorial.filters import Candidate, why_unprintable
from paperd.language import language_of, looks_english

FINNISH = ("Tutustu kuin olisin saanut todella, todella, jotka kyyt ystävänsä vatsan. "
           "Olen aina ollut sitä mieltä, että ihmisen pitää uskaltaa lähteä liikkeelle.")
PORTUGUESE = ("Revitalização leva arte e novas cores a parada de ônibus na Ásia Norte. "
              "A prefeitura informou que o projeto será concluído até o fim do ano.")
ENGLISH = ("The Delhi High Court on Friday directed the police to register an FIR over "
           "the alleged inclusion of a name in the electoral roll, saying the complaint "
           "disclosed a cognisable offence that warranted investigation.")
HINDI = "लोकसभा में विपक्ष ने सरकार से सवाल पूछे और कहा कि जनता को जवाब चाहिए।"


@pytest.mark.parametrize("text", [FINNISH, PORTUGUESE, HINDI])
def test_copy_in_another_language_is_not_english(text):
    assert not looks_english(text)


@pytest.mark.parametrize("text", [
    ENGLISH,
    "Death toll in migrant shipwreck rises to 40 including children",
    "Sensex closes 210 points higher; Nifty ends above 25,700",
])
def test_english_is_left_alone(text):
    assert looks_english(text)


def test_an_empty_or_numeric_string_is_not_condemned():
    """A table of figures is not a foreign language."""
    for text in ("", "   ", "25,729 +68 +0.3%", "2026-12-20"):
        assert looks_english(text)


def test_the_language_of_a_story_is_read_from_its_words():
    assert language_of("A headline in English", ENGLISH) == "en"
    assert language_of("Revitalização leva arte", PORTUGUESE) == "other"


def _candidate(headline: str, summary: str, body: str, declared: str = "en") -> Candidate:
    return Candidate(story_id=1, headline=headline, summary=summary, body_text=body,
                     body_words=300, has_body=True, language=declared,
                     published_at=dt.datetime.now(dt.timezone.utc))


def test_the_editorial_filter_rejects_copy_that_is_not_english():
    """The case that printed: declared English, written in Finnish."""
    reason = why_unprintable(_candidate("Tutustu kuin olisin saanut", FINNISH[:120], FINNISH))
    assert reason and reason[0] == "language_not_english"


def test_the_editorial_filter_still_passes_english():
    assert why_unprintable(_candidate("Delhi court directs police", ENGLISH[:100], ENGLISH)) is None


def test_a_declared_foreign_language_is_still_rejected():
    """The old check is kept: a feed that admits it is not English is believed."""
    reason = why_unprintable(_candidate("A headline", "A summary", ENGLISH, declared="fi"))
    assert reason and reason[0] == "language_not_english"
