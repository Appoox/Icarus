"""
Settings -> Groups in plain-language abilities, the Members tab and the
Access overview (access_control).
"""
from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse
from wagtail.models import (
    Collection,
    GroupCollectionPermission,
    GroupPagePermission,
    Page,
    Site,
)

from access_control.abilities import ABILITIES, ABILITIES_BY_KEY, is_inert_global
from access_control.forms import GroupAccessForm
from access_control.state import AccessState, Holder, editable_groups

User = get_user_model()


def perm(key):
    app_label, codename = key.split(".")
    return Permission.objects.get(content_type__app_label=app_label, codename=codename)


def give(group, *keys):
    group.permissions.add(*[perm(key) for key in keys])


def give_page(group, page, *codenames):
    for codename in codenames:
        GroupPagePermission.objects.create(
            group=group, page=page, permission=perm(f"wagtailcore.{codename}")
        )


def ability_perms(key):
    return ABILITIES_BY_KEY[key].permissions


def post_data(form, **changes):
    """
    What a browser would send for `form` as it is shown, with `changes` on
    top (a value of None leaves the field out, i.e. an unticked box).
    """
    data = {}
    for name, field in form.fields.items():
        if field.disabled:
            continue  # browsers don't send disabled controls
        value = form.get_initial_for_field(field, name)
        if isinstance(field, forms.BooleanField):
            if value:
                data[name] = "on"
        elif isinstance(field, forms.MultipleChoiceField):
            data[name] = [str(item) for item in (value or [])]
        elif value is not None:
            data[name] = str(value)
    data.update(changes)
    return {key: value for key, value in data.items() if value is not None}


class AccessFixture(TestCase):
    def setUp(self):
        from articles.models import ArticleIndexPage
        from home.models import HomePage
        from issue.models import IssueIndexPage
        from literati.models import AuthorIndexPage

        root = Page.get_first_root_node()
        self.home = root.add_child(instance=HomePage(title="Home", slug="home-ac"))
        Site.objects.all().delete()
        self.site = Site.objects.create(
            hostname="localhost", root_page=self.home, is_default_site=True, site_name="Test"
        )
        self.articles = self.home.add_child(instance=ArticleIndexPage(title="Articles", slug="articles"))
        self.issues = self.home.add_child(instance=IssueIndexPage(title="Issues", slug="issues"))
        self.authors = self.home.add_child(instance=AuthorIndexPage(title="Authors", slug="authors"))
        self.root_collection = Collection.get_first_root_node()

        self.superuser = User.objects.create_superuser("+918811000001", "Root", "x")

        # A Chief Editor who manages groups and can do a little else.
        self.chief_group = Group.objects.create(name="Chief Editor")
        give(self.chief_group, "wagtailadmin.access_admin", *ability_perms("manage_groups"),
             *ability_perms("glossary"), *ability_perms("moderate_comments"))
        give_page(self.chief_group, self.home, "add_page", "change_page", "publish_page")
        self.chief = User.objects.create_user("+918811000002", "Anitha Chief", is_staff=True)
        self.chief.groups.add(self.chief_group)

        self.writer = User.objects.create_user("+918811000003", "Babu Writer", is_staff=True)
        self.reader = User.objects.create_user("+918811000004", "Chitra Reader")

    def edit_url(self, group):
        return reverse("wagtailusers_groups:edit", args=[group.pk])

    def form_for(self, user, group=None):
        return GroupAccessForm(instance=group or Group(), for_user=user)

    def save_as(self, user, group, **changes):
        self.client.force_login(user)
        data = post_data(self.form_for(user, group), **{"name": group.name, **changes})
        return self.client.post(self.edit_url(group), data)

    def assertRefused(self, response):
        """Wagtail's admin turns "not allowed" into a trip back to the dashboard."""
        if response.status_code == 403:
            return
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("wagtailadmin_home"))

    def state(self, group):
        return AccessState.for_group(group)


class RegistryTests(TestCase):
    def test_every_permission_the_old_grid_offers_belongs_to_an_ability(self):
        from wagtail import hooks

        reverse("wagtailadmin_home")  # load the admin URLs, which register viewset permissions
        mapped = set()
        for ability in ABILITIES:
            mapped |= set(ability.permissions)
        offered = Permission.objects.none()
        for fn in hooks.get_hooks("register_permissions"):
            offered |= fn()
        missing = sorted(
            key
            for key in (
                f"{p.content_type.app_label}.{p.codename}"
                for p in offered.select_related("content_type")
            )
            if key not in mapped and not is_inert_global(key)
        )
        self.assertEqual(missing, [], "Add these to an ability in access_control/abilities.py")

    def test_every_ability_names_real_permissions(self):
        have = {
            f"{p.content_type.app_label}.{p.codename}"
            for p in Permission.objects.select_related("content_type")
        }
        for ability in ABILITIES:
            for key in ability.permissions:
                self.assertIn(key, have, ability.key)


class GroupEditorTests(AccessFixture):
    def test_saving_without_changes_changes_nothing(self):
        group = Group.objects.create(name="Old style")
        give(group, "wagtailadmin.access_admin", "issue.add_topic")  # part of an ability
        root = Page.get_first_root_node()
        give_page(group, root, "add_page", "change_page")
        GroupCollectionPermission.objects.create(
            group=group, collection=self.root_collection, permission=perm("wagtailimages.choose_image")
        )
        before = self.state(group).records()

        response = self.save_as(self.superuser, group)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.state(group).records(), before)

    def test_ticking_and_unticking_an_ability(self):
        group = Group.objects.create(name="Desk")
        self.save_as(self.superuser, group, ab__glossary="on", ab__access_admin="on")
        state = self.state(group)
        self.assertTrue(set(ability_perms("glossary")) <= state.global_perms)
        self.assertIn("wagtailadmin.access_admin", state.global_perms)

        self.save_as(self.superuser, group, ab__glossary=None)
        self.assertFalse(set(ability_perms("glossary")) & self.state(group).global_perms)

    def test_page_section_levels(self):
        group = Group.objects.create(name="Writers")
        self.save_as(self.superuser, group, **{f"pg__{self.articles.pk}": "own"})
        self.assertEqual(self.state(group).page_perms, {self.articles.pk: {"add_page"}})

        self.save_as(self.superuser, group, **{
            f"pg__{self.articles.pk}": "publish",
            f"pg__{self.articles.pk}__lock": "on",
        })
        self.assertEqual(
            self.state(group).page_perms[self.articles.pk],
            {"add_page", "change_page", "publish_page", "lock_page", "unlock_page"},
        )

    def test_top_of_tree_page_access_is_shown_and_saved_on_the_homepage(self):
        group = Group.objects.create(name="Legacy editors")
        give_page(group, Page.get_first_root_node(), "add_page", "change_page")
        form = self.form_for(self.superuser, group)
        self.assertEqual(form.initial.get(f"pg__{self.home.pk}") or form.fields[f"pg__{self.home.pk}"].initial, "edit")

        self.save_as(self.superuser, group, **{f"pg__{self.articles.pk}": "publish"})
        pages = self.state(group).page_perms
        self.assertEqual(pages[self.home.pk], {"add_page", "change_page"})
        self.assertNotIn(Page.get_first_root_node().pk, pages)

    def test_images_level(self):
        group = Group.objects.create(name="Picture desk")
        self.save_as(self.superuser, group, md__images="use")
        self.assertEqual(
            self.state(group).collection_perms,
            {self.root_collection.pk: {"wagtailimages.choose_image"}},
        )

    def test_partly_on_is_kept_until_clicked(self):
        group = Group.objects.create(name="Topics only")
        give(group, "issue.add_topic")
        form = self.form_for(self.superuser, group)
        self.assertIn("ab__topics_volumes__touched", form.fields)

        self.save_as(self.superuser, group)  # untouched: kept as it is
        # (and, since the group can do something, it gets Sign in with it)
        self.assertEqual(
            self.state(group).global_perms, {"issue.add_topic", "wagtailadmin.access_admin"}
        )

        self.save_as(self.superuser, group, ab__topics_volumes="on", ab__topics_volumes__touched="1")
        self.assertTrue(set(ability_perms("topics_volumes")) <= self.state(group).global_perms)

    def test_summary_lists_what_the_group_can_do(self):
        group = Group.objects.create(name="Desk")
        give(group, *ability_perms("glossary"))
        summary = self.form_for(self.superuser, group).summary
        self.assertIn(str(ABILITIES_BY_KEY["glossary"].label), [str(line) for line in summary])

    def test_duplicate_name_is_refused(self):
        group = Group.objects.create(name="Desk")
        response = self.save_as(self.superuser, group, name="Chief Editor")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Group.objects.get(pk=group.pk).name, "Desk")

    def test_pages_render(self):
        self.client.force_login(self.superuser)
        for url in (
            reverse("wagtailusers_groups:index"),
            reverse("wagtailusers_groups:add"),
            self.edit_url(self.chief_group),
            reverse("wagtailusers_groups:advanced", args=[self.chief_group.pk]),
            reverse("access_control_overview"),
        ):
            self.assertEqual(self.client.get(url).status_code, 200, url)


class DelegationTests(AccessFixture):
    def test_a_manager_can_create_a_group_with_what_they_have(self):
        self.client.force_login(self.chief)
        data = post_data(self.form_for(self.chief), name="Glossary desk",
                         ab__access_admin="on", ab__glossary="on",
                         **{f"pg__{self.articles.pk}": "edit"})
        response = self.client.post(reverse("wagtailusers_groups:add"), data)
        self.assertEqual(response.status_code, 302)
        group = Group.objects.get(name="Glossary desk")
        state = self.state(group)
        self.assertTrue(set(ability_perms("glossary")) <= state.global_perms)
        self.assertEqual(state.page_perms, {self.articles.pk: {"add_page", "change_page"}})

    def test_things_the_manager_lacks_are_locked(self):
        form = self.form_for(self.chief)
        self.assertTrue(form.fields["ab__backups"].disabled)
        self.assertTrue(form.fields["ab__manage_groups"].disabled)
        self.assertFalse(form.fields["ab__glossary"].disabled)

        group = Group.objects.create(name="Desk")
        self.save_as(self.chief, group, ab__backups="on", ab__manage_groups="on")
        self.assertFalse(self.state(group).global_perms)

    def test_a_level_beyond_the_manager_is_refused(self):
        # The chief can publish under the homepage, but can't lock pages.
        group = Group.objects.create(name="Desk")
        response = self.save_as(self.chief, group, **{f"pg__{self.articles.pk}__lock": "on"})
        self.assertFalse(self.state(group).page_perms)
        self.assertIn(response.status_code, (200, 302))

    def test_server_side_check_catches_what_the_form_lets_through(self):
        group = Group.objects.create(name="Desk")
        form = GroupAccessForm(
            data=post_data(self.form_for(self.chief, group), name="Desk"),
            instance=group, for_user=self.chief,
        )
        self.assertTrue(form.is_valid(), form.errors)
        # Pretend the chief lost glossary access since the form was built.
        form.holder.global_perms -= set(ability_perms("glossary"))
        form.cleaned_data["ab__glossary"] = True
        form.changed_data.append("ab__glossary")
        with self.assertRaises(forms.ValidationError):
            form.clean()

    def test_own_group_and_bigger_groups_are_read_only(self):
        bigger = Group.objects.create(name="Backups team")
        give(bigger, *ability_perms("backups"))
        for group in (self.chief_group, bigger):
            self.client.force_login(self.chief)
            page = self.client.get(self.edit_url(group))
            self.assertEqual(page.status_code, 200)
            self.assertTrue(page.context["form"].read_only)
            self.assertRefused(self.client.post(self.edit_url(group), {"name": "x"}))
            delete = reverse("wagtailusers_groups:delete", args=[group.pk])
            self.assertRefused(self.client.post(delete))
        self.assertTrue(Group.objects.filter(pk=bigger.pk, name="Backups team").exists())
        self.assertTrue(Group.objects.filter(name="Chief Editor").exists())

    def test_editable_groups(self):
        small = Group.objects.create(name="Glossary desk")
        give(small, *ability_perms("glossary"))
        bigger = Group.objects.create(name="Backups team")
        give(bigger, *ability_perms("backups"))
        names = [g.name for g in editable_groups(self.chief)]
        self.assertIn("Glossary desk", names)
        self.assertNotIn("Backups team", names)
        self.assertNotIn("Chief Editor", names)  # their own

    def test_only_superusers_see_the_advanced_grid(self):
        url = reverse("wagtailusers_groups:advanced", args=[self.chief_group.pk])
        self.client.force_login(self.chief)
        self.assertNotEqual(self.client.get(url).status_code, 200)
        page = self.client.get(self.edit_url(Group.objects.create(name="Desk")))
        self.assertNotContains(page, url)

    def test_holder_counts_page_access_from_above(self):
        holder = Holder(self.chief)
        self.assertTrue(holder.covers(("page", self.articles.pk, "change_page")))
        self.assertFalse(holder.covers(("page", self.articles.pk, "lock_page")))


class MembersTests(AccessFixture):
    def setUp(self):
        super().setUp()
        self.desk = Group.objects.create(name="Glossary desk")
        give(self.desk, *ability_perms("glossary"))
        self.members_url = reverse("wagtailusers_groups:members", args=[self.desk.pk])

    def test_add_and_remove(self):
        from wagtail.models import ModelLogEntry

        self.client.force_login(self.chief)
        response = self.client.post(self.members_url, {"action": "add", "user": self.writer.pk})
        self.assertRedirects(response, self.edit_url(self.desk) + "#tab-members",
                             fetch_redirect_response=False)
        self.assertTrue(self.writer.groups.filter(pk=self.desk.pk).exists())
        self.assertTrue(ModelLogEntry.objects.filter(action="wagtail.added_to_group").exists())

        self.client.post(self.members_url, {"action": "remove", "user": self.writer.pk})
        self.assertFalse(self.writer.groups.filter(pk=self.desk.pk).exists())

    def test_search_by_name(self):
        self.client.force_login(self.chief)
        page = self.client.get(self.edit_url(self.desk), {"find": "babu"})
        names = [r["name"] for r in page.context["find_results"]]
        self.assertEqual(names, ["Babu Writer"])
        self.assertContains(page, "Babu Writer")

    def test_search_skips_people_already_in(self):
        self.writer.groups.add(self.desk)
        self.client.force_login(self.chief)
        page = self.client.get(self.edit_url(self.desk), {"find": "babu"})
        self.assertEqual(page.context["find_results"], [])

    def test_no_changes_to_groups_the_manager_cant_edit(self):
        bigger = Group.objects.create(name="Backups team")
        give(bigger, *ability_perms("backups"))
        self.client.force_login(self.chief)
        url = reverse("wagtailusers_groups:members", args=[bigger.pk])
        self.assertRefused(self.client.post(url, {"action": "add", "user": self.writer.pk}))
        self.assertFalse(self.writer.groups.filter(pk=bigger.pk).exists())

    def test_board_role_groups_are_read_only(self):
        from literati.models import EditorialBoardMember

        role = EditorialBoardMember.ROLE_CHOICES[0][1]
        # Migration 0004 already made the role groups.
        board_group, _ = Group.objects.get_or_create(name=role)
        self.client.force_login(self.superuser)
        page = self.client.get(self.edit_url(board_group))
        self.assertFalse(page.context["members_can_change"])
        self.assertTrue(page.context["form"].fields["name"].disabled)
        url = reverse("wagtailusers_groups:members", args=[board_group.pk])
        self.assertRefused(self.client.post(url, {"action": "add", "user": self.writer.pk}))
        self.assertFalse(self.writer.groups.filter(pk=board_group.pk).exists())


class OverviewTests(AccessFixture):
    def test_managers_see_every_group(self):
        give(Group.objects.create(name="Glossary desk"), *ability_perms("glossary"))
        self.client.force_login(self.chief)
        page = self.client.get(reverse("access_control_overview"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Glossary desk")
        self.assertContains(page, "Chief Editor")

    def test_others_are_turned_away(self):
        group = Group.objects.create(name="Admins")
        give(group, "wagtailadmin.access_admin")
        self.writer.groups.add(group)
        self.client.force_login(self.writer)
        self.assertNotEqual(self.client.get(reverse("access_control_overview")).status_code, 200)


class UserEditorTests(AccessFixture):
    """Settings -> Users: the Roles tab offers only what the editor may give."""

    def setUp(self):
        super().setUp()
        give(self.chief_group, *ability_perms("reader_accounts"))
        self.desk = Group.objects.create(name="Glossary desk")
        give(self.desk, *ability_perms("glossary"))
        self.backups = Group.objects.create(name="Backups team")
        give(self.backups, *ability_perms("backups"))

    def edit_form(self, editor, user):
        from reader.forms import CustomWagtailUserEditForm

        return CustomWagtailUserEditForm(instance=user, for_user=editor)

    def test_superusers_see_everything(self):
        form = self.edit_form(self.superuser, self.writer)
        self.assertIn("is_superuser", form.fields)
        self.assertEqual(
            set(form.fields["groups"].queryset), set(Group.objects.all())
        )

    def test_managers_get_only_the_groups_they_may_change(self):
        form = self.edit_form(self.chief, self.writer)
        self.assertNotIn("is_superuser", form.fields)
        self.assertEqual(list(form.fields["groups"].queryset), [self.desk])

    def test_other_memberships_are_kept(self):
        self.writer.groups.add(self.backups)
        form = self.edit_form(self.chief, self.writer)
        form.cleaned_data = {"groups": [self.desk]}
        self.assertEqual(set(form.clean_groups()), {self.desk, self.backups})

    def test_people_who_cant_manage_groups_cant_change_them(self):
        group = Group.objects.create(name="Readers desk")
        give(group, "wagtailadmin.access_admin", *ability_perms("reader_accounts"))
        self.writer.groups.add(group)
        form = self.edit_form(self.writer, self.reader)
        self.assertTrue(form.fields["groups"].disabled)
        self.assertNotIn("is_superuser", form.fields)

    def test_create_form_hides_the_administrator_box(self):
        from reader.forms import CustomWagtailUserCreationForm

        form = CustomWagtailUserCreationForm(for_user=self.chief)
        self.assertTrue(form.fields["is_superuser"].disabled)
        self.client.force_login(self.chief)
        page = self.client.get(reverse("wagtailusers_users:add"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'li:has(input[name="is_superuser"])')

    def test_edit_page_renders_for_a_manager(self):
        self.client.force_login(self.chief)
        page = self.client.get(reverse("wagtailusers_users:edit", args=[self.writer.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'name="is_superuser"')
        self.assertContains(page, "Glossary desk")
        self.assertNotContains(page, "Backups team")


class HomepageLayoutAccessTests(AccessFixture):
    def test_the_ability_opens_homepage_layout(self):
        group = Group.objects.create(name="Layout desk")
        give(group, "wagtailadmin.access_admin", "access_control.arrange_homepage")
        self.writer.groups.add(group)
        self.client.force_login(self.writer)
        self.assertEqual(self.client.get(reverse("icarus_homepage_layout")).status_code, 200)

    def test_editing_pages_alone_does_not(self):
        group = Group.objects.create(name="Page editors")
        give(group, "wagtailadmin.access_admin")
        give_page(group, self.home, "add_page", "change_page", "publish_page")
        self.writer.groups.add(group)
        self.client.force_login(self.writer)
        self.assertEqual(self.client.get(reverse("icarus_homepage_layout")).status_code, 403)

    def test_existing_homepage_editors_get_the_ability(self):
        import importlib

        from django.apps import apps

        above = Group.objects.create(name="Whole tree")
        give_page(above, Page.get_first_root_node(), "change_page")
        on_home = Group.objects.create(name="Homepage")
        give_page(on_home, self.home, "change_page")
        below = Group.objects.create(name="Articles only")
        give_page(below, self.articles, "change_page")

        migration = importlib.import_module("access_control.migrations.0002_grant_arrange_homepage")
        migration.grant(apps, None)

        def has(group):
            return group.permissions.filter(codename="arrange_homepage").exists()

        self.assertTrue(has(above))
        self.assertTrue(has(on_home))
        self.assertFalse(has(below))


class AuditLogFilterTests(AccessFixture):
    def test_lists_everyone_who_can_sign_in_to_the_admin(self):
        from home.permissions import admin_users

        group = Group.objects.create(name="Proof readers")
        give(group, "wagtailadmin.access_admin")
        self.reader.groups.add(group)
        former = User.objects.create_user("+918811000009", "Former", is_active=False)
        former.groups.add(group)

        names = set(admin_users().values_list("name", flat=True))
        self.assertIn("Chitra Reader", names)   # through a group with any name
        self.assertIn("Anitha Chief", names)
        self.assertIn("Root", names)            # superuser
        self.assertNotIn("Babu Writer", names)  # staff, but can't sign in
        self.assertNotIn("Former", names)       # deactivated


class EnglishTranslationTests(TestCase):
    """
    Every Malayalam string on these screens has English in
    locale/en/LC_MESSAGES/django.po (the admin follows each person's
    language preference).
    """

    APP_DIR = __import__("pathlib").Path(__file__).resolve().parent
    PO_FILE = APP_DIR.parent / "locale" / "en" / "LC_MESSAGES" / "django.po"

    @classmethod
    def catalogue(cls):
        import ast
        import re

        entries, key, field = {}, None, None
        parts = {"msgid": [], "msgstr": []}

        def unquote(text):
            return ast.literal_eval(text)

        def flush():
            if parts["msgid"]:
                entries["".join(parts["msgid"])] = "".join(parts["msgstr"])
            parts["msgid"], parts["msgstr"] = [], []

        for line in cls.PO_FILE.read_text(encoding="utf-8").splitlines():
            match = re.match(r'^(msgid|msgstr) (".*")$', line)
            if match:
                if match.group(1) == "msgid":
                    flush()
                field = match.group(1)
                parts[field].append(unquote(match.group(2)))
            elif line.startswith('"') and field:
                parts[field].append(unquote(line))
            elif not line.strip():
                field = None
        flush()
        return entries

    @classmethod
    def strings_used(cls):
        import ast
        import re

        found = set()
        for path in cls.APP_DIR.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id in ("_", "gettext")
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                ):
                    found.add(node.args[0].value)
        for path in (cls.APP_DIR / "templates").rglob("*.html"):
            text = path.read_text(encoding="utf-8")
            found |= set(re.findall(r'{% trans "([^"]+)" %}', text))
            found |= set(re.findall(r"{% trans '([^']+)' %}", text))
            found |= set(re.findall(r'_\("([^"]+)"\)', text))
            for body in re.findall(r"{% blocktrans[^%]*%}(.*?){% endblocktrans %}", text, re.S):
                found.add(re.sub(r"{{ (\w+) }}", r"%(\1)s", " ".join(body.split())))
        return {s for s in found if re.search(r"[ഀ-ൿ]", s)}

    def test_every_malayalam_string_has_english(self):
        catalogue = self.catalogue()
        used = self.strings_used()
        self.assertGreater(len(used), 80)
        missing = sorted(s for s in used if not catalogue.get(s))
        self.assertEqual(missing, [])


class ConvertGroupAccessTests(AccessFixture):
    def run_command(self, *args):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("convert_group_access", *args, stdout=out)
        return out.getvalue()

    def test_dry_run_reports_and_saves_nothing(self):
        group = Group.objects.create(name="Old editors")
        give(group, "issue.add_topic")
        before = self.state(group).records()
        output = self.run_command("--group", "Old editors")
        self.assertIn("Old editors", output)
        self.assertIn("would change", output)
        self.assertEqual(self.state(group).records(), before)

    def test_apply(self):
        group = Group.objects.create(name="Old editors")
        give(group, "issue.add_topic")                 # ordinary, held in part
        give(group, "reader.change_readeruser")        # sensitive, held in part
        give(group, "contenttypes.add_contenttype")    # no ability uses it
        give_page(group, Page.get_first_root_node(), "change_page", "lock_page")
        give_page(group, self.articles, "publish_page")
        GroupCollectionPermission.objects.create(
            group=group, collection=self.root_collection, permission=perm("wagtailimages.add_image")
        )

        output = self.run_command("--apply", "--group", "Old editors")

        state = self.state(group)
        self.assertTrue(set(ability_perms("topics_volumes")) <= state.global_perms)
        self.assertFalse(set(ability_perms("reader_accounts")) & state.global_perms)
        self.assertIn("contenttypes.add_contenttype", state.global_perms)
        self.assertIn("no ability on the screen uses it", output)
        # Top-of-tree access moved to the homepage, raised to a level, lock completed.
        self.assertNotIn(Page.get_first_root_node().pk, state.page_perms)
        self.assertEqual(
            state.page_perms[self.home.pk],
            {"add_page", "change_page", "lock_page", "unlock_page"},
        )
        self.assertEqual(
            state.page_perms[self.articles.pk], {"add_page", "change_page", "publish_page"}
        )
        self.assertEqual(
            state.collection_perms[self.root_collection.pk],
            {"wagtailimages.add_image", "wagtailimages.choose_image"},
        )
        self.assertIn("Converted 1 group", output)

    def test_groups_that_already_fit_are_left_alone(self):
        group = Group.objects.create(name="Glossary desk")
        give(group, *ability_perms("glossary"))
        output = self.run_command("--apply", "--group", "Glossary desk")
        self.assertIn("No changes.", output)
        self.assertIn("Nothing to convert.", output)
