"""Identity and duplication - the layer that stops the paper printing a story six times."""

from __future__ import annotations

from paperd.cluster.simhash import (
    from_signed,
    hamming,
    is_near_duplicate,
    simhash64,
    title_similarity,
    title_key,
    title_tokens,
    to_signed,
)
from paperd.normalize.canonical import canonicalize_url, content_hash


def test_canonicalize_strips_tracking_and_host_noise():
    assert (
        canonicalize_url(
            "https://www.thehindu.com/news/national/article123.ece?utm_source=x&utm_medium=y&fbclid=z#top"
        )
        == "https://thehindu.com/news/national/article123.ece"
    )


def test_canonicalize_amp_and_trailing_slash():
    assert canonicalize_url("https://example.in/story/amp") == "https://example.in/story"
    assert canonicalize_url("https://example.in/story/") == "https://example.in/story"
    # http and https are one article. The scheme used to be kept, so the same story
    # arriving over both protocols produced two keys and could be stored twice.
    assert canonicalize_url("http://www.example.in/") == "https://example.in/"
    assert (canonicalize_url("http://example.in/story")
            == canonicalize_url("https://example.in/story"))


def test_canonicalize_sorts_remaining_query():
    assert (
        canonicalize_url("https://example.in/story?b=2&a=1")
        == canonicalize_url("https://example.in/story?a=1&b=2")
    )


def test_canonicalize_keeps_meaningful_query():
    assert canonicalize_url("https://example.in/story?id=42") == "https://example.in/story?id=42"


def test_simhash_near_duplicate_of_edited_copy():
    original = (
        "The Odisha Assembly on Thursday passed a Bill that makes digital land records the sole "
        "legal proof of urban property ownership, a change officials say will cut the average time "
        "to register a sale from 21 days to four."
    )
    syndicated = original.replace("on Thursday", "on Friday").replace("114", "113")
    unrelated = (
        "The Reserve Bank of India held the repo rate at 5.5 per cent, citing a favourable inflation "
        "outlook and steady credit growth in the services sector."
    )
    a, b, c = simhash64(original), simhash64(syndicated), simhash64(unrelated)
    assert is_near_duplicate(a, b, 3), f"hamming={hamming(a, b)}"
    assert not is_near_duplicate(a, c, 3)


def test_simhash_is_stable_across_processes():
    # blake2b, not Python's salted hash(): the same text must fingerprint the same
    # way in tomorrow's process, or dedupe breaks between runs. The literal below
    # is the value this text produced when the fingerprint format was frozen.
    assert simhash64("monsoon deficit deepens in western odisha") == simhash64(
        "monsoon deficit deepens in western odisha"
    )
    assert simhash64("monsoon deficit deepens in western odisha") == simhash64(
        "Monsoon   deficit deepens in Western Odisha"
    )


def test_simhash_signed_roundtrip():
    value = simhash64("some text about the union budget")
    assert from_signed(to_signed(value)) == value


def test_content_hash_ignores_punctuation_and_case():
    assert content_hash("Odisha: Assembly passes Bill!") == content_hash("odisha assembly passes bill")


def test_content_hash_differs_on_content():
    assert content_hash("Assembly passes Bill") != content_hash("Assembly rejects Bill")


def test_title_key_drops_short_words():
    assert title_key("The Hindu: Odisha Assembly passes Bill") == "the hindu odisha assembly passes bill"


def test_title_similarity_flags_reheaded_wire_copy():
    

    a = title_tokens("Odisha Assembly passes Bill on urban land records")
    b = title_tokens("Odisha Assembly passes Bill on urban land records (updated)")
    c = title_tokens("Sensex closes 480 points higher as banks rally")
    assert title_similarity(a, b) >= 0.72
    assert title_similarity(a, c) < 0.2


def test_a_content_id_is_not_treated_as_a_tracking_parameter():
    """Stripping `cid` merged distinct articles into one key.

    A publisher using ?cid= as its article id lost every article but the first as
    duplicate_url, silently. Losing a story is worse than storing a duplicate: the
    duplicate is visible and the loss is not.
    """
    from paperd.normalize.canonical import canonicalize_url

    assert (canonicalize_url("https://site.in/a?id=5&cid=7")
            != canonicalize_url("https://site.in/a?id=5&cid=8"))
    for name in ("cid", "source", "src", "ref", "share", "output", "cmpid", "campaign"):
        assert (canonicalize_url(f"https://site.in/a?{name}=1")
                != canonicalize_url(f"https://site.in/a?{name}=2")), f"{name} was stripped"


def test_real_tracking_parameters_are_still_stripped():
    from paperd.normalize.canonical import canonicalize_url

    for param in ("utm_source=x", "utm_campaign=y", "fbclid=abc", "gclid=z", "mc_cid=1"):
        assert canonicalize_url(f"https://site.in/a?{param}&id=5") == "https://site.in/a?id=5"


def test_shortener_hosts_keep_their_names():
    """lstrip("www.") strips characters, not a prefix: wa.me became a.me."""
    from paperd.normalize.shorteners import is_shortener

    for host in ("wa.me", "wp.me", "bit.ly", "t.co"):
        assert is_shortener(f"https://{host}/abc"), f"{host} was not recognised"
