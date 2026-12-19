"""The design system: Weekendavisen's discipline, adapted to an Indian broadsheet.

Weekendavisen's lesson is structural, not decorative: a strict classical foundation
with quiet wit on top. The adaptation is where the two briefs meet.

* Eight columns, because an Indian broadsheet runs eight and The Hindu is described
  as an eight-column broadsheet by two independent fact-checks.
* Colour lives in the folio and the rules, never in a filled block - The Hindu's
  register is austere and a bright panel would break it.
* One device per page, not one per story. Appendix A asks for small and repeatable;
  amplitude is the thing that would make this feel unlike either paper.
* The folio names the edition city first, because Appendix B says identify the
  edition before anything else: city pages change the paper's content.

Everything here reads from config/design.yaml, so the house style is arguable in a
file rather than buried in code.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import yaml

from paperd.settings import settings

DEFAULT_TYPE = {
    "lead_headline": {"face": "serif", "weight": "bold", "size": 34, "leading": 36,
                      "ladder": [34, 30, 26, 22]},
    "inner_lead": {"face": "serif", "weight": "bold", "size": 26, "leading": 29,
                   "ladder": [26, 22, 18]},
    "std_headline": {"face": "serif", "weight": "bold", "size": 18, "leading": 21,
                     "ladder": [18, 16, 14]},
    "brief_headline": {"face": "serif", "weight": "bold", "size": 13, "leading": 15,
                       "ladder": [13, 12]},
    "body": {"face": "serif", "weight": "regular", "size": 9.5, "leading": 11.5},
}
DEFAULT_DENSITY = {"front": 0.92, "editorial": 0.88, "opinion": 0.86}


@dataclass(slots=True)
class Design:
    edition_city: str = "Bengaluru"
    type_scale: dict = field(default_factory=lambda: dict(DEFAULT_TYPE))
    density_target: dict = field(default_factory=lambda: dict(DEFAULT_DENSITY))
    colour: dict = field(default_factory=dict)
    folio_format: str = "{city} \u00b7 {section} \u00b7 {page}"
    folio_rule_pt: float = 0.75
    #: The clear space between one story and the next, in points. Ten read as a
    #: collision; a quarter of an inch is what a broadsheet leaves.
    story_gap_pt: float = 24.0
    devices_per_page: int = 1
    illustration_sections: set[str] = field(default_factory=set)
    editorial_runs_unsigned: bool = True

    # -- type -------------------------------------------------------------

    def role(self, kind: str) -> dict:
        """The type specification for a box kind: lead, standard, brief."""
        key = {"lead": "lead_headline", "inner_lead": "inner_lead",
               "standard": "std_headline", "brief": "brief_headline"}.get(
                   kind, "std_headline")
        return self.type_scale.get(key) or DEFAULT_TYPE.get(key) or DEFAULT_TYPE["std_headline"]

    def ladder(self, kind: str) -> list[int]:
        spec = self.role(kind)
        return list(spec.get("ladder") or [spec.get("size", 18)])

    # -- page -------------------------------------------------------------

    def density(self, section: str) -> float:
        return float(self.density_target.get(section, 0.92))

    def section_colour(self, section: str) -> str:
        return self.colour.get(section, "#1a1a1a")

    def folio(self, section: str, page: int) -> str:
        # The name a reader knows, not the desk key: "Science & Technology", not
        # "TECHNOLOGY". The Hindu prints section names, and so does this.
        from paperd.layout.templates import SECTION_TITLES

        title = SECTION_TITLES.get((section or "").lower(), (section or "news").title())
        return self.folio_format.format(
            city=self.edition_city, section=title.upper(), page=page)

    # -- devices ----------------------------------------------------------

    def allows_illustration(self, section: str) -> bool:
        return section in self.illustration_sections

    def unsigned(self, section: str) -> bool:
        """Appendix B: an editorial represents the paper, so it carries no byline."""
        return self.editorial_runs_unsigned and section == "editorial"


def load_design() -> Design:
    path = settings.config_dir / "design.yaml"
    if not path.exists():
        return Design()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    folio = data.get("folio") or {}
    devices = data.get("devices") or {}
    grid = data.get("grid") or {}
    return Design(
        edition_city=data.get("edition_city", "Bengaluru"),
        type_scale={**DEFAULT_TYPE, **(data.get("type_scale") or {})},
        density_target={**DEFAULT_DENSITY, **(data.get("density_target") or {})},
        colour=data.get("colour") or {},
        folio_format=folio.get("format", "{city} \u00b7 {section} \u00b7 {page}"),
        folio_rule_pt=float(folio.get("rule_pt", 0.75)),
        story_gap_pt=float(grid.get("story_gap_pt", 24.0)),
        devices_per_page=int(devices.get("per_page_limit", 1)),
        illustration_sections=set(devices.get("illustration_sections") or []),
        editorial_runs_unsigned=bool(devices.get("editorial_runs_unsigned", True)),
    )
