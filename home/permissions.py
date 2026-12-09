"""
Who may open the admin-only reporting pages (audit log, analytics).

Each of those views used to carry its own inline test —
``is_staff or is_superuser or groups__name__in=['Editors', 'Moderators']`` —
so the only way to let another role in was to edit Python and redeploy, and
the ``reader`` audit-log view carried no test at all.

Access now rides on two real Django permissions hung off
``home.models.AdminReportAccess``, which means it can be ticked per group in
Wagtail's Settings -> Groups screen (for a Chief Editor group, say) exactly
like every other permission.  Only superusers pass unconditionally.

`is_staff` is deliberately NOT enough: literati.sync_editorial_staff grants
is_staff to every current board member, and the audit log holds readers'
personal data. Staff who were appointed by hand received the permissions
directly (migration home 0017); board members get them only through a
group an admin chooses to grant them to.

The same goes for everything else staff status used to give (reading the
whole archive, comment and postbox alerts, deleting comments on the site,
theme preview, seeing everything in trial mode, not being counted in
analytics).  Each now follows an ability in Settings -> Groups; see the
helpers at the end of this module and access_control migration 0004.
"""

AUDIT_LOG_PERMISSION = "home.view_auditlog"
ANALYTICS_PERMISSION = "home.view_analytics"
# "Arrange the homepage" in Settings -> Groups (access_control).
HOMEPAGE_LAYOUT_PERMISSION = "access_control.arrange_homepage"
ADMIN_ACCESS_PERMISSION = "wagtailadmin.access_admin"
# "Read the full archive without a subscription".
READ_FULL_ARCHIVE_PERMISSION = "access_control.read_full_archive"
# Part of "Moderate comments": comment alerts, and deleting any comment on the site.
COMMENT_MODERATION_PERMISSION = "kalapila.change_comment"
COMMENT_DELETE_PERMISSION = "kalapila.delete_comment"
# Part of "Postbox": postbox alerts, and readers' postbox images.
POSTBOX_PERMISSION = "postbox.change_postbox"


def _has_report_access(user, permission):
    """Superusers always; everyone else needs `permission` (directly or via a group)."""
    if user is None or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user.has_perm(permission)


def can_view_audit_log(user):
    """True when `user` may read the audit log."""
    return _has_report_access(user, AUDIT_LOG_PERMISSION)


def can_view_analytics(user):
    """True when `user` may read the analytics dashboard."""
    return _has_report_access(user, ANALYTICS_PERMISSION)


def can_arrange_homepage(user):
    """
    True when `user` may open Homepage Layout and save it as a draft.

    Publishing the result still needs permission to publish the homepage
    itself (home.layout_views).
    """
    return _has_report_access(user, HOMEPAGE_LAYOUT_PERMISSION)


def users_with_permission(permission):
    """Active users who hold `permission` (directly or via a group), and superusers."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission
    from django.db.models import Q

    app_label, codename = permission.split(".")
    held = Permission.objects.filter(content_type__app_label=app_label, codename=codename)
    return (
        get_user_model().objects
        .filter(is_active=True)
        .filter(
            Q(is_superuser=True)
            | Q(groups__permissions__in=held)
            | Q(user_permissions__in=held)
        )
        .distinct()
    )


def admin_users():
    """Everyone who can sign in to the admin now, however they got that access."""
    return users_with_permission(ADMIN_ACCESS_PERMISSION)


# ── What staff status used to give ──────────────────────────────────────

def can_use_admin(user):
    """
    "Sign in to the admin": also sees everything while trial mode is on, and
    their visits and reads aren't counted in analytics.
    """
    return _has_report_access(user, ADMIN_ACCESS_PERMISSION)


def can_read_full_archive(user):
    """Reads every issue and article in full without a subscription."""
    return _has_report_access(user, READ_FULL_ARCHIVE_PERMISSION)


def can_moderate_comments(user):
    """Gets comment alerts (dashboard and email)."""
    return _has_report_access(user, COMMENT_MODERATION_PERMISSION)


def can_delete_any_comment(user):
    """May remove anyone's comment from the article page."""
    return _has_report_access(user, COMMENT_DELETE_PERMISSION)


def can_handle_postbox(user):
    """Gets postbox alerts and may open readers' postbox images."""
    return _has_report_access(user, POSTBOX_PERMISSION)


def can_preview_themes(user, site):
    """May preview site themes on `site`: whoever may change that site's theme."""
    if user is None or not user.is_authenticated or site is None:
        return False
    from wagtail.permission_policies.sites import SitePermissionPolicy

    from home.models import SiteThemeSettings

    policy = SitePermissionPolicy(SiteThemeSettings)
    return policy.user_has_any_permission_for_instance(user, ["change"], site)
