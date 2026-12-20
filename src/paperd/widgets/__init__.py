"""The back page's furniture: weather, markets, puzzles, and the day's column.

None of this is journalism and none of it goes near the article table. A weather box
has no headline, no byline and no desk; putting it through cluster, enrich, editorial
and copydesk would be four stages of work to produce something those stages were not
built for. It is generated at build time, handed to the composer as fixed slots, and it
must never be able to stop the paper: every network call here has a timeout and a
silent absence.
"""

from paperd.widgets.build import build_page, write_page

__all__ = ["build_page", "write_page"]
