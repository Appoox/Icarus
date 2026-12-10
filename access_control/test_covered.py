"""
What one control already gives another shows there, greyed out, and is not
saved twice:

* a page section gets its site's "Whole site" level and extras;
* a collection gets what a collection above it holds;
* "Sign in to the admin" comes with anything else the group can do.

The browser side (group_editor.js) is checked by hand; these tests cover
what the server shows when the page opens and what it saves, including
when the page is sent without the script (greyed-out controls are then not
sent at all).
"""
from django.contrib.auth.models import Group
from django.urls import reverse
from wagtail.models import GroupCollectionPermission, Page

from access_control.abilities import FROM_WHOLE_SITE, INCLUDED_IN, PAGE_EXTRAS, PAGE_LEVELS
from access_control.tests import AccessFixture, give, give_page, perm, post_data

ACCESS_ADMIN = "wagtailadmin.access_admin"
LEVEL_LABELS = {key: label for key, label, _perms in PAGE_LEVELS}
LOCK_LABEL = PAGE_EXTRAS[0][1]


class CoveredFixture(AccessFixture):
    def setUp(self):
        super().setUp()
        self.group = Group.objects.create(name="Desk")

    def pg(self, page, suffix=""):
        return f"pg__{page.pk}{suffix}"

    def page_perms(self, page, group=None):
        return self.state(group or self.group).page_perms.get(page.pk, set())

    def post(self, data, group=None):
        group = group or self.group
        self.client.force_login(self.superuser)
        response = self.client.post(self.edit_url(group), {"name": group.name, **data})
        if response.status_code != 302:
            form = response.context.get("form") if response.context else None
            self.fail(f"not saved ({response.status_code}): {form.errors if form else response.content[:300]}")
        return response


class PageSectionTests(CoveredFixture):
    def test_section_shows_the_level_whole_site_gives(self):
        give_page(self.group, self.home, "add_page", "change_page")
        form = self.form_for(self.superuser, self.group)
        field = form.fields[self.pg(self.articles)]
        self.assertEqual(form.get_initial_for_field(field, self.pg(self.articles)), "edit")
        labels = dict(field.choices)
        self.assertEqual(str(labels["edit"]), str(FROM_WHOLE_SITE % {"level": LEVEL_LABELS["edit"]}))
        self.assertEqual(str(labels["publish"]), str(LEVEL_LABELS["publish"]))
        # Lower levels are there, greyed out.
        options = field.widget.option_attrs
        self.assertTrue(options["none"].get("disabled"))
        self.assertTrue(options["own"].get("disabled"))
        self.assertNotIn("disabled", options["edit"])
        self.assertNotIn("disabled", options["publish"])
        # The whole-site row itself is not "from" anything.
        whole = form.fields[self.pg(self.home)]
        self.assertEqual(str(dict(whole.choices)["edit"]), str(LEVEL_LABELS["edit"]))

    def test_section_shows_its_own_higher_level(self):
        give_page(self.group, self.home, "add_page", "change_page")
        give_page(self.group, self.articles, "add_page", "change_page", "publish_page")
        form = self.form_for(self.superuser, self.group)
        name = self.pg(self.articles)
        self.assertEqual(form.get_initial_for_field(form.fields[name], name), "publish")
        self.assertEqual(form.fields[name].widget.attrs["data-ac-own"], "publish")

    def test_section_level_whole_site_already_gives_is_dropped_on_save(self):
        give_page(self.group, self.home, "add_page", "change_page")
        give_page(self.group, self.issues, "add_page")  # "Write own drafts": covered
        give_page(self.group, self.articles, "add_page", "change_page", "publish_page")
        self.save_as(self.superuser, self.group)
        self.assertEqual(self.page_perms(self.issues), set())
        self.assertEqual(self.page_perms(self.articles), {"add_page", "change_page", "publish_page"})
        self.assertEqual(self.page_perms(self.home), {"add_page", "change_page"})

    def test_choosing_the_given_level_saves_nothing_of_its_own(self):
        form = self.form_for(self.superuser, self.group)
        self.post(post_data(form, **{self.pg(self.home): "edit", self.pg(self.articles): "edit"}))
        self.assertEqual(self.page_perms(self.articles), set())
        self.assertEqual(self.page_perms(self.home), {"add_page", "change_page"})

    def test_lowering_whole_site_without_the_script_keeps_each_sections_own_level(self):
        give_page(self.group, self.home, "add_page", "change_page")
        give_page(self.group, self.articles, "add_page", "change_page", "publish_page")
        form = self.form_for(self.superuser, self.group)
        # Only "Whole site" is changed; the sections are sent as shown.
        self.post(post_data(form, **{self.pg(self.home): "none"}))
        self.assertEqual(self.page_perms(self.home), set())
        self.assertEqual(self.page_perms(self.articles), {"add_page", "change_page", "publish_page"})
        # Issues showed "Edit all (from Whole site)" but had nothing of its own.
        self.assertEqual(self.page_perms(self.issues), set())

    def test_top_of_tree_permissions_count_as_whole_site(self):
        root = Page.get_first_root_node()
        give_page(self.group, root, "add_page", "change_page")
        give_page(self.group, self.issues, "add_page")
        form = self.form_for(self.superuser, self.group)
        name = self.pg(self.issues)
        self.assertEqual(form.get_initial_for_field(form.fields[name], name), "edit")
        self.save_as(self.superuser, self.group)
        self.assertEqual(self.page_perms(self.issues), set())

    def test_extra_whole_site_gives_shows_ticked_and_is_dropped_on_save(self):
        give_page(self.group, self.home, "add_page", "lock_page", "unlock_page")
        give_page(self.group, self.articles, "lock_page", "unlock_page")
        form = self.form_for(self.superuser, self.group)
        lock = self.pg(self.articles, "__lock")
        self.assertTrue(form.extra_info[lock]["given"])
        self.assertEqual(form.get_initial_for_field(form.fields[lock + "__given"], lock + "__given"), "1")
        self.save_as(self.superuser, self.group)
        self.assertEqual(self.page_perms(self.articles), set())
        self.assertEqual(self.page_perms(self.home), {"add_page", "lock_page", "unlock_page"})

    def test_unticking_whole_site_extra_without_the_script_keeps_the_sections_own(self):
        give_page(self.group, self.home, "add_page", "lock_page", "unlock_page")
        give_page(self.group, self.articles, "add_page", "change_page", "lock_page", "unlock_page")
        form = self.form_for(self.superuser, self.group)
        lock = self.pg(self.articles, "__lock")
        data = post_data(form, **{self.pg(self.home, "__lock"): None, lock: None})
        data[lock + "__given"] = "1"  # still greyed out when sent
        self.post(data)
        self.assertEqual(self.page_perms(self.home), {"add_page"})
        self.assertEqual(self.page_perms(self.articles), {"add_page", "change_page", "lock_page", "unlock_page"})

    def test_summary_lists_only_what_a_section_adds(self):
        give_page(self.group, self.home, "add_page", "change_page")
        give_page(self.group, self.issues, "add_page")
        give_page(self.group, self.articles, "add_page", "change_page", "publish_page")
        lines = [str(line) for line in self.form_for(self.superuser, self.group).summary]
        self.assertTrue(any(line.startswith("Articles:") for line in lines))
        self.assertFalse(any(line.startswith("Issues:") for line in lines))

    def test_a_manager_can_save_a_group_with_covered_settings(self):
        # Anitha (Chief Editor) may edit this group: she can do all it can.
        give(self.group, ACCESS_ADMIN)
        give_page(self.group, self.home, "add_page", "change_page")
        give_page(self.group, self.issues, "add_page")
        response = self.save_as(self.chief, self.group)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.page_perms(self.issues), set())


class CollectionTests(CoveredFixture):
    def setUp(self):
        super().setUp()
        self.photos = self.root_collection.add_child(name="Photos")
        self.photos_2026 = self.photos.add_child(name="Photos 2026")
        self.press = self.root_collection.add_child(name="Press kit")

    def give_collection(self, collection, key):
        GroupCollectionPermission.objects.create(
            group=self.group, collection=collection, permission=perm(key)
        )

    def collection_perms(self, collection):
        return self.state(self.group).collection_perms.get(collection.pk, set())

    def test_collection_inside_a_ticked_one_shows_included(self):
        self.give_collection(self.photos, "wagtailimages.choose_image")
        form = self.form_for(self.superuser, self.group)
        widget = form.fields["md__images__targets"].widget
        child = widget.option_attrs[str(self.photos_2026.pk)]
        self.assertTrue(child.get("checked") and child.get("disabled"))
        self.assertEqual(
            str(widget.option_data[str(self.photos_2026.pk)]["note"]),
            str(INCLUDED_IN % {"name": "Photos"}),
        )
        self.assertNotIn("disabled", widget.option_attrs[str(self.press.pk)])
        self.assertNotIn("disabled", widget.option_attrs[str(self.photos.pk)])
        self.assertEqual(widget.option_data[str(self.photos_2026.pk)]["depth"], 2)

    def test_collection_a_ticked_one_already_gives_is_dropped_on_save(self):
        self.give_collection(self.photos, "wagtailimages.choose_image")
        self.give_collection(self.photos_2026, "wagtailimages.choose_image")
        self.save_as(self.superuser, self.group)
        self.assertEqual(self.collection_perms(self.photos), {"wagtailimages.choose_image"})
        self.assertEqual(self.collection_perms(self.photos_2026), set())

    def test_a_collection_with_more_than_the_one_above_keeps_it(self):
        self.give_collection(self.photos, "wagtailimages.choose_image")
        for key in ("add_image", "change_image", "choose_image"):
            self.give_collection(self.photos_2026, f"wagtailimages.{key}")
        self.save_as(self.superuser, self.group)
        self.assertEqual(len(self.collection_perms(self.photos_2026)), 3)

    def test_unticking_the_parent_without_the_script_keeps_the_childs_own_tick(self):
        self.give_collection(self.photos, "wagtailimages.choose_image")
        self.give_collection(self.photos_2026, "wagtailimages.choose_image")
        form = self.form_for(self.superuser, self.group)
        data = post_data(form)
        # Photos unticked; Photos 2026 was greyed out, so it is not sent.
        data["md__images__targets"] = []
        data["md__images__targets__given"] = str(self.photos_2026.pk)
        self.post(data)
        self.assertEqual(self.collection_perms(self.photos), set())
        self.assertEqual(self.collection_perms(self.photos_2026), {"wagtailimages.choose_image"})

    def test_create_and_edit_collections_list_is_a_tree_too(self):
        for key in ("add_collection", "change_collection", "delete_collection"):
            self.give_collection(self.photos, f"wagtailcore.{key}")
        form = self.form_for(self.superuser, self.group)
        widget = form.fields["ab__collections__targets"].widget
        self.assertTrue(widget.option_attrs[str(self.photos_2026.pk)].get("disabled"))


class SignInTests(CoveredFixture):
    def test_sign_in_shows_needed_while_anything_else_is_on(self):
        give(self.group, "glossary.add_glossaryterm", "glossary.change_glossaryterm",
             "glossary.delete_glossaryterm")
        form = self.form_for(self.superuser, self.group)
        self.assertTrue(form.main_row.needed)
        self.assertEqual(form.get_initial_for_field(
            form.fields["ab__access_admin__needed"], "ab__access_admin__needed"), "1")
        self.assertFalse(self.form_for(self.superuser, Group.objects.create(name="Empty")).main_row.needed)

    def test_sign_in_is_saved_with_anything_else(self):
        give(self.group, "glossary.add_glossaryterm", "glossary.change_glossaryterm",
             "glossary.delete_glossaryterm")
        self.save_as(self.superuser, self.group)
        self.assertIn(ACCESS_ADMIN, self.state(self.group).global_perms)

    def test_read_the_full_archive_also_needs_sign_in(self):
        give(self.group, "access_control.read_full_archive")
        self.assertTrue(self.form_for(self.superuser, self.group).main_row.needed)
        self.save_as(self.superuser, self.group)
        self.assertIn(ACCESS_ADMIN, self.state(self.group).global_perms)

    def test_a_page_level_alone_needs_sign_in(self):
        form = self.form_for(self.superuser, self.group)
        self.post(post_data(form, **{self.pg(self.issues): "own"}))
        self.assertIn(ACCESS_ADMIN, self.state(self.group).global_perms)

    def test_permissions_that_grant_nothing_do_not_need_sign_in(self):
        give(self.group, "wagtailcore.add_page")  # never consulted by Wagtail
        self.assertFalse(self.form_for(self.superuser, self.group).main_row.needed)

    def test_sign_in_goes_back_to_its_own_setting_when_nothing_else_is_left(self):
        glossary = ("glossary.add_glossaryterm", "glossary.change_glossaryterm",
                    "glossary.delete_glossaryterm")
        give(self.group, *glossary)  # no Sign in of its own
        form = self.form_for(self.superuser, self.group)
        data = post_data(form, ab__glossary=None, ab__access_admin=None)
        data["ab__access_admin__needed"] = "1"  # greyed out when sent
        self.post(data)
        self.assertEqual(self.state(self.group).global_perms, set())

        other = Group.objects.create(name="Other")
        give(other, ACCESS_ADMIN, *glossary)
        form = self.form_for(self.superuser, other)
        data = post_data(form, ab__glossary=None, ab__access_admin=None)
        data["ab__access_admin__needed"] = "1"
        self.post(data, group=other)
        self.assertEqual(self.state(other).global_perms, {ACCESS_ADMIN})

    def test_unticking_sign_in_with_other_things_on_still_saves_it(self):
        give(self.group, ACCESS_ADMIN, "glossary.add_glossaryterm",
             "glossary.change_glossaryterm", "glossary.delete_glossaryterm")
        form = self.form_for(self.superuser, self.group)
        data = post_data(form, ab__access_admin=None)
        data["ab__access_admin__needed"] = ""  # as if the script had freed it
        self.post(data)
        self.assertIn(ACCESS_ADMIN, self.state(self.group).global_perms)


class ScreenTests(CoveredFixture):
    def test_editor_page_carries_what_the_script_needs(self):
        give_page(self.group, self.home, "add_page", "change_page", "lock_page", "unlock_page")
        self.root_collection.add_child(name="Photos").add_child(name="Photos 2026")
        self.client.force_login(self.superuser)
        html = self.client.get(self.edit_url(self.group)).content.decode()
        self.assertIn(f'data-ac-inherits="id_{self.pg(self.home)}"', html)
        self.assertIn(f'data-ac-inherits-extra="id_{self.pg(self.home)}__lock"', html)
        self.assertIn("data-ac-main", html)
        self.assertIn("data-ac-tree", html)
        self.assertIn("group_editor.js", html)

    def test_overview_shows_given_levels_lighter(self):
        give(self.group, ACCESS_ADMIN)
        give_page(self.group, self.home, "add_page", "change_page")
        give_page(self.group, self.articles, "add_page", "change_page", "publish_page")
        self.client.force_login(self.superuser)
        html = self.client.get(reverse("access_control_overview")).content.decode()
        given = str(FROM_WHOLE_SITE % {"level": LEVEL_LABELS["edit"]})
        self.assertIn(f'<span class="ac-given-cell">{given}</span>', html)
        self.assertIn(str(LEVEL_LABELS["publish"]), html)
