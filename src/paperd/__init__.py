"""paperd - an automated daily newspaper.

Stage 1 Ingest       source config -> raw feed items          (ingest/)
Stage 2 Normalise    raw items -> clean text, canonical URL   (normalize/)
Stage 3 Cluster      clean articles -> story clusters         (cluster/)
Stage 4 Enrich       clusters -> desk, entities, images, novelty (enrich/)
Stage 5 Editorial    scored clusters -> edition plan          (editorial/)
Stage 6 Copy desk    plan + source text -> fitted copy        (copydesk/)
Stage 7 Compose      fitted copy + templates -> layout tree   (layout/)
Stage 8 Measure      layout tree -> adjusted tree             (layout/)
Stage 9 Render       layout tree -> PDF                       (render/)
Stage 10 Gate        PDF + facts -> pass or veto              (qa/)

Built so far: ingest (1), normalise (2), and the desk classifier from enrich (4).
Each stage reads the previous stage's persisted output; no stage imports another
stage's internals. That rule is what lets you re-run one stage against a saved
edition instead of the whole pipeline.
"""

__version__ = "0.2.0"
