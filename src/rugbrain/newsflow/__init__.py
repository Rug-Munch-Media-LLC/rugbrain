"""News ingestion through publication: clustering, ranking, feed, story building.

ONE RESPONSIBILITY, THIRTEEN MODULES. These were 14 flat `news_*.py` files at the top
level of `rugbrain/`, where the package namespace held 246 modules and the news pipeline
was indistinguishable from `newsletter_ingerter`, `news_story_*` and the rest.

Dependency order is one way: sources -> filter/classify -> cluster -> rank -> select ->
feed/story. No module here imports a caller.
"""
