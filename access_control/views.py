"""
Settings -> Groups, rebuilt around plain-language abilities, plus the
Access overview.

* The group screen (create / edit) uses ``forms.GroupAccessForm``.  A group
  the signed-in user may not change (they are in it, or it can do something
  they can't) opens read-only, with the reason at the top.
* Members are added and removed on the group screen itself, so a group
  manager doesn't also need "Reader accounts", which opens every reader's
  personal details.  Board-role groups list their members read-only: the
  editorial board sets them.
* Wagtail's own permission grid stays reachable for superusers, as
  "Advanced: individual permissions".
"""
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.functional import cached_property
from django.utils.translation import gettext
from django.utils.translation import gettext as _wagtail_gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST
from wagtail.admin.ui.tables import Column, TitleColumn
from wagtail.admin.utils import set_query_params
from wagtail.admin.views import generic
from wagtail.admin.widgets.button import HeaderButton
from wagtail.log_actions import log
from wagtail.users.forms import GroupForm
from wagtail.users.views import groups as wagtail_groups

from . import values as v
from .abilities import ABILITIES, MEDIA, SECTIONS
from .forms import GroupAccessForm
from .state import (
    AccessState,
    Holder,
    board_role_for,
    can_delete_group,
    can_manage_groups,
    edit_refusal,
)

TEMPLATE = "access_control/group_form.html"

REFUSALS = {
    "self": _("നിങ്ങൾ അംഗമായ ഗ്രൂപ്പ് മാറ്റാനാവില്ല."),
    "beyond": _("നിങ്ങൾക്ക് ചെയ്യാനാകാത്ത കാര്യങ്ങൾ ഈ ഗ്രൂപ്പിനുള്ളതിനാൽ കാണാൻ മാത്രമേ കഴിയൂ."),
}

MAX_SEARCH_RESULTS = 20


def _display_name(user):
    return user.name or user.get_full_name() or str(user)


# ── Group screen ─────────────────────────────────────────────────────────

class AccessFormViewMixin:
    @cached_property
    def holder(self):
        return Holder(self.request.user)

    @cached_property
    def refusal(self):
        group = getattr(self, "object", None)
        if group is None or group.pk is None:
            return None
        return edit_refusal(self.request.user, group, self.holder)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["for_user"] = self.request.user
        kwargs["read_only"] = self.refusal is not None
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        group = getattr(self, "object", None)
        context["refusal"] = REFUSALS.get(self.refusal)
        context["board_role"] = board_role_for(group) if group and group.pk else None
        context["is_superuser"] = self.holder.is_superuser
        if group is not None and group.pk is not None:
            context.update(members_context(self.request, group, self.refusal))
            if self.holder.is_superuser:
                context["advanced_url"] = reverse("wagtailusers_groups:advanced", args=[group.pk])
        return context


def members_context(request, group, refusal):
    """The Members panel: who is in the group, and the "Add a person" search."""
    User = get_user_model()
    board_role = board_role_for(group)
    members = sorted(group.user_set.all(), key=lambda u: _display_name(u).casefold())
    can_change = refusal is None and board_role is None
    query = (request.GET.get("find") or "").strip()
    results = None
    if can_change and query:
        results = list(
            User.objects.filter(name__icontains=query, is_active=True)
            .exclude(groups=group)
            .order_by("-is_staff", "name")[:MAX_SEARCH_RESULTS]
        )
    return {
        "members": [{"user": u, "name": _display_name(u)} for u in members],
        "members_can_change": can_change,
        "members_url": reverse("wagtailusers_groups:members", args=[group.pk]),
        "find_query": query,
        "find_results": (
            None if results is None
            else [{"user": u, "name": _display_name(u)} for u in results]
        ),
    }


class CreateView(AccessFormViewMixin, generic.CreateView):
    page_title = _("പുതിയ ഗ്രൂപ്പ്")
    success_message = wagtail_groups.CreateView.success_message


class EditView(AccessFormViewMixin, generic.EditView):
    success_message = wagtail_groups.EditView.success_message
    error_message = wagtail_groups.EditView.error_message
    context_object_name = "group"

    @cached_property
    def header_buttons(self):
        # "View users in this group" opens Settings -> Users, which needs
        # "Reader accounts"; the members are listed on this page anyway.
        if not self.request.user.has_perm("reader.change_readeruser"):
            return []
        return [
            HeaderButton(
                _wagtail_gettext("View users in this group"),  # Wagtail's own wording and translation
                url=set_query_params(
                    reverse("wagtailusers_users:index"), {"group": self.object.pk}
                ),
                icon_name="user",
            )
        ]

    @cached_property
    def can_delete(self):
        return can_delete_group(self.request.user, self.object, self.holder)

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        if self.refusal is not None:
            raise PermissionDenied
        return super().post(request, *args, **kwargs)


class DeleteView(wagtail_groups.DeleteView):
    def setup(self, request, *args, **kwargs):
        super().setup(request, *args, **kwargs)
        if not can_delete_group(request.user, self.object):
            raise PermissionDenied


class IndexView(wagtail_groups.IndexView):
    columns = [
        TitleColumn(
            "name",
            label=_("ഗ്രൂപ്പിന്റെ പേര്"),
            sort_key="name",
            url_name="wagtailusers_groups:edit",
        ),
        Column("member_count", label=_("അംഗങ്ങൾ"), sort_key="member_count"),
    ]

    def get_base_queryset(self):
        return super().get_base_queryset().annotate(member_count=Count("user"))


class AdvancedEditView(wagtail_groups.EditView):
    """Wagtail's own permission grid, for what the abilities don't cover."""

    def setup(self, request, *args, **kwargs):
        super().setup(request, *args, **kwargs)
        if not (request.user.is_active and request.user.is_superuser):
            raise PermissionDenied

    def get_edit_url(self):
        return reverse("wagtailusers_groups:advanced", args=[self.object.pk])

    def get_success_url(self):
        return reverse("wagtailusers_groups:edit", args=[self.object.pk])

    def get_page_subtitle(self):
        return gettext("വിപുലം: ഓരോ അനുമതിയും പ്രത്യേകം")


@require_POST
def members_view(request, pk):
    """Add or remove one person, then go back to the group screen."""
    group = get_object_or_404(Group, pk=pk)
    if edit_refusal(request.user, group) is not None or board_role_for(group):
        raise PermissionDenied
    User = get_user_model()
    member = get_object_or_404(User, pk=request.POST.get("user"))
    name = _display_name(member)
    if request.POST.get("action") == "add":
        group.user_set.add(member)
        log(instance=member, action="wagtail.added_to_group", user=request.user,
            data={"group": group.name, "group_id": group.pk})
        messages.success(
            request, gettext("%(name)s, %(group)s ഗ്രൂപ്പിൽ ചേർന്നു.") % {"name": name, "group": group.name}
        )
    elif request.POST.get("action") == "remove":
        group.user_set.remove(member)
        log(instance=member, action="wagtail.removed_from_group", user=request.user,
            data={"group": group.name, "group_id": group.pk})
        messages.success(
            request,
            gettext("%(name)s, %(group)s ഗ്രൂപ്പിൽ നിന്ന് നീക്കി.") % {"name": name, "group": group.name},
        )
    return redirect(reverse("wagtailusers_groups:edit", args=[group.pk]) + "#tab-members")


class AccessGroupViewSet(wagtail_groups.GroupViewSet):
    index_view_class = IndexView
    add_view_class = CreateView
    edit_view_class = EditView
    delete_view_class = DeleteView

    def get_form_class(self, for_update=False):
        return GroupAccessForm

    def get_add_view_kwargs(self, **kwargs):
        return super().get_add_view_kwargs(template_name=TEMPLATE, **kwargs)

    def get_edit_view_kwargs(self, **kwargs):
        return super().get_edit_view_kwargs(template_name=TEMPLATE, **kwargs)

    @property
    def advanced_view(self):
        return self.construct_view(
            AdvancedEditView,
            **super().get_edit_view_kwargs(
                form_class=GroupForm, template_name="wagtailusers/groups/edit.html"
            ),
        )

    def get_urlpatterns(self):
        return super().get_urlpatterns() + [
            path("advanced/<int:pk>/", self.advanced_view, name="advanced"),
            path("members/<int:pk>/", members_view, name="members"),
        ]


# ── Access overview ──────────────────────────────────────────────────────

def overview_view(request):
    if not can_manage_groups(request.user):
        raise PermissionDenied

    groups = list(Group.objects.order_by("name").annotate(member_count=Count("user")))
    states = {group.pk: AccessState.for_group(group) for group in groups}
    for state in states.values():
        state.spread_root_page_permissions()
    root_id = v.root_collection_id()
    page_rows = v.page_section_rows()

    by_section = {}
    for ability in ABILITIES:
        by_section.setdefault(ability.section, []).append(ability)

    def row(label, kind, item, sensitive=False):
        return {
            "label": label,
            "sensitive": sensitive,
            "cells": [v.overview_cell(states[g.pk], kind, item, root_id) for g in groups],
        }

    sections = [{"label": None, "rows": [row(a.label, "ability", a) for a in by_section["main"]]}]
    for key, label in SECTIONS:
        rows = []
        if key == "pages":
            rows += [row(r.label, "page", r) for r in page_rows]
        if key == "media":
            rows += [row(kind.label, "media", kind) for kind in MEDIA]
        rows += [row(a.label, "ability", a, a.sensitive) for a in by_section.get(key, [])]
        sections.append({"label": label, "rows": rows})

    return TemplateResponse(request, "access_control/overview.html", {
        "page_title": gettext("പ്രവേശന അവലോകനം"),
        "header_icon": "group",
        "groups": [
            {
                "group": g,
                "url": reverse("wagtailusers_groups:edit", args=[g.pk]),
                "member_count": g.member_count,
            }
            for g in groups
        ],
        "sections": sections,
    })
