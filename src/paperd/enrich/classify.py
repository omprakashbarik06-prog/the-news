"""Desk classification (stage 4, the part ingest needs): where a story belongs in the paper.

The ingest stage must answer "which page would the editor put this on" *before*
the editorial stage runs, because selection is per-section (you want 40 national
stories, not 400 mixed ones). Classification is deliberately transparent: a
keyword score over title/summary/body plus the feed's own section as a prior.
No model call, so a run is free, reproducible and debuggable - and a wrong call
is visible in ``section_confidence``.

Taxonomy is config-driven (``config/desks.yaml``); the built-in default
mirrors a Hindu-style Indian broadsheet with an Odisha page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

DEFAULT_TAXONOMY: dict[str, Any] = {
    "default_section": "national",
    "sections": {
        "front": {"label": "Page 1", "keywords": [], "priority": 0.0},
        "national": {
            "label": "National",
            "keywords": [
                "parliament", "lok sabha", "rajya sabha", "government", "centre", "ministry",
                "supreme court", "high court", "election commission", "cabinet", "prime minister",
                "home ministry", "governor", "chief minister", "policy", "bill", "ordinance",
            ],
        },
        "odisha": {
            "label": "Odisha",
            "keywords": [
                "odisha", "odisha govt", "bhubaneswar", "cuttack", "puri", "rourkela", "sambalpur",
                "berhampur", "balasore", "bhadrak", "koraput", "kalahandi", "jagatsinghpur",
                "mayurbhanj", "keonjhar", "sundargarh", "ganjam", "khordha", "angul", "dhenkanal",
                "jajpur", "kendrapara", "nabarangapur", "rayagada", "malkangiri", "nayagarh",
                "boudh", "subarnapur", "deogarh", "jharsuguda", "bargarh", "nuapada", "jagannath",
                "srimandir", "ratna bhandar", "mohapatra", "biju janata dal", "bjp odisha",
            ],
            "priority": 1.8,
        },
        "states": {
            "label": "States",
            "keywords": [
                "kerala", "tamil nadu", "karnataka", "andhra pradesh", "telangana", "west bengal",
                "maharashtra", "gujarat", "rajasthan", "madhya pradesh", "uttar pradesh", "bihar",
                "jharkhand", "chhattisgarh", "punjab", "haryana", "assam", "manipur", "mizoram",
                "nagaland", "tripura", "meghalaya", "sikkim", "arunachal", "goa", "himachal",
                "uttarakhand", "jammu", "kashmir", "ladakh", "puducherry", "state government",
            ],
        },
        "northeast": {
            "label": "North-East",
            "keywords": [
                "north-east", "northeast", "assam", "manipur", "mizoram", "nagaland", "tripura",
                "meghalaya", "sikkim", "arunachal", "imphal", "guwahati", "shillong", "kohima",
                "agartala", "aizawl", "itanagar", "gangtok", "insurgent", "bodo", "afspa",
            ],
            "priority": 1.3,
        },
        "business": {
            "label": "Business",
            "keywords": [
                "economy", "gdp", "inflation", "rbi", "reserve bank", "sebi", "gst", "budget",
                "fiscal", "trade deficit", "exports", "imports", "rupee", "bank", "lending",
                "startup", "funding", "ipo", "merger", "acquisition", "company", "corporate",
                "revenue", "profit", "quarterly results", "msme", "employment", "jobs",
            ],
        },
        "markets": {
            "label": "Markets",
            "keywords": [
                "sensex", "nifty", "bse", "nse", "stock market", "stocks", "shares", "rally",
                "market close", "fii", "dii", "mutual fund", "bond yield", "gold price", "crude",
                "commodity", "derivatives", "market cap", "trading",
            ],
            "priority": 1.15,
        },
        "technology": {
            "label": "Technology",
            "keywords": [
                "technology", "software", "artificial intelligence", " ai ", "semiconductor",
                "chip", "smartphone", "telecom", "5g", "internet", "cyber", "hacking", "data breach",
                "satellite", "space tech", "it sector", "infosys", "tcs", "wipro", "google", "meta",
                "openai", "nvidia", "apple", "microsoft", "app", "platform", "digital",
            ],
        },
        "science": {
            "label": "Science",
            "keywords": [
                "isro", "space", "satellite launch", "research", "study", "scientists", "nasa",
                "climate", "vaccine", "genome", "physics", "chemistry", "biology", "discovery",
                "journal", "astronomy", "biodiversity", "wildlife",
            ],
        },
        "health": {
            "label": "Health",
            "keywords": [
                "health", "hospital", "disease", "outbreak", "dengue", "malaria", "covid",
                "vaccination", "doctor", "medical", "icmr", "who", "nutrition", "mental health",
                "insurance claim", "ayushman",
            ],
        },
        "education": {
            "label": "Education",
            "keywords": [
                "education", "school", "college", "university", "exam", "neet", "jee", "upsc",
                "cbse", "icse", "admission", "students", "teacher", "ugc", "aicte", "scholarship",
            ],
        },
        "world": {
            "label": "World",
            "keywords": [
                "united states", "china", "pakistan", "bangladesh", "sri lanka", "nepal", "russia",
                "ukraine", "israel", "gaza", "iran", "european union", "united nations", "un ",
                "foreign minister", "bilateral", "treaty", "sanctions", "nato", "g20", "brics",
                "visa", "immigration", "tariff",
            ],
        },
        "opinion": {
            "label": "Opinion",
            "keywords": [
                "opinion", "comment", "column", "editorial", "analysis", "perspective", "view",
                "op-ed", "argument", "why ", "what ", "the big picture",
            ],
        },
        "editorial": {
            "label": "Editorial",
            "keywords": ["editorial", "our view", "the hindu says", "leader", "edit page"],
        },
        "sport": {
            "label": "Sport",
            "keywords": [
                "cricket", "test match", "odi", "t20", "ipl", "bcci", "icc", "hockey", "football",
                "olympics", "asian games", "badminton", "tennis", "kabaddi", "athletics", "chess",
                "coach", "captain", "tournament", "medal", "fifa", "world cup",
            ],
        },
        "culture": {
            "label": "Culture",
            "keywords": [
                "film", "cinema", "bollywood", "music", "art", "book", "novel", "theatre",
                "festival", "dance", "artist", "review", "ott", "series", "documentary", "poetry",
                "heritage", "museum",
            ],
        },
        "fact_check": {
            "label": "Fact Check",
            "keywords": [
                "fact check", "fact-check", "misinformation", "fake news", "viral claim",
                "misleading", "debunked", "hoax", "false claim",
            ],
            "priority": 1.4,
        },
        "data": {
            "label": "Data",
            "keywords": [
                "data", "survey", "census", "nso", "nfhs", "statistics", "index", "dataset",
                "chart", "numbers", "analysis of data", "report finds",
            ],
        },
        "parliament": {
            "label": "Parliament",
            "keywords": [
                "parliament", "lok sabha", "rajya sabha", "question hour", "zero hour",
                "standing committee", "prs", "bill passed", "legislation", "session",
            ],
        },
        "long_read": {
            "label": "Long Read",
            "keywords": [
                "long read", "investigation", "ground report", "feature", "profile", "explainer",
                "deep dive", "photo essay", "reported piece",
            ],
        },
    },
    "topics": {
        "elections": ["election", "poll", "voting", "ballot", "by-election", "campaign", "voter"],
        "judiciary": ["court", "judge", "verdict", "hearing", "petition", "cbi", "ed ", "probe"],
        "monsoon": ["monsoon", "rainfall", "flood", "cyclone", "drought", "heatwave"],
        "energy": ["power", "electricity", "coal", "solar", "renewable", "oil", "gas", "fuel"],
        "agriculture": ["farmer", "crop", "paddy", "procurement", "mandi", "msp", "fertiliser"],
        "cricket": ["cricket", "bcci", "ipl", "test", "odi", "t20"],
        "isro": ["isro", "gaganyaan", "pslv", "gslv", "chandrayaan", "space station"],
        "rbi": ["rbi", "repo rate", "monetary policy", "reserve bank"],
        "ai": ["artificial intelligence", " ai ", "machine learning", "llm", "chatbot"],
        "budget": ["budget", "fiscal deficit", "finance ministry"],
    },
}

SOURCE_SECTION_MAP: dict[str, str] = {
    "news/national": "national",
    "national": "national",
    "news/states": "states",
    "states": "states",
    "news/international": "world",
    "international": "world",
    "world": "world",
    "business": "business",
    "economy": "business",
    "markets": "markets",
    "sci-tech": "technology",
    "technology": "technology",
    "tech": "technology",
    "science": "science",
    "sport": "sport",
    "sports": "sport",
    "opinion": "opinion",
    "editorial": "editorial",
    "entertainment": "culture",
    "culture": "culture",
    "health": "health",
    "education": "education",
    "odisha": "odisha",
    "north-east": "northeast",
    "northeast": "northeast",
    "fact-check": "fact_check",
    "data": "data",
    "parliament": "parliament",
    "long-read": "long_read",
}


@dataclass(slots=True)
class Classification:
    section: str
    confidence: float
    topics: list[str] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.section


def _compile(keywords: list[str]) -> list[re.Pattern[str]]:
    """Compile keyword matchers.

    Short tokens must match whole words: a prefix match on ``odi`` would fire on
    every mention of *Odisha*, and ``ai`` on *air* - which is how a water-dispute
    story ends up tagged as cricket. Longer keywords keep prefix matching so
    plurals and inflections (``cricket``/``cricketers``) still count.
    """
    patterns = []
    for keyword in keywords:
        kw = keyword.strip()
        if not kw:
            continue
        escaped = re.escape(kw)
        if len(kw) <= 5 and kw.isalnum():
            patterns.append(re.compile(rf"\b{escaped}\b", re.IGNORECASE))
        else:
            patterns.append(re.compile(rf"\b{escaped}", re.IGNORECASE))
    return patterns


class Taxonomy:
    """Keyword scorer over the configured sections."""

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = config or DEFAULT_TAXONOMY
        self.default_section = self.config.get("default_section", "national")
        self.sections: dict[str, dict[str, Any]] = self.config.get("sections", {})
        self.patterns: dict[str, list[re.Pattern[str]]] = {
            key: _compile(spec.get("keywords") or []) for key, spec in self.sections.items()
        }
        self.priorities: dict[str, float] = {
            key: float(spec.get("priority", 1.0)) for key, spec in self.sections.items()
        }
        self.topic_patterns: dict[str, list[re.Pattern[str]]] = {
            key: _compile(words) for key, words in (self.config.get("topics") or {}).items()
        }
        self.source_section_map: dict[str, str] = {
            **SOURCE_SECTION_MAP,
            **(self.config.get("source_section_map") or {}),
        }

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Taxonomy":
        if path is None:
            return cls(DEFAULT_TAXONOMY)
        p = Path(path)
        if not p.exists():
            return cls(DEFAULT_TAXONOMY)
        with p.open("r", encoding="utf-8") as handle:
            loaded = yaml.safe_load(handle) or {}
        merged = {**DEFAULT_TAXONOMY, **loaded}
        if "sections" in loaded:
            merged["sections"] = {**DEFAULT_TAXONOMY["sections"], **loaded["sections"]}
        if "topics" in loaded:
            merged["topics"] = {**DEFAULT_TAXONOMY["topics"], **loaded["topics"]}
        return cls(merged)

    def canonical_section(self, source_section: str | None) -> str | None:
        if not source_section:
            return None
        key = source_section.strip().lower().strip("/")
        if key in self.sections:
            return key
        if key in self.source_section_map:
            return self.source_section_map[key]
        for candidate, target in self.source_section_map.items():
            if candidate in key:
                return target
        return None

    def classify(
        self,
        *,
        title: str,
        summary: str | None = None,
        body: str | None = None,
        source_section: str | None = None,
        source_key: str | None = None,
        prior_strength: float | None = None,
    ) -> Classification:
        title = title or ""
        summary = summary or ""
        body = body or ""

        # The first words of a headline name the story's subject ("Odisha
        # Assembly passes..."), so a keyword there counts for more than one
        # buried later in the sentence ("...after Odisha floods").
        lead = title[:48]

        scores: dict[str, float] = {key: 0.0 for key in self.sections}
        keyword_evidence = 0.0
        for section, patterns in self.patterns.items():
            lead_hits = sum(1 for p in patterns if p.search(lead))
            title_hits = sum(1 for p in patterns if p.search(title)) - lead_hits
            summary_hits = sum(1 for p in patterns if summary and p.search(summary))
            body_hits = min(6, sum(1 for p in patterns if body and p.search(body)))
            raw = lead_hits * 5.0 + title_hits * 3.0 + summary_hits * 1.5 + body_hits * 1.0
            if raw > 0:
                keyword_evidence += raw
            scores[section] = raw * self.priorities.get(section, 1.0)

        prior = self.canonical_section(source_section)
        # How much the source's own section counts. For an authored piece the
        # FORM decides the page, not the subject: an op-ed about the fiscal
        # deficit runs on the opinion page, not in Business. The pipeline passes
        # a stronger prior for newsletters and op-ed feeds.
        prior_bonus = 2.5 if prior_strength is None else float(prior_strength)
        if prior and prior in scores:
            scores[prior] += prior_bonus

        best_section, best_score = max(scores.items(), key=lambda kv: kv[1])
        if best_score <= 0:
            section = prior or self.default_section
            confidence = 0.1
        elif keyword_evidence == 0:
            # Placed by the feed's own section alone - an editor should treat
            # this as "unsorted", not as a confident call.
            section = prior or self.default_section
            confidence = 0.3
        else:
            section = best_section
            total = sum(v for v in scores.values() if v > 0) or 1.0
            confidence = round(min(1.0, 0.35 + 0.65 * (best_score / total)), 3)

        haystack = f" {title} {summary} {body[:4000]} "
        topics = [topic for topic, patterns in self.topic_patterns.items() if any(p.search(haystack) for p in patterns)]

        return Classification(section=section, confidence=confidence, topics=topics[:8], scores=scores)

    def label_for(self, section: str) -> str:
        return str(self.sections.get(section, {}).get("label", section.replace("_", " ").title()))


@lru_cache(maxsize=4)
def default_taxonomy() -> Taxonomy:
    return Taxonomy.load()
