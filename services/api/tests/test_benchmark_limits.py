"""Benchmark review-cap policy: admin value wins, safety ceiling clamps."""
from types import SimpleNamespace

from app.modules.benchmark import limits


def test_admin_cap_is_used_for_free_providers():
    config = SimpleNamespace(max_reviews_per_place=1000)
    assert limits.reviews_per_place_limit(config, "google_places") == 1000
    assert limits.reviews_per_place_limit(config, "boq") == 1000


def test_outscraper_keeps_its_billed_cap():
    config = SimpleNamespace(max_reviews_per_place=1000)
    assert limits.reviews_per_place_limit(config, "outscraper") == 10


def test_cap_clamps_to_the_safety_ceiling_and_recovers_from_bad_values():
    over = SimpleNamespace(max_reviews_per_place=limits.MAX_REVIEWS_PER_PLACE + 1)
    assert limits.reviews_per_place_limit(over, "boq") == limits.MAX_REVIEWS_PER_PLACE
    assert limits.reviews_per_place_limit(None, "boq") == limits.MAX_REVIEWS_PER_PLACE
    bad = SimpleNamespace(max_reviews_per_place="not-a-number")
    assert limits.reviews_per_place_limit(bad, "boq") == limits.MAX_REVIEWS_PER_PLACE
