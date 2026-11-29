"""The templates this instance offers to creators. Discovery validates every
bundle on disk, so it runs once per process: a new or changed template shows up
at the next start."""

from functools import lru_cache

from usciamo.config import EXTRA_TEMPLATES_DIRS, OFFER_HIDDEN_TEMPLATES, TEMPLATES_DIR
from usciamo.landing import registry
from usciamo.landing.registry import TemplateInfo


@lru_cache(maxsize=1)
def offered() -> dict[str, TemplateInfo]:
    return registry.discover(
        [TEMPLATES_DIR, *EXTRA_TEMPLATES_DIRS], include_hidden=OFFER_HIDDEN_TEMPLATES
    )


def get(slug: str | None) -> TemplateInfo | None:
    """The offered template with this slug; None for no slug or one that is gone."""
    return offered().get(slug) if slug else None
