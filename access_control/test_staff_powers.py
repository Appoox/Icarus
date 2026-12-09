"""
What staff status used to give, now given by abilities in Settings -> Groups.

Each power is checked three ways: staff status alone no longer gives it, the
matching ability does (through a group), and superusers keep it.
"""
import importlib
import os
from datetime import date
from unittest import mock

from asgiref.testing import ApplicationCommunicator
from django.apps import apps as global_apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Group, Permission
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from wagtail.models import Page

User = get_user_model()

BROWSER = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def perm(key):
    app_label, codename = key.split(".")
    return Permission.objects.get(content_type__app_label=app_label, codename=codename)


class PeopleMixin:
    """A reader, someone with staff status only, an ability holder and a superuser."""

    counter = 0

    def person(self, name, **extra):
        PeopleMixin.counter += 1
        return User.objects.create_user(
            phone_number="+9177001%05d" % PeopleMixin.counter, name=name, password="x", **extra
        )

    def holder(self, name, *permissions):
        """Someone given `permissions` through a group, as Settings -> Groups does."""
        group = Group.objects.create(name="%s group %d" % (name, PeopleMixin.counter))
        group.permissions.add(*[perm(key) for key in permissions])
        user = self.person(name)
        user.groups.add(group)
        return user

    def make_people(self, *permissions):
        self.reader = self.person("Reader")
        self.staff_only = self.person("Staff only", is_staff=True)
        self.able = self.holder("Able", *permissions)
        self.superuser = User.objects.create_superuser(
            phone_number="+9177009%05d" % PeopleMixin.counter, name="Root", password="x"
        )


# ── Reading the full archive ─────────────────────────────────────────────

class ArchiveTests(PeopleMixin, TestCase):
    def setUp(self):
        self.make_people("access_control.read_full_archive")

    def test_who_reads_the_archive(self):
        from Icarus.access import may_read_archive

        self.assertFalse(may_read_archive(AnonymousUser()))
        self.assertFalse(may_read_archive(self.reader))
        self.assertFalse(may_read_archive(self.staff_only))
        self.assertTrue(may_read_archive(self.able))
        self.assertTrue(may_read_archive(self.superuser))

    def test_the_ability_is_listed_on_the_group_screen(self):
        from access_control.abilities import ABILITIES_BY_KEY

        ability = ABILITIES_BY_KEY["read_full_archive"]
        self.assertEqual(ability.permissions, ("access_control.read_full_archive",))
        self.assertEqual(ability.section, "content")


class PaywallTests(PeopleMixin, TestCase):
    """The paywall and the PDF button on an article page."""

    def setUp(self):
        from home.test_theme import SiteTreeMixin

        tree = SiteTreeMixin()
        tree.build_site()
        self.article = tree.feature
        self.make_people("access_control.read_full_archive")

    @override_settings(FREE_ARTICLE_LIMIT=0)
    def test_paywall(self):
        for user, paywalled in (
            (self.reader, True),
            (self.staff_only, True),
            (self.able, False),
            (self.superuser, False),
        ):
            with self.subTest(user=user.name):
                self.client.force_login(user)
                content = self.client.get(self.article.url).content.decode()
                # The last paragraph is only there in the full article.
                self.assertEqual("അവസാന ഖണ്ഡിക." not in content, paywalled)
                self.assertEqual('<div class="paywall-wrapper">' in content, paywalled)
                self.assertEqual("article-pdf-download-btn" in content, not paywalled)

    def test_article_pdf(self):
        for user, status in (
            (self.reader, 403), (self.staff_only, 403), (self.able, 200), (self.superuser, 200),
        ):
            with self.subTest(user=user.name):
                self.client.force_login(user)
                response = self.client.get(self.article.url + "pdf/")
                if status == 403:
                    self.assertIn(response.status_code, (302, 403))
                else:
                    self.assertEqual(response.status_code, 200)


# ── Analytics and trial mode: "Sign in to the admin" ─────────────────────

class AnalyticsTests(PeopleMixin, TestCase):
    def setUp(self):
        self.make_people("wagtailadmin.access_admin")
        self.factory = RequestFactory()

    def visit(self, user):
        request = self.factory.get("/", HTTP_USER_AGENT=BROWSER, REMOTE_ADDR="127.0.0.1")
        request.user = user
        return request

    def test_who_is_counted(self):
        from home.hit_filters import is_countable_human

        with mock.patch("home.geoip_utils.is_datacenter_ip", return_value=False):
            self.assertTrue(is_countable_human(self.visit(AnonymousUser())))
            self.assertTrue(is_countable_human(self.visit(self.reader)))
            self.assertTrue(is_countable_human(self.visit(self.staff_only)))
            self.assertFalse(is_countable_human(self.visit(self.able)))
            self.assertFalse(is_countable_human(self.visit(self.superuser)))

    def test_read_fully_count(self):
        from articles.models import Article
        from home.models import HomePage

        root = Page.get_first_root_node()
        home = root.add_child(instance=HomePage(title="Home", slug="home-staff-powers"))
        article = home.add_child(instance=Article(title="A", slug="a", date=date(2026, 1, 1)))
        url = reverse("track_read_fully")
        for user, counted in (
            (self.staff_only, True), (self.able, False), (self.superuser, False),
        ):
            with self.subTest(user=user.name):
                before = Article.objects.get(pk=article.pk).read_fully_count
                self.client.force_login(user)
                response = self.client.post(url, {"article_id": article.pk})
                self.assertEqual(response.json()["status"], "success" if counted else "ignored")
                after = Article.objects.get(pk=article.pk).read_fully_count
                self.assertEqual(after - before, 1 if counted else 0)

    def test_trial_mode_editors(self):
        from home.trial import is_editor

        self.assertFalse(is_editor(self.reader))
        self.assertFalse(is_editor(self.staff_only))
        self.assertTrue(is_editor(self.able))
        self.assertTrue(is_editor(self.superuser))


# ── Comments: "Moderate comments" ────────────────────────────────────────

class CommentTests(PeopleMixin, TestCase):
    def setUp(self):
        from kalapila.tests import CommentSystemTests

        # Pages, a site, readers and two superusers (staff_2 muted).
        CommentSystemTests.setUp(self)
        self.make_people(*[
            "wagtailadmin.access_admin",
            "kalapila.add_comment", "kalapila.change_comment",
            "kalapila.delete_comment", "kalapila.view_comment",
        ])
        self.moderator = self.able

    def test_who_gets_comment_alerts(self):
        from kalapila.models import CommentNotificationPreference
        from kalapila.views import _notification_recipients

        recipients = set(_notification_recipients())
        self.assertIn(self.moderator, recipients)
        self.assertIn(self.superuser, recipients)
        self.assertIn(self.staff_1, recipients)          # superuser
        self.assertNotIn(self.staff_2, recipients)       # superuser who muted them
        self.assertNotIn(self.staff_only, recipients)
        self.assertNotIn(self.reader, recipients)

        CommentNotificationPreference.objects.create(user=self.moderator, receive_notifications=False)
        self.assertNotIn(self.moderator, set(_notification_recipients()))

    def test_alert_endpoints(self):
        from kalapila.models import Comment, DashboardNotification

        comment = Comment.objects.create(page=self.article_page, user=self.reader, body="Hi")
        list_url = reverse("kalapila:admin_notifications")
        for user, allowed in ((self.staff_only, False), (self.moderator, True), (self.superuser, True)):
            with self.subTest(user=user.name):
                note = DashboardNotification.objects.create(user=user, comment=comment, message="m")
                self.client.force_login(user)
                self.assertEqual(self.client.get(list_url).status_code, 200 if allowed else 403)
                read_url = reverse("kalapila:mark_notification_read", args=[note.pk])
                self.assertEqual(self.client.post(read_url).status_code, 200 if allowed else 403)
                note.refresh_from_db()
                self.assertEqual(note.is_read, allowed)

    def test_mute_button(self):
        from kalapila.models import CommentNotificationPreference

        url = reverse("toggle_comment_notifications")
        self.client.force_login(self.staff_only)
        self.client.post(url)
        self.assertFalse(CommentNotificationPreference.objects.filter(user=self.staff_only).exists())

        self.client.force_login(self.moderator)
        self.assertEqual(self.client.post(url).status_code, 302)
        self.assertFalse(CommentNotificationPreference.objects.get(user=self.moderator).receive_notifications)

        listing = self.client.get(reverse("wagtailsnippets_kalapila_comment:list"))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "Unmute Email Notifications")

    def test_deleting_someone_elses_comment(self):
        from kalapila.models import Comment

        for user, allowed in ((self.staff_only, False), (self.moderator, True), (self.superuser, True)):
            with self.subTest(user=user.name):
                comment = Comment.objects.create(page=self.article_page, user=self.reader, body="Hi")
                self.client.force_login(user)
                response = self.client.post(reverse("kalapila:delete_comment", args=[comment.pk]))
                self.assertEqual(response.status_code, 200 if allowed else 403)
                comment.refresh_from_db()
                self.assertEqual(comment.is_removed, allowed)

    def test_authors_can_still_delete_their_own(self):
        from kalapila.models import Comment

        comment = Comment.objects.create(page=self.article_page, user=self.reader, body="Mine")
        self.client.force_login(self.reader)
        self.assertEqual(
            self.client.post(reverse("kalapila:delete_comment", args=[comment.pk])).status_code, 200,
        )

    def test_delete_button_on_the_article_page(self):
        from kalapila.models import Comment

        Comment.objects.create(page=self.article_page, user=self.reader, body="Hi")
        for user, shown in ((self.staff_only, False), (self.moderator, True), (self.superuser, True)):
            with self.subTest(user=user.name):
                self.client.force_login(user)
                content = self.client.get(self.article_page.url).content.decode()
                self.assertIn('id="comments-wrapper"', content)
                self.assertEqual("delete-comment-btn" in content, shown)
                self.assertIn('data-can-delete-any="%s"' % ("true" if shown else "false"), content)
                self.assertNotIn("data-is-staff", content)


# ── Postbox: "Postbox" ───────────────────────────────────────────────────

class PostboxTests(PeopleMixin, TestCase):
    def setUp(self):
        self.make_people(
            "wagtailadmin.access_admin",
            "postbox.add_postbox", "postbox.change_postbox",
            "postbox.delete_postbox", "postbox.view_postbox",
        )
        self.handler = self.able

    def test_who_gets_postbox_alerts(self):
        from postbox.models import Postbox, PostboxNotification, PostboxNotificationPreference
        from postbox.views import _notify_staff

        PostboxNotificationPreference.objects.create(user=self.superuser, receive_notifications=False)
        entry = Postbox.objects.create(feedback_type="bug", feedback="Broken", user=self.reader)
        layer = mock.MagicMock()
        layer.group_send = mock.AsyncMock()
        with mock.patch("postbox.views.get_channel_layer", return_value=layer):
            _notify_staff(entry)
        notified = set(PostboxNotification.objects.values_list("user", flat=True))
        self.assertEqual(notified, {self.handler.pk})

    def test_alert_endpoints(self):
        from postbox.models import Postbox, PostboxNotification

        entry = Postbox.objects.create(feedback_type="bug", feedback="Broken", user=self.reader)
        for user, allowed in ((self.staff_only, False), (self.handler, True), (self.superuser, True)):
            with self.subTest(user=user.name):
                note = PostboxNotification.objects.create(user=user, postbox=entry, feedback="m")
                self.client.force_login(user)
                listing = self.client.get(reverse("postbox:admin_notifications"))
                self.assertEqual(listing.status_code, 200 if allowed else 403)
                read = self.client.post(reverse("postbox:mark_notification_read", args=[note.pk]))
                self.assertEqual(read.status_code, 200 if allowed else 403)
                note.refresh_from_db()
                self.assertEqual(note.is_read, allowed)

    def test_mute_button(self):
        from postbox.models import PostboxNotificationPreference

        url = reverse("toggle_postbox_notifications")
        self.client.force_login(self.staff_only)
        self.client.post(url)
        self.assertFalse(PostboxNotificationPreference.objects.filter(user=self.staff_only).exists())

        self.client.force_login(self.handler)
        self.client.post(url)
        self.assertFalse(PostboxNotificationPreference.objects.get(user=self.handler).receive_notifications)

    def test_postbox_images(self):
        from postbox.models import Postbox

        folder = os.path.join(settings.MEDIA_ROOT, "postbox_images")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "shot.jpg"), "wb") as f:
            f.write(b"jpg")
        owner = self.person("Owner")
        Postbox.objects.create(
            feedback_type="bug", feedback="See image", user=owner, image="postbox_images/shot.jpg",
        )
        for user, status in (
            (self.reader, 403), (self.staff_only, 403),
            (owner, 200), (self.handler, 200), (self.superuser, 200),
        ):
            with self.subTest(user=user.name):
                self.client.force_login(user)
                response = self.client.get(
                    reverse("postbox_authz"), HTTP_X_FORWARDED_URI="/media/postbox_images/shot.jpg",
                )
                self.assertEqual(response.status_code, status)


# ── The live alert connections ───────────────────────────────────────────

class AlertConnectionTests(PeopleMixin, TestCase):
    """
    The websocket consumers check the ability before joining.  Channels closes
    "old" database connections around each message, which would end the
    test's transaction, so that step is skipped here.
    """

    def setUp(self):
        self.make_people("kalapila.change_comment", "postbox.change_postbox")

    async def connects(self, consumer, path, user):
        # channels.testing needs daphne, which the project doesn't install,
        # so this speaks the websocket messages to the consumer directly.
        scope = {
            "type": "websocket", "path": path, "headers": [], "query_string": b"",
            "subprotocols": [], "user": user,
        }
        communicator = ApplicationCommunicator(consumer.as_asgi(), scope)
        await communicator.send_input({"type": "websocket.connect"})
        reply = await communicator.receive_output(timeout=5)
        if reply["type"] == "websocket.accept":
            await communicator.send_input({"type": "websocket.disconnect", "code": 1000})
        await communicator.wait(timeout=5)
        return reply["type"] == "websocket.accept"

    async def test_comment_alerts(self):
        from kalapila.consumers import AdminNotificationConsumer

        path = "/ws/kalapila/admin/notifications/"
        with mock.patch("channels.db.close_old_connections", lambda: None):
            self.assertFalse(await self.connects(AdminNotificationConsumer, path, AnonymousUser()))
            self.assertFalse(await self.connects(AdminNotificationConsumer, path, self.staff_only))
            self.assertTrue(await self.connects(AdminNotificationConsumer, path, self.able))
            self.assertTrue(await self.connects(AdminNotificationConsumer, path, self.superuser))

    async def test_postbox_alerts(self):
        from postbox.consumers import PostboxAdminNotificationConsumer

        path = "/ws/postbox/admin/notifications/"
        with mock.patch("channels.db.close_old_connections", lambda: None):
            self.assertFalse(await self.connects(PostboxAdminNotificationConsumer, path, AnonymousUser()))
            self.assertFalse(await self.connects(PostboxAdminNotificationConsumer, path, self.staff_only))
            self.assertTrue(await self.connects(PostboxAdminNotificationConsumer, path, self.able))
            self.assertTrue(await self.connects(PostboxAdminNotificationConsumer, path, self.superuser))


# ── access_control migration 0004 ────────────────────────────────────────

class GrantMigrationTests(PeopleMixin, TestCase):
    """
    Runs the migration's grant step again on a prepared database: the board's
    role groups (made and filled where missing), and staff appointed by hand.
    """

    ROLE_GROUPS = ("Editor", "Associate Editor", "Managing Editor", "Board Member")

    def setUp(self):
        from literati.models import AuthorIndexPage, EditorialBoard, EditorialBoardMember, Literati

        self.migration = importlib.import_module(
            "access_control.migrations.0004_grant_read_full_archive"
        )
        self.permission = perm("access_control.read_full_archive")

        root = Page.get_first_root_node()
        authors = root.add_child(instance=AuthorIndexPage(title="Authors", slug="authors-grant"))

        def board_member(name, phone, role, board):
            # Saving an author page makes (or links) their reader account.
            slug = name.lower().replace(" ", "-")
            literati = Literati(title=name, slug=slug, phone_number=phone, email=slug + "@example.com")
            authors.add_child(instance=literati)
            EditorialBoardMember.objects.create(board=board, editor=literati, role=role)
            return User.objects.get(pk=literati.reader_user_id)

        # Start as a site that never made the role groups.
        Group.objects.filter(name__in=self.ROLE_GROUPS).delete()

        current = EditorialBoard.objects.create(name="Board 2026", is_current=True)
        past = EditorialBoard.objects.create(name="Board 2020", is_current=False)
        self.editor = board_member("Board Editor", "+917700300001", "editor", current)
        self.associate = board_member("Board Associate", "+917700300002", "associate", current)
        self.member = board_member("Board Member", "+917700300003", "board", current)
        self.former = board_member("Former Member", "+917700300004", "board", past)

        # The board sync ran as the members were saved: they are board staff.

        # Except "Editor", which an admin made by hand after that (the sync
        # would take the outsider out the next time it runs).
        self.outsider = self.person("Outsider")
        Group.objects.create(name="Editor").user_set.add(self.outsider)
        self.hand_staff = self.person("Hand staff", is_staff=True)
        self.superuser = User.objects.create_superuser(
            phone_number="+917700300009", name="Root", password="x"
        )
        self.permission.user_set.clear()
        self.permission.group_set.clear()

    def run_grant(self):
        self.migration.grant(global_apps, None)

    def direct(self, user):
        return user.user_permissions.filter(pk=self.permission.pk).exists()

    def test_board_members_were_staff_before(self):
        self.assertTrue(self.editor.is_staff)
        self.assertTrue(self.editor.staff_granted_by_board)

    def test_role_groups(self):
        self.run_grant()
        for name in self.ROLE_GROUPS:
            with self.subTest(group=name):
                group = Group.objects.get(name=name)
                self.assertTrue(group.permissions.filter(pk=self.permission.pk).exists())
        # Missing groups are made and filled from the current board.
        self.assertEqual(set(Group.objects.get(name="Associate Editor").user_set.all()), {self.associate})
        self.assertEqual(set(Group.objects.get(name="Board Member").user_set.all()), {self.member})
        self.assertFalse(Group.objects.get(name="Managing Editor").user_set.exists())
        # A group that already existed keeps its members as they were.
        self.assertEqual(set(Group.objects.get(name="Editor").user_set.all()), {self.outsider})

    def test_hand_appointed_staff_get_it_directly(self):
        self.run_grant()
        self.assertTrue(self.direct(self.hand_staff))
        self.assertFalse(self.direct(self.editor))       # through the role group instead
        self.assertFalse(self.direct(self.superuser))    # reads everything anyway
        self.assertFalse(self.direct(self.outsider))

    def test_everyone_who_read_the_archive_still_does(self):
        from Icarus.access import may_read_archive
        from literati.models import sync_editorial_staff

        self.run_grant()
        sync_editorial_staff()  # puts the editor into the "Editor" group
        for user in (self.editor, self.associate, self.member, self.hand_staff, self.superuser):
            with self.subTest(user=user.name):
                fresh = User.objects.get(pk=user.pk)
                self.assertTrue(may_read_archive(fresh))
        self.assertFalse(may_read_archive(User.objects.get(pk=self.former.pk)))
        # The sync owns these groups: the outsider is taken out of "Editor".
        self.assertFalse(User.objects.get(pk=self.outsider.pk).groups.filter(name="Editor").exists())

    def test_running_twice_changes_nothing(self):
        self.run_grant()
        groups = {name: set(Group.objects.get(name=name).user_set.all()) for name in self.ROLE_GROUPS}
        self.run_grant()
        for name in self.ROLE_GROUPS:
            self.assertEqual(set(Group.objects.get(name=name).user_set.all()), groups[name])
        self.assertEqual(Group.objects.filter(name__in=self.ROLE_GROUPS).count(), 4)
