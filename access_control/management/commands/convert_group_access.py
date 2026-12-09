"""
Bring existing groups into line with the abilities on Settings -> Groups.

    python manage.py convert_group_access            # report only
    python manage.py convert_group_access --apply    # make the changes

The report lists, for each group, what it can do now, what would change and
what is kept as it is because the new screen has no place for it.  See
access_control/convert.py for the rules.
"""
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import translation

from access_control.convert import convert
from access_control.state import AccessState
from access_control.values import page_section_rows, root_collection_id, summary


class Command(BaseCommand):
    help = "Convert groups to the abilities on the Settings -> Groups screen (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply", action="store_true", help="Make the changes (default: only report them)."
        )
        parser.add_argument(
            "--group", action="append", default=[], metavar="NAME",
            help="Only this group (repeat for more).",
        )

    def handle(self, *args, apply=False, group=(), **options):
        groups = Group.objects.order_by("name")
        if group:
            groups = groups.filter(name__in=group)
            missing = set(group) - set(groups.values_list("name", flat=True))
            if missing:
                self.stderr.write(f"No group called: {', '.join(sorted(missing))}")

        with translation.override("en"):
            page_rows = page_section_rows()
            root_id = root_collection_id()
            changed = 0
            for g in groups:
                report = convert(g, AccessState.for_group(g))
                self._print(report, page_rows, root_id)
                if report.changed:
                    changed += 1
                    if apply:
                        with transaction.atomic():
                            report.after.save_to(g)

        self.stdout.write("")
        if not changed:
            self.stdout.write(self.style.SUCCESS("Nothing to convert."))
        elif apply:
            self.stdout.write(self.style.SUCCESS(f"Converted {changed} group(s)."))
        else:
            self.stdout.write(self.style.WARNING(
                f"{changed} group(s) would change. Nothing was saved; "
                "run again with --apply to make these changes."
            ))

    def _print(self, report, page_rows, root_id):
        out = self.stdout.write
        out("")
        out(self.style.MIGRATE_HEADING(f"Group: {report.group.name}"))
        out(f"  Members: {report.group.user_set.count()}")
        out("  Can do now:")
        # Shown as the screen shows it: top-of-tree page access as "Whole site".
        now = report.before.copy()
        now.spread_root_page_permissions()
        for line in summary(now, page_rows, root_id) or ["(nothing)"]:
            out(f"    - {line}")
        if report.changed:
            out("  Changes:")
            for note in report.changes:
                out(f"    * {note}")
            out("  Can do after:")
            for line in summary(report.after, page_rows, root_id) or ["(nothing)"]:
                out(f"    - {line}")
        else:
            out("  No changes.")
        if report.kept:
            out("  Kept as it is (not on the new screen):")
            for note in report.kept:
                out(f"    ? {note}")
