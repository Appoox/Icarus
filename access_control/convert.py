"""
Bringing groups set up on the old permission grid into line with the
abilities on the new Settings -> Groups screen.

Used by ``manage.py convert_group_access`` (a dry run unless --apply).

What changes:

* Page access given at the very top of the page tree (above the homepage)
  moves onto each site's homepage: the same pages, but the "Whole site" row
  then shows it.
* An ability held only in part is completed if it's an ordinary one, or
  taken away if it's marked sensitive (reader data, backups, sites, groups...).
* A page section or an image/document level that matches no level on the
  screen is raised to the nearest level that includes it.

What doesn't: anything the screen has no place for (a permission no ability
uses, page access on some other page, a permission Wagtail ignores) is kept
exactly as it is and listed in the report.
"""
from dataclasses import dataclass, field

from django.contrib.auth.models import Permission
from wagtail.models import Collection, Page, Site

from .abilities import (
    ABILITIES,
    COLLECTION,
    GLOBAL,
    MEDIA,
    PAGE_EXTRAS,
    PAGE_LEVEL_CODENAMES,
    PAGE_LEVELS,
    SITE,
    is_inert_global,
)
from .values import global_value, page_section_rows


@dataclass
class Report:
    group: object
    before: object
    after: object
    changes: list = field(default_factory=list)
    kept: list = field(default_factory=list)

    @property
    def changed(self):
        return self.before.records() != self.after.records()


def _permission_names(keys):
    """'app.codename' -> the permission's own name, for the report."""
    names = {}
    for key in keys:
        app_label, codename = key.split(".", 1)
        perm = Permission.objects.filter(
            content_type__app_label=app_label, codename=codename
        ).first()
        names[key] = perm.name if perm else key
    return names


def _round_up(held, levels):
    """The smallest level (key, perms) whose permissions include all of `held`."""
    for key, _label, perms in levels:
        if held <= perms:
            return key, perms
    return levels[-1][0], levels[-1][2]


def _page_title(page_id):
    page = Page.objects.filter(pk=page_id).first()
    return page.title if page else f"page {page_id}"


def _collection_name(collection_id):
    collection = Collection.objects.filter(pk=collection_id).first()
    return collection.name if collection else f"collection {collection_id}"


def convert(group, before):
    """The converted state for `group` (whose current state is `before`), with notes."""
    state = before.copy()
    report = Report(group=group, before=before, after=state)

    # 1. Top-of-tree page access onto each site's homepage.
    root_ids = set(Page.objects.filter(depth=1).values_list("pk", flat=True))
    if root_ids & set(state.page_perms):
        state.spread_root_page_permissions()
        report.changes.append(
            "Page access given at the top of the page tree now sits on each "
            "site's homepage (same pages, now shown as \"Whole site\")."
        )

    # 2. Abilities held in part.
    for ability in ABILITIES:
        label = str(ability.label)
        if ability.kind == GLOBAL:
            if global_value(state, ability) != "partial":
                continue
            missing = set(ability.permissions) - state.global_perms
            if ability.sensitive:
                state.global_perms -= set(ability.permissions)
                report.changes.append(f"Removed the part of \"{label}\" it had (sensitive).")
            else:
                state.global_perms |= set(ability.permissions)
                names = _permission_names(sorted(missing))
                report.changes.append(
                    f"Completed \"{label}\": added " + ", ".join(names.values()) + "."
                )
        elif ability.kind == COLLECTION:
            wanted = set(ability.permissions)
            for collection_id, perms in state.collection_perms.items():
                held = perms & wanted
                if not held or held == wanted:
                    continue
                where = _collection_name(collection_id)
                if ability.sensitive:
                    perms -= wanted
                    report.changes.append(
                        f"Removed the part of \"{label}\" it had in \"{where}\" (sensitive)."
                    )
                else:
                    perms |= wanted
                    report.changes.append(f"Completed \"{label}\" in \"{where}\".")
        # Site abilities are a single permission each: never held in part.

    # 3. Images and documents: each collection to a level on the screen.
    for kind in MEDIA:
        levels = kind.levels()
        every = set().union(*(perms for _, _, perms in levels))
        for collection_id, perms in state.collection_perms.items():
            held = perms & every
            if not held or any(held == level_perms for _, _, level_perms in levels):
                continue
            key, level_perms = _round_up(held, levels)
            perms |= level_perms
            level_label = dict((k, label) for k, label, _ in levels)[key]
            report.changes.append(
                f"{kind.label} in \"{_collection_name(collection_id)}\": raised to "
                f"\"{level_label}\"."
            )

    # 4. Page sections: each page to a level on the screen.
    for page_id, perms in state.page_perms.items():
        held = perms & PAGE_LEVEL_CODENAMES
        if held and not any(held == level_perms for _, _, level_perms in PAGE_LEVELS):
            key, level_perms = _round_up(held, PAGE_LEVELS)
            perms |= level_perms
            level_label = dict((k, label) for k, label, _ in PAGE_LEVELS)[key]
            report.changes.append(
                f"Pages under \"{_page_title(page_id)}\": raised to \"{level_label}\"."
            )
        for _key, label, _help, codenames in PAGE_EXTRAS:
            extra = perms & codenames
            if extra and extra != codenames:
                perms |= codenames
                report.changes.append(
                    f"Pages under \"{_page_title(page_id)}\": completed \"{label}\"."
                )

    state.drop_empty()
    report.kept = _not_on_screen(state)
    return report


def _not_on_screen(state):
    """What the new screen has no control for (kept as it is)."""
    notes = []
    mapped_global = set()
    collection_perms = set()
    site_perms = set()
    for ability in ABILITIES:
        if ability.kind == GLOBAL:
            mapped_global |= set(ability.permissions)
        elif ability.kind == COLLECTION:
            collection_perms |= set(ability.permissions)
        elif ability.kind == SITE:
            site_perms |= set(ability.permissions)
            mapped_global |= set(ability.permissions)  # "All sites" is global
    for kind in MEDIA:
        for _key, _label, perms in kind.levels():
            collection_perms |= set(perms)

    globals_left = sorted(state.global_perms - mapped_global)
    names = _permission_names(globals_left)
    for key in globals_left:
        if is_inert_global(key):
            notes.append(f"\"{names[key]}\" for the whole site: Wagtail ignores this one.")
        else:
            notes.append(f"\"{names[key]}\": no ability on the screen uses it.")

    shown_pages = {row.page.pk for row in page_section_rows()}
    page_codenames = PAGE_LEVEL_CODENAMES.union(*(c for *_rest, c in PAGE_EXTRAS))
    for page_id, perms in sorted(state.page_perms.items()):
        if page_id not in shown_pages:
            notes.append(
                f"Page access on \"{_page_title(page_id)}\" ({', '.join(sorted(perms))}): "
                "that page isn't one of the sections on the screen."
            )
            continue
        odd = perms - page_codenames
        if odd:
            notes.append(f"Pages under \"{_page_title(page_id)}\": {', '.join(sorted(odd))}.")

    for collection_id, perms in sorted(state.collection_perms.items()):
        odd = sorted(perms - collection_perms)
        if odd:
            names = _permission_names(odd)
            notes.append(
                f"In \"{_collection_name(collection_id)}\": " + ", ".join(names.values()) + "."
            )

    site_names = dict(Site.objects.values_list("pk", "hostname"))
    for site_id, perms in sorted(state.site_perms.items()):
        odd = sorted(perms - site_perms)
        if odd:
            names = _permission_names(odd)
            notes.append(
                f"On site \"{site_names.get(site_id, site_id)}\": "
                + ", ".join(names.values()) + "."
            )
    return notes
