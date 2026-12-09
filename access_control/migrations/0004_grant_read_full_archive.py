"""
Give "Read the full archive without a subscription" to everyone who reads it
through staff status today, so nobody loses it when staff status stops
counting.

* The editorial board's role groups ("Editor", "Associate Editor",
  "Managing Editor", "Board Member") get it, so current and future board
  members have it through their role.  literati.sync_editorial_staff keeps
  those groups' members in step with the current board, but only for groups
  that exist, so any of the four that is missing is created here and filled
  from the current board the same way the sync would.
* Staff appointed by hand (staff, but not through the board, and not
  superusers, who read everything anyway) get it on their own account.

The other things staff status gave now follow existing abilities and are
not handed out here (as decided for this change): comment alerts and deleting
comments on the site go with "Moderate comments", postbox alerts and images
with "Postbox", theme preview with "Site theme", and trial mode / analytics
with "Sign in to the admin".
"""
from django.db import migrations

CODENAME = "read_full_archive"
NAME = "Can read the full archive without a subscription"

# literati.models.EditorialBoardMember.ROLE_CHOICES, as they stand today.
BOARD_ROLES = {
    "editor": "Editor",
    "associate": "Associate Editor",
    "managing": "Managing Editor",
    "board": "Board Member",
}


def grant(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")
    ReaderUser = apps.get_model("reader", "ReaderUser")
    EditorialBoardMember = apps.get_model("literati", "EditorialBoardMember")

    # post_migrate creates it too, but only after the whole run.
    content_type, _ = ContentType.objects.get_or_create(
        app_label="access_control", model="accesscontrol"
    )
    permission, _ = Permission.objects.get_or_create(
        content_type=content_type, codename=CODENAME, defaults={"name": NAME}
    )

    memberships = EditorialBoardMember.objects.filter(
        board__is_current=True, is_active=True, editor__reader_user__isnull=False
    ).values_list("role", "editor__reader_user_id")

    for role, group_name in BOARD_ROLES.items():
        group, created = Group.objects.get_or_create(name=group_name)
        group.permissions.add(permission)
        if created:
            for user in ReaderUser.objects.filter(
                pk__in=[user_id for r, user_id in memberships if r == role]
            ):
                user.groups.add(group)

    for user in ReaderUser.objects.filter(
        is_staff=True, staff_granted_by_board=False, is_superuser=False
    ):
        user.user_permissions.add(permission)


def revoke(apps, schema_editor):
    Permission = apps.get_model("auth", "Permission")
    Permission.objects.filter(
        content_type__app_label="access_control", codename=CODENAME
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("access_control", "0003_read_full_archive_permission"),
        ("reader", "0013_readeruser_metered_articles"),
        ("literati", "0007_alter_literati_pincode_alter_literati_state"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [migrations.RunPython(grant, revoke)]
