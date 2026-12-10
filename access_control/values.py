"""
Reading an ability's value off an ``AccessState`` and setting it there.

Values:

* on/off abilities read as "on", "off" or "partial" (some of its
  permissions but not all - only possible through the superusers' Advanced
  screen, or in groups set up before this screen existed).
* Site and collection abilities read as a (mode, ids) pair: "off", "all", or
  "some" with the chosen site / collection ids.
* Page rows and image/document kinds read as a level key, or "partial".

Permissions pass down the page tree and the collection tree, and can only
add access.  A page section therefore also gets whatever its site's "Whole
site" row gives (``section_value``), and a collection whatever the
collections above it hold.  ``drop_covered`` removes a section's or a
collection's own setting once something above it gives the same or more, so
what the screen shows is what is stored.
"""
from dataclasses import dataclass

from django.contrib.contenttypes.models import ContentType
from django.utils.translation import gettext
from wagtail.models import Collection, Page, Site

from .abilities import (
    ABILITIES,
    COLLECTION,
    GLOBAL,
    MEDIA,
    PAGE_EXTRAS,
    PAGE_LEVEL_CODENAMES,
    PAGE_LEVELS,
    PAGE_SECTION_TYPES,
    PARTLY_ON,
    SITE,
    WHOLE_SITE_HELP,
    WHOLE_SITE_LABEL,
    is_inert_global,
)

OFF, ALL, SOME, ON, PARTIAL = "off", "all", "some", "on", "partial"


def root_collection_id():
    root = Collection.get_first_root_node()
    return root.pk if root else None


# ── On/off abilities ─────────────────────────────────────────────────────

def global_value(state, ability):
    held = set(ability.permissions) & state.global_perms
    if not held:
        return OFF
    return ON if len(held) == len(ability.permissions) else PARTIAL


def set_global(state, ability, on):
    if on:
        state.global_perms |= set(ability.permissions)
    else:
        state.global_perms -= set(ability.permissions)


# ── Site abilities ───────────────────────────────────────────────────────

def site_value(state, ability):
    (perm,) = ability.permissions
    if perm in state.global_perms:
        return ALL, set()
    sites = {site_id for site_id, perms in state.site_perms.items() if perm in perms}
    return (SOME, sites) if sites else (OFF, set())


def set_site(state, ability, mode, site_ids=()):
    (perm,) = ability.permissions
    state.global_perms.discard(perm)
    for perms in state.site_perms.values():
        perms.discard(perm)
    if mode == ALL:
        state.global_perms.add(perm)
    elif mode == SOME:
        for site_id in site_ids:
            state.site_perms.setdefault(site_id, set()).add(perm)


# ── Collection-scoped values (collections ability, images, documents) ──

def _scoped(state, levels, root_id):
    """
    (level, mode, ids) for permissions kept per collection.

    `levels` is [(key, label, perms)], lowest first, with the empty level
    first.  Every collection that has any of these permissions must hold
    exactly the same level, or the value is partial.
    """
    every = set().union(*(perms for _, _, perms in levels))
    held = {
        collection_id: perms & every
        for collection_id, perms in state.collection_perms.items()
        if perms & every
    }
    if not held:
        return levels[0][0], OFF, set()
    found = {frozenset(perms) for perms in held.values()}
    if len(found) != 1:
        return PARTIAL, OFF, set()
    (perms,) = found
    for key, _label, level_perms in levels:
        if perms == level_perms:
            if root_id in held:
                return key, ALL, set()
            return key, SOME, set(held)
    return PARTIAL, OFF, set()


def _set_scoped(state, levels, level_key, mode, collection_ids, root_id):
    every = set().union(*(perms for _, _, perms in levels))
    for perms in state.collection_perms.values():
        perms -= every
    level_perms = dict((key, perms) for key, _label, perms in levels)[level_key]
    if not level_perms or mode == OFF:
        return
    targets = [root_id] if mode == ALL else list(collection_ids)
    for collection_id in targets:
        state.collection_perms.setdefault(collection_id, set()).update(level_perms)


def collection_ability_levels(ability):
    return [(OFF, None, frozenset()), (ON, None, frozenset(ability.permissions))]


def collection_value(state, ability, root_id):
    level, mode, ids = _scoped(state, collection_ability_levels(ability), root_id)
    if level == OFF:
        return OFF, set()
    if level == PARTIAL:
        return PARTIAL, set()
    return mode, ids


def set_collection(state, ability, mode, collection_ids, root_id):
    level = OFF if mode == OFF else ON
    _set_scoped(
        state, collection_ability_levels(ability), level, mode, collection_ids, root_id
    )


def media_value(state, kind, root_id):
    return _scoped(state, kind.levels(), root_id)


def set_media(state, kind, level, mode, collection_ids, root_id):
    _set_scoped(state, kind.levels(), level, mode, collection_ids, root_id)


# ── Page sections ────────────────────────────────────────────────────────

@dataclass
class PageRow:
    page: Page
    label: str
    kind_label: object  # "Whole site", "Articles", ...
    help: object = None
    whole_site: bool = False
    # A section's "Whole site" row (its site's homepage), if it has one.
    whole_site_id: int = None

    @property
    def key(self):
        return str(self.page.pk)


def page_section_rows():
    """One row per site homepage, then each Articles / Issues / Authors index."""
    rows = []
    sites = list(Site.objects.select_related("root_page").order_by("-is_default_site", "hostname"))
    seen = set()
    for site in sites:
        if site.root_page_id in seen:
            continue
        seen.add(site.root_page_id)
        label = str(WHOLE_SITE_LABEL)
        if len(sites) > 1:
            label = f"{label}: {site.site_name or site.hostname}"
        rows.append(PageRow(site.root_page, label, WHOLE_SITE_LABEL, WHOLE_SITE_HELP, True))
    whole_site_rows = list(rows)

    for app_label, model_name, kind_label in PAGE_SECTION_TYPES:
        content_type = ContentType.objects.filter(
            app_label=app_label, model=model_name.lower()
        ).first()
        if content_type is None:
            continue
        for page in Page.objects.filter(content_type=content_type).order_by("path"):
            if page.pk in seen:
                continue
            seen.add(page.pk)
            above = [r for r in whole_site_rows if page.path.startswith(r.page.path)]
            whole_site_id = above[-1].page.pk if above else None
            rows.append(PageRow(page, page.title, kind_label, whole_site_id=whole_site_id))
    return rows


def page_level(state, page_id):
    held = state.page_perms.get(page_id, set()) & PAGE_LEVEL_CODENAMES
    for key, _label, perms in PAGE_LEVELS:
        if held == perms:
            return key
    return PARTIAL


def set_page_level(state, page_id, level):
    perms = state.page_perms.setdefault(page_id, set())
    perms -= PAGE_LEVEL_CODENAMES
    perms |= dict((key, p) for key, _label, p in PAGE_LEVELS)[level]


def page_extra(state, page_id, codenames):
    held = state.page_perms.get(page_id, set()) & codenames
    if not held:
        return OFF
    return ON if held == codenames else PARTIAL


def set_page_extra(state, page_id, codenames, on):
    perms = state.page_perms.setdefault(page_id, set())
    if on:
        perms |= codenames
    else:
        perms -= codenames


def level_rank(key):
    """Position of a page level, lowest ("none") first."""
    return [k for k, _label, _perms in PAGE_LEVELS].index(key)


def level_within(perms):
    """The highest page level whose permissions are all in `perms`."""
    found = PAGE_LEVELS[0][0]
    for key, _label, level_perms in PAGE_LEVELS:
        if level_perms <= perms:
            found = key
    return found


def inherited_page_perms(state, row):
    """
    Page permissions a section gets from above: from its site's "Whole site"
    row, and from the very top of the page tree (where older groups keep
    them; see ``AccessState.spread_root_page_permissions``).
    """
    if row.whole_site or row.whole_site_id is None:
        return set()
    perms = set(state.page_perms.get(row.whole_site_id, set()))
    root = Page.get_first_root_node()
    if root is not None:
        perms |= state.page_perms.get(root.pk, set())
    return perms


@dataclass
class SectionValue:
    own: str  # the section's own level key, or PARTIAL
    inherited: str  # the level "Whole site" gives it
    shown: str  # what the screen shows: the higher of the two, or PARTIAL
    extras: dict  # extra key -> (own value, given by "Whole site")


def section_value(state, row):
    perms = inherited_page_perms(state, row)
    own = page_level(state, row.page.pk)
    inherited = level_within(perms)
    if own == PARTIAL:
        shown = PARTIAL
    else:
        shown = max(own, inherited, key=level_rank)
    extras = {
        key: (page_extra(state, row.page.pk, codenames), codenames <= perms)
        for key, _label, _help, codenames in PAGE_EXTRAS
    }
    return SectionValue(own, inherited, shown, extras)


def collection_parents():
    """collection id -> ids of the collections above it, top first."""
    paths = dict(Collection.objects.values_list("pk", "path"))
    by_path = {path: pk for pk, path in paths.items()}
    step = Collection.steplen
    return {
        pk: [by_path[path[:end]] for end in range(step, len(path), step) if path[:end] in by_path]
        for pk, path in paths.items()
    }


def drop_covered(state, page_rows=None):
    """
    Remove settings that something above already gives: a page section's
    level or extra that its "Whole site" row (or the top of the page tree)
    gives too, and a collection's permissions that a collection above it
    holds.  What the group can do does not change.
    """
    if page_rows is None:
        page_rows = page_section_rows()
    for row in page_rows:
        if row.whole_site:
            continue
        perms = state.page_perms.get(row.page.pk)
        if not perms:
            continue
        given = inherited_page_perms(state, row)
        groups = [PAGE_LEVEL_CODENAMES] + [codenames for *_rest, codenames in PAGE_EXTRAS]
        for codenames in groups:
            held = perms & codenames
            if held and held <= given:
                perms -= held

    parents = collection_parents()
    groups = [frozenset(a.permissions) for a in ABILITIES if a.kind == COLLECTION]
    groups += [kind.permissions for kind in MEDIA]
    # Look at the collections above before removing anything.
    held_above = {
        collection_id: set().union(
            *(state.collection_perms.get(p, set()) for p in parents.get(collection_id, []))
        )
        for collection_id in state.collection_perms
    }
    for collection_id, perms in state.collection_perms.items():
        above = held_above[collection_id]
        if not above:
            continue
        for codenames in groups:
            held = perms & codenames
            if held and held <= above:
                perms -= held
    state.drop_empty()


def grants_anything(state):
    """True if the group can do anything apart from signing in to the admin."""
    from .abilities import ACCESS_ADMIN

    for kind, _obj_id, perm in state.records():
        if kind == "global" and (perm == ACCESS_ADMIN or is_inert_global(perm)):
            continue
        return True
    return False


# ── Human-readable summary (the "Members of this group can:" box) ───────

def _label(levels, key):
    for level_key, label, _perms in levels:
        if level_key == key:
            return label
    return PARTLY_ON


def _names(model, ids):
    return ", ".join(str(obj) for obj in model.objects.filter(pk__in=ids).order_by("pk"))


def summary(state, page_rows=None, root_id=None):
    """What a group can do, one line per ability, in screen order."""
    from .abilities import SECTIONS

    if page_rows is None:
        page_rows = page_section_rows()
    if root_id is None:
        root_id = root_collection_id()
    lines = []

    def scoped(label, mode, ids, model, all_label):
        if mode == ALL:
            return f"{label} ({all_label})"
        return f"{label} ({_names(model, ids)})"

    from .abilities import ALL_COLLECTIONS, ALL_SITES

    by_section = {}
    for ability in ABILITIES:
        by_section.setdefault(ability.section, []).append(ability)

    def ability_lines(section):
        for ability in by_section.get(section, []):
            label = str(ability.label)
            if ability.kind == GLOBAL:
                value = global_value(state, ability)
                if value == ON:
                    lines.append(label)
                elif value == PARTIAL:
                    lines.append(f"{label}: {PARTLY_ON}")
            elif ability.kind == SITE:
                mode, ids = site_value(state, ability)
                if mode != OFF:
                    lines.append(scoped(label, mode, ids, Site, ALL_SITES))
            elif ability.kind == COLLECTION:
                mode, ids = collection_value(state, ability, root_id)
                if mode == PARTIAL:
                    lines.append(f"{label}: {PARTLY_ON}")
                elif mode != OFF:
                    lines.append(scoped(label, mode, ids, Collection, ALL_COLLECTIONS))

    ability_lines("main")
    for section, _section_label in SECTIONS:
        if section == "pages":
            for row in page_rows:
                # Only what a section adds to its "Whole site" row: the
                # "Whole site" line already says what every section gets.
                parts = [text for text, given in page_parts(state, row) if not given]
                if parts:
                    lines.append(f"{row.label}: {'; '.join(parts)}")
        if section == "media":
            for kind in MEDIA:
                level, mode, ids = media_value(state, kind, root_id)
                if level == PARTIAL:
                    lines.append(f"{kind.label}: {PARTLY_ON}")
                elif level != "none":
                    text = f"{kind.label}: {_label(kind.levels(), level)}"
                    lines.append(scoped(text, mode, ids, Collection, ALL_COLLECTIONS))
        ability_lines(section)
    return lines


def page_parts(state, row):
    """
    [(text, given by "Whole site")] for one page row: its level, then its
    extras.  A section shows what its "Whole site" row gives it, marked.
    """
    from .abilities import FROM_WHOLE_SITE

    value = section_value(state, row)
    parts = []
    if value.shown == PARTIAL:
        parts.append((str(PARTLY_ON), False))
    elif value.shown != "none":
        label = _label(PAGE_LEVELS, value.shown)
        if level_rank(value.own) > level_rank(value.inherited):
            parts.append((str(label), False))
        else:
            parts.append((FROM_WHOLE_SITE % {"level": label}, True))
    for key, extra_label, _help, _codenames in PAGE_EXTRAS:
        own, given = value.extras[key]
        if given:
            parts.append((FROM_WHOLE_SITE % {"level": extra_label}, True))
        elif own == ON:
            parts.append((str(extra_label), False))
        elif own == PARTIAL:
            parts.append((f"{extra_label}: {PARTLY_ON}", False))
    return parts


class PageCell:
    """An Access overview cell for a page row: parts, some given by "Whole site"."""

    def __init__(self, parts):
        self.parts = parts

    def __bool__(self):
        return bool(self.parts)

    def __str__(self):
        return "; ".join(text for text, _given in self.parts)


def overview_cell(state, kind, item, root_id):
    """Short text for one cell of the Access overview, or "" when it's off."""
    from .abilities import ALL_COLLECTIONS, ALL_SITES

    site_count = Site.objects.count()

    if kind == "ability":
        ability = item
        if ability.kind == GLOBAL:
            value = global_value(state, ability)
            return {ON: ON, PARTIAL: str(PARTLY_ON)}.get(value, "")
        if ability.kind == SITE:
            mode, ids = site_value(state, ability)
            if mode == OFF:
                return ""
            if mode == ALL or site_count <= 1:
                return ON if site_count <= 1 else str(ALL_SITES)
            return gettext("%(total)s സൈറ്റുകളിൽ %(count)s എണ്ണം") % {
                "count": len(ids), "total": site_count,
            }
        mode, ids = collection_value(state, ability, root_id)
        if mode == PARTIAL:
            return str(PARTLY_ON)
        if mode == OFF:
            return ""
        return ON if mode == ALL else _names(Collection, ids)
    if kind == "page":
        return PageCell(page_parts(state, item))
    if kind == "media":
        media_kind = item
        level, mode, ids = media_value(state, media_kind, root_id)
        if level == "none":
            return ""
        if level == PARTIAL:
            return str(PARTLY_ON)
        text = str(_label(media_kind.levels(), level))
        if mode == ALL:
            return f"{text} ({ALL_COLLECTIONS})" if Collection.objects.count() > 1 else text
        return f"{text} ({_names(Collection, ids)})"
    return ""
