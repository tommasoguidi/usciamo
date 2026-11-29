"""The templates on this instance. Discovery validates every bundle on disk, so
it runs once per process: a new or changed template shows up at the next start.

Two views of the same set. Creators are offered the public templates (plus the
hidden ones, the starter, when OFFER_HIDDEN_TEMPLATES is on in development).
The landing resolves any template on disk: an invite published with a template
keeps working whatever is offered today.
"""

from functools import lru_cache

from usciamo.config import EXTRA_TEMPLATES_DIRS, OFFER_HIDDEN_TEMPLATES, TEMPLATES_DIR
from usciamo.landing import registry
from usciamo.landing.registry import TemplateInfo


@lru_cache(maxsize=1)
def on_disk() -> dict[str, TemplateInfo]:
    return registry.discover([TEMPLATES_DIR, *EXTRA_TEMPLATES_DIRS], include_hidden=True)


def offered() -> dict[str, TemplateInfo]:
    return {
        slug: info
        for slug, info in on_disk().items()
        if OFFER_HIDDEN_TEMPLATES or not info.hidden
    }


def get(slug: str | None) -> TemplateInfo | None:
    """The offered template with this slug, for choosing and publishing; None
    for no slug or one a creator cannot pick."""
    return offered().get(slug) if slug else None


def resolve(slug: str | None) -> TemplateInfo | None:
    """The template with this slug among all those on disk, for showing an
    invite that already uses it."""
    return on_disk().get(slug) if slug else None
