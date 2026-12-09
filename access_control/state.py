"""
A group's raw permissions as plain Python sets, and the rules for who may
change them.

Wagtail keeps what a group can do in four places: ordinary Django
permissions, page permission records, collection permission records and
site permission records.  ``AccessState`` reads all four into sets, so an
ability can be read off it, changed on it, and the result written back in one
go - and so the change can be checked record by record before it is saved.

``Holder`` is the other side: what the signed-in user can do themselves.  A
non-superuser may only add a record they already hold (on that page or one
above it, in that collection or one above it, on that site or all sites);
``Manage groups`` is never theirs to give.
"""
from dataclasses import dataclass, field

from django.contrib.auth.models import Permission
from django.db import transaction
from wagtail.models import (
    Collection,
    GroupCollectionPermission,
    GroupPagePermission,
    GroupSitePermission,
    Page,
    Site,
)

from .abilities import MANAGE_GROUPS_PERMISSIONS, is_inert_global

GLOBAL = "global"
PAGE = "page"
COLLECTION = "collection"
SITE = "site"


def _key(app_label, codename):
    return f"{app_label}.{codename}"


@dataclass
class AccessState:
    global_perms: set = field(default_factory=set)        # {"app.codename"}
    page_perms: dict = field(default_factory=dict)        # page_id -> {codename}
    collection_perms: dict = field(default_factory=dict)  # collection_id -> {"app.codename"}
    site_perms: dict = field(default_factory=dict)        # site_id -> {"app.codename"}

    # ── Reading ──────────────────────────────────────────────────────────

    @classmethod
    def for_group(cls, group):
        state = cls()
        if group is None or group.pk is None:
            return state
        state.global_perms = {
            _key(app_label, codename)
            for app_label, codename in group.permissions.values_list(
                "content_type__app_label", "codename"
            )
        }
        for page_id, codename in GroupPagePermission.objects.filter(
            group=group
        ).values_list("page_id", "permission__codename"):
            state.page_perms.setdefault(page_id, set()).add(codename)
        for collection_id, app_label, codename in GroupCollectionPermission.objects.filter(
            group=group
        ).values_list(
            "collection_id",
            "permission__content_type__app_label",
            "permission__codename",
        ):
            state.collection_perms.setdefault(collection_id, set()).add(
                _key(app_label, codename)
            )
        for site_id, app_label, codename in GroupSitePermission.objects.filter(
            group=group
        ).values_list(
            "site_id",
            "permission__content_type__app_label",
            "permission__codename",
        ):
            state.site_perms.setdefault(site_id, set()).add(_key(app_label, codename))
        return state

    @classmethod
    def for_groups(cls, groups):
        """Everything any of the groups can do."""
        state = cls()
        for group in groups:
            state.merge(cls.for_group(group))
        return state

    def merge(self, other):
        self.global_perms |= other.global_perms
        for attr in ("page_perms", "collection_perms", "site_perms"):
            mine = getattr(self, attr)
            for obj_id, perms in getattr(other, attr).items():
                mine.setdefault(obj_id, set()).update(perms)

    def copy(self):
        return AccessState(
            set(self.global_perms),
            {k: set(v) for k, v in self.page_perms.items()},
            {k: set(v) for k, v in self.collection_perms.items()},
            {k: set(v) for k, v in self.site_perms.items()},
        )

    def records(self):
        """Every permission as a hashable (kind, object id, permission) tuple."""
        out = {(GLOBAL, None, key) for key in self.global_perms}
        for kind, attr in (
            (PAGE, "page_perms"),
            (COLLECTION, "collection_perms"),
            (SITE, "site_perms"),
        ):
            for obj_id, perms in getattr(self, attr).items():
                out.update((kind, obj_id, perm) for perm in perms)
        return out

    def is_empty(self):
        return not self.records()

    # ── Page tree housekeeping ───────────────────────────────────────────

    def spread_root_page_permissions(self):
        """
        Move page permissions held on the very top of the page tree (above
        every site's homepage) onto each site's homepage.

        Wagtail's default groups were set up that way.  Nothing changes for
        any site's pages, but each site's "Whole site" row then shows the
        truth and can be switched off.  Returns True if anything moved.
        """
        root = Page.get_first_root_node()
        if root is None or root.pk not in self.page_perms:
            return False
        codenames = self.page_perms.pop(root.pk)
        for root_page_id in Site.objects.values_list("root_page_id", flat=True):
            self.page_perms.setdefault(root_page_id, set()).update(codenames)
        return True

    def drop_empty(self):
        for attr in ("page_perms", "collection_perms", "site_perms"):
            mapping = getattr(self, attr)
            for obj_id in [k for k, v in mapping.items() if not v]:
                del mapping[obj_id]

    # ── Writing ──────────────────────────────────────────────────────────

    @transaction.atomic
    def save_to(self, group):
        """Make the group's permission records exactly these."""
        self.drop_empty()
        current = AccessState.for_group(group).records()
        wanted = self.records()
        to_add = wanted - current
        to_remove = current - wanted

        lookup = _permission_lookup(
            {perm for _, _, perm in to_add | to_remove}, page_codenames={
                perm for kind, _, perm in to_add | to_remove if kind == PAGE
            }
        )

        remove_global = [lookup[p] for k, _, p in to_remove if k == GLOBAL and p in lookup]
        if remove_global:
            group.permissions.remove(*remove_global)
        add_global = [lookup[p] for k, _, p in to_add if k == GLOBAL and p in lookup]
        if add_global:
            group.permissions.add(*add_global)

        for kind, obj_id, perm in to_remove:
            if kind == PAGE:
                GroupPagePermission.objects.filter(
                    group=group, page_id=obj_id, permission=lookup[f"wagtailcore.{perm}"]
                ).delete()
            elif kind == COLLECTION and perm in lookup:
                GroupCollectionPermission.objects.filter(
                    group=group, collection_id=obj_id, permission=lookup[perm]
                ).delete()
            elif kind == SITE and perm in lookup:
                GroupSitePermission.objects.filter(
                    group=group, site_id=obj_id, permission=lookup[perm]
                ).delete()

        GroupPagePermission.objects.bulk_create([
            GroupPagePermission(
                group=group, page_id=obj_id, permission=lookup[f"wagtailcore.{perm}"]
            )
            for kind, obj_id, perm in to_add
            if kind == PAGE
        ])
        GroupCollectionPermission.objects.bulk_create([
            GroupCollectionPermission(
                group=group, collection_id=obj_id, permission=lookup[perm]
            )
            for kind, obj_id, perm in to_add
            if kind == COLLECTION and perm in lookup
        ])
        GroupSitePermission.objects.bulk_create([
            GroupSitePermission(group=group, site_id=obj_id, permission=lookup[perm])
            for kind, obj_id, perm in to_add
            if kind == SITE and perm in lookup
        ])


def _permission_lookup(keys, page_codenames=()):
    """{"app.codename": Permission} for the given keys and page codenames."""
    wanted = set(keys) | {f"wagtailcore.{c}" for c in page_codenames}
    by_app = {}
    for key in wanted:
        if "." not in key:
            continue
        app_label, codename = key.split(".", 1)
        by_app.setdefault(app_label, set()).add(codename)
    lookup = {}
    for app_label, codenames in by_app.items():
        for permission in Permission.objects.filter(
            content_type__app_label=app_label, codename__in=codenames
        ).select_related("content_type"):
            # wagtailcore has several models; page permissions are the ones
            # on the page content type, collections on the collection one.
            lookup.setdefault(_key(app_label, permission.codename), permission)
    return lookup


# ── Who may change what ──────────────────────────────────────────────────

class Holder:
    """What a signed-in user can do themselves."""

    def __init__(self, user):
        self.user = user
        self.is_superuser = bool(
            user is not None and user.is_active and user.is_superuser
        )
        if self.is_superuser or user is None or not user.is_active:
            self.state = AccessState()
            self.global_perms = set()
        else:
            self.state = AccessState.for_groups(user.groups.all())
            # Direct user permissions count too (home 0017 gave some that way).
            self.global_perms = set(user.get_all_permissions())
        self._page_paths = {}
        self._collection_paths = {}

    # Paths let "on this page or one above it" be a string prefix test.
    def _path(self, cache, model, obj_id):
        if obj_id not in cache:
            cache[obj_id] = (
                model.objects.filter(pk=obj_id).values_list("path", flat=True).first()
                or ""
            )
        return cache[obj_id]

    def _held_under(self, cache, model, holdings, obj_id, perm):
        target = self._path(cache, model, obj_id)
        if not target:
            return False
        for held_id, perms in holdings.items():
            if perm in perms:
                held_path = self._path(cache, model, held_id)
                if held_path and target.startswith(held_path):
                    return True
        return False

    def covers(self, record):
        """True if this user may give the (kind, object id, permission) record."""
        if self.is_superuser:
            return True
        kind, obj_id, perm = record
        if kind == GLOBAL:
            if perm in MANAGE_GROUPS_PERMISSIONS:
                return False
            return perm in self.global_perms or is_inert_global(perm)
        if kind == PAGE:
            return self._held_under(
                self._page_paths, Page, self.state.page_perms, obj_id, perm
            )
        if kind == COLLECTION:
            return self._held_under(
                self._collection_paths, Collection, self.state.collection_perms, obj_id, perm
            )
        if kind == SITE:
            return perm in self.global_perms or perm in self.state.site_perms.get(obj_id, ())
        return False

    def covers_all(self, records):
        return all(self.covers(record) for record in records)


# ── Groups ───────────────────────────────────────────────────────────────

def board_role_names():
    """Group names whose members the editorial board sets (literati.sync_editorial_staff)."""
    from literati.models import EditorialBoardMember

    return {label for _value, label in EditorialBoardMember.ROLE_CHOICES}


def board_role_for(group):
    """The board role a group is tied to by its name, or None."""
    if group is None or not group.name:
        return None
    return group.name if group.name in board_role_names() else None


def can_manage_groups(user):
    """May open the Groups screen and the Access overview at all."""
    if user is None or not user.is_authenticated or not user.is_active:
        return False
    return user.is_superuser or user.has_perm("auth.change_group")


def _is_member(user, group):
    return group.pk is not None and user.groups.filter(pk=group.pk).exists()


def edit_refusal(user, group, holder=None):
    """
    Why `user` may only look at `group`, or None if they may change it.

    "self": they are in it.  "beyond": it can do something they can't.
    """
    if user.is_superuser and user.is_active:
        return None
    if not user.has_perm("auth.change_group"):
        return "beyond"
    if _is_member(user, group):
        return "self"
    holder = holder or Holder(user)
    if not holder.covers_all(AccessState.for_group(group).records()):
        return "beyond"
    return None


def can_edit_group(user, group, holder=None):
    return edit_refusal(user, group, holder) is None


def can_delete_group(user, group, holder=None):
    if user.is_superuser and user.is_active:
        return True
    return user.has_perm("auth.delete_group") and can_edit_group(user, group, holder)


def editable_groups(user):
    """Groups `user` may change, in name order."""
    from django.contrib.auth.models import Group

    groups = Group.objects.order_by("name")
    if user.is_superuser and user.is_active:
        return list(groups)
    if not user.has_perm("auth.change_group"):
        return []
    holder = Holder(user)
    return [group for group in groups if can_edit_group(user, group, holder)]
