from django.contrib.auth.models import Permission
from django.urls import path, reverse
from django.utils.translation import gettext_lazy as _
from wagtail import hooks
from wagtail.admin.menu import MenuItem

from .state import can_manage_groups
from .views import overview_view


@hooks.register("register_admin_urls")
def register_overview_url():
    return [path("access-overview/", overview_view, name="access_control_overview")]


class _OverviewMenuItem(MenuItem):
    """Shown to whoever can manage groups - a link to a 403 is worse than none."""

    def is_shown(self, request):
        return can_manage_groups(request.user)


@hooks.register("register_settings_menu_item")
def register_overview_menu_item():
    return _OverviewMenuItem(
        _("പ്രവേശന അവലോകനം"),
        reverse("access_control_overview"),
        icon_name="table",
        order=602,  # just after Groups (601)
    )


@hooks.register("register_permissions")
def register_access_control_permissions():
    """So the superusers' Advanced screen lists them like every other permission."""
    return Permission.objects.filter(content_type__app_label="access_control")
