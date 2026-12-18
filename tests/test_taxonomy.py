"""Section classification - the editorial routing decision made at ingest time."""

from __future__ import annotations

from paperd.enrich.classify import Taxonomy, default_taxonomy


def test_odisha_beats_national_for_state_story():
    taxonomy = default_taxonomy()
    result = taxonomy.classify(
        title="Odisha Assembly passes Bill on urban land records",
        summary="The Revenue Minister told the House that the new system covers 114 urban local bodies.",
        source_section="national",
    )
    assert result.section == "odisha"
    assert result.confidence > 0.5


def test_short_keyword_does_not_fire_on_odisha():
    # Regression: a prefix match on "odi" (ODI cricket) tagged every Odisha
    # story as cricket, and "ai" matched "air".
    taxonomy = default_taxonomy()
    result = taxonomy.classify(
        title="Mahanadi tribunal to hear Odisha and Chhattisgarh on water sharing",
        summary="Both States will submit their claims before the tribunal next week.",
        body="The dispute concerns the flow of the Mahanadi river and the sharing of water during the dry season.",
    )
    assert result.section == "odisha"
    assert "cricket" not in result.topics
    assert "ai" not in result.topics


def test_cricket_topic_and_sport_section():
    taxonomy = default_taxonomy()
    result = taxonomy.classify(
        title="India beat Australia by six wickets in the Boxing Day Test",
        summary="The captain said the bowlers set up the win on the fourth morning.",
        body="Cricket Australia confirmed a record attendance for a Test match at the ground.",
    )
    assert result.section == "sport"
    assert "cricket" in result.topics


def test_markets_beats_generic_business():
    taxonomy = default_taxonomy()
    result = taxonomy.classify(
        title="Sensex closes 480 points higher, Nifty ends above 26,000",
        summary="Foreign institutional investors bought equities worth 2,100 crore.",
        source_section="business",
    )
    assert result.section == "markets"


def test_fact_check_priority_wins():
    taxonomy = default_taxonomy()
    result = taxonomy.classify(
        title="Fact check: viral claim about free laptops is misleading",
        summary="The scheme ended in 2023 and the image is from another State.",
        source_section="national",
    )
    assert result.section == "fact_check"


def test_source_section_prior_when_no_keywords_match():
    taxonomy = default_taxonomy()
    result = taxonomy.classify(title="A quiet Tuesday in the capital", source_section="editorial")
    assert result.section == "editorial"
    assert result.confidence <= 0.35


def test_no_evidence_falls_back_to_default():
    taxonomy = default_taxonomy()
    result = taxonomy.classify(title="Zzz")
    assert result.section == taxonomy.default_section


def test_configured_taxonomy_file_loads():
    taxonomy = Taxonomy.load("config/taxonomy.yaml")
    assert "odisha" in taxonomy.sections
    assert taxonomy.priorities["odisha"] > taxonomy.priorities["national"]
    assert taxonomy.label_for("fact_check") == "Fact Check"
    # source_section_map from the YAML is honoured
    assert taxonomy.canonical_section("sci-tech") == "technology"


def test_topics_are_capped():
    taxonomy = default_taxonomy()
    result = taxonomy.classify(
        title="Election, court, monsoon, power, farmer, cricket, ISRO, RBI, AI and budget news",
        summary="Everything at once.",
    )
    assert len(result.topics) <= 8
