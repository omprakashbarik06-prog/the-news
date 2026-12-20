

def test_the_plan_is_fifteen_pages_in_the_operators_order():
    """The paper is exactly these pages, in this sequence.

    Page 16 of the operator's table - Classifieds and public notices - is deliberately
    absent: the paper carries no tenders, notices, obituaries or advertisements, so a
    page for them would be fifteen columns of white.
    """
    import yaml

    from paperd.settings import settings

    data = yaml.safe_load((settings.config_dir / "pages.yaml").read_text(encoding="utf-8"))
    pages = data["pages"]
    assert data.get("fixed") is True, "the plan must declare itself fixed"
    # fifteen news pages plus the back page
    assert len(pages) == 16, f"the plan has {len(pages)} pages"
    assert [p["page"] for p in pages] == list(range(1, 17))

    # pages 6 and 7 are the local pages of the Bhubaneswar edition: the capital's civic
    # news, then the rest of Odisha
    expected = ["front", "national", "states", "editorial", "opinion", "city", "odisha",
                "courts", "world", "analysis", "business", "markets", "sport", "sport",
                "science", "back"]
    assert [p["section"] for p in pages] == expected


def test_a_fixed_plan_prints_every_page_even_an_empty_one():
    """Page 6 is the City page whether the city desk filed copy or not."""
    from paperd.layout.compose import compose_fixed, empty_page

    pages = {1: ("front", []), 2: ("national", [])}
    composed = compose_fixed(pages)
    assert [p.number for p in composed] == [1, 2]

    blank = empty_page(6, "city")
    assert blank.number == 6
    assert blank.section == "city"
    assert blank.boxes == []
    assert "CITY" in blank.folio.upper() and blank.folio.endswith("6")


def test_an_empty_planned_page_is_not_a_blocker():
    """A quiet desk must not withhold the whole paper."""
    from paperd.layout.design import load_design
    from paperd.qa.gate import gate

    model = {"fixed_pages": True,
             "pages": [{"page": 1, "section": "front", "colour": "#111",
                        "folio": "Bhubaneswar \u00b7 FRONT \u00b7 1", "boxes": []}]}
    report = gate(model, load_design())
    assert report.blockers == [], f"an empty planned page blocked: {report.blockers}"
