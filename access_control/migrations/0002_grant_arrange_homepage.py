"""
Give "Arrange the homepage" to every group that can open Homepage Layout today.

Homepage Layout used to let in anyone who could edit the homepage, which in
Wagtail means a group with "edit" on the homepage or on a page above it.  It
now asks for its own permission, so this hands that permission to exactly
those groups: nobody loses access on the day it ships.

Only existing groups are touched; none is created.
"""
from django.db import migrations

CODENAME = "arrange_homepage"
NAME = "Can arrange the homepage"


def grant(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    GroupPagePermission = apps.get_model("wagtailcore", "GroupPagePermission")
    Page = apps.get_model("wagtailcore", "Page")

    # post_migrate creates it too, but only after the whole run; create it
    # here so the grant below can't race it.
    content_type, _ = ContentType.objects.get_or_create(
        app_label="access_control", model="accesscontrol"
    )
    permission, _ = Permission.objects.get_or_create(
        content_type=content_type, codename=CODENAME, defaults={"name": NAME}
    )

    homepage_type = ContentType.objects.filter(app_label="home", model="homepage").first()
    if homepage_type is None:
        return
    homepage_paths = list(
        Page.objects.filter(content_type=homepage_type).values_list("path", flat=True)
    )
    if not homepage_paths:
        return

    grants = GroupPagePermission.objects.filter(
        permission__content_type__app_label="wagtailcore",
        permission__codename="change_page",
    ).select_related("group", "page")
    for grant_record in grants:
        if any(path.startswith(grant_record.page.path) for path in homepage_paths):
            grant_record.group.permissions.add(permission)


def revoke(apps, schema_editor):
    Permission = apps.get_model("auth", "Permission")
    Permission.objects.filter(
        content_type__app_label="access_control", codename=CODENAME
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("access_control", "0001_initial"),
        ("home", "0023_trialmodesettings_unavailable_page"),
        ("wagtailcore", "0097_baselogentry_uuid_action_timestamp_indexes"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [migrations.RunPython(grant, revoke)]
