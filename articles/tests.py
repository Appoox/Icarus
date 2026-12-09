from datetime import date
from unittest.mock import patch

from django.test import TestCase, RequestFactory, override_settings
from django.contrib.auth import get_user_model
from django.http import HttpResponseRedirect
from wagtail.models import Page, Site
from wagtail.test.utils import WagtailPageTestCase

from articles.models import Article, ArticleIndexPage, ArticleForm
from articles import crawler_utils
from issue.models import Issue, IssueIndexPage, Volume
from home.models import HomePage

User = get_user_model()
from django.contrib.auth.models import AnonymousUser, Permission

class MockSession(dict):
    session_key = "test_session_key"


class ArticleModelAndPaywallTests(WagtailPageTestCase):
    """
    Unit and integration tests for Article models, properties, and paywall context logic.
    """

    def setUp(self):
        super().setUp()
        self.factory = RequestFactory()

        # Clean up existing pages/sites correctly via instance-level deletes to prevent treebeard corruption
        Site.objects.all().delete()
        for p in Page.objects.filter(slug__in=['home', 'articles', 'issues', 'authors']):
            try:
                p.delete()
            except Exception:
                pass

        # Fetch fresh root node AFTER deletions so Treebeard's parent metadata (numchild, path) is fresh
        self.root = Page.get_first_root_node()

        # Ensure a default site is set up
        self.site = Site.objects.filter(is_default_site=True).first()
        if not self.site:
            self.site = Site.objects.create(
                hostname="testserver",
                root_page=self.root,
                is_default_site=True
            )

        # Create HomePage cleanly
        self.home = HomePage(title="Home", slug="home")
        self.root.add_child(instance=self.home)

        # Create ArticleIndexPage
        self.article_index = ArticleIndexPage(title="Articles", slug="articles")
        self.home.add_child(instance=self.article_index)

        # Create IssueIndexPage and Volume for ForeignKey setups
        self.issue_index = IssueIndexPage(title="Issues", slug="issues")
        self.home.add_child(instance=self.issue_index)

        self.volume = Volume.objects.create(
            number=1,
            year_start=2026
        )

        self.issue = Issue(
            title="January 2026",
            slug="jan-2026",
            volume=self.volume,
            issue_number=1,
            date_of_publishing=date(2026, 1, 1)
        )
        self.issue_index.add_child(instance=self.issue)


        # Create Article
        self.article = Article(
            title="Test Article",
            slug="test-article",
            date=date(2026, 1, 1),
            main_issue=self.issue,
            cover_image_aspect="2x1",
            body=[
                ('paragraph', '<p>First block of text</p>'),
                ('paragraph', '<p>Second block of text</p>'),
                ('paragraph', '<p>Third block of text</p>'),
            ]
        )
        self.article_index.add_child(instance=self.article)

        # Ensure correct class definitions
        self.article = Article.objects.get(pk=self.article.pk)

    def test_article_parent_page_types(self):
        """Verify that Articles can only be created under ArticleIndexPage."""
        self.assertAllowedParentPageTypes(Article, {ArticleIndexPage})

    def test_article_subpage_types(self):
        """Verify that Articles do not allow subpages."""
        self.assertAllowedSubpageTypes(Article, {})

    def test_article_index_page_subpage_types(self):
        """Verify that ArticleIndexPage only allows Articles as subpages."""
        self.assertAllowedSubpageTypes(ArticleIndexPage, {Article})

    def test_cover_fill_spec(self):
        """Test that cover_fill_spec helper property translates aspect ratio choices correctly."""
        self.article.cover_image_aspect = "3x1"
        self.assertEqual(self.article.cover_fill_spec, "fill-1200x400")

        self.article.cover_image_aspect = "1x1"
        self.assertEqual(self.article.cover_fill_spec, "fill-1200x1200")

        # Default fallback test
        self.article.cover_image_aspect = "invalid"
        self.assertEqual(self.article.cover_fill_spec, "fill-1200x600")

    def test_excerpt(self):
        """Test excerpt helper property extracts first paragraph block."""
        self.assertEqual(str(self.article.excerpt), "<p>First block of text</p>")

        # Test empty body
        empty_article = Article(title="Empty", slug="empty", date=date(2026, 1, 1))
        self.assertEqual(empty_article.excerpt, "")

    def test_article_index_page_context(self):
        """Test ArticleIndexPage.get_context fetches live child articles."""
        request = self.factory.get("/articles/")
        context = self.article_index.get_context(request)
        self.assertIn("articles", context)
        self.assertEqual(len(context["articles"]), 1)
        self.assertEqual(context["articles"][0].id, self.article.id)

    def test_paywall_logic_superuser_exemption(self):
        """Superusers and staff must be exempted from the paywall."""
        admin_user = User.objects.create_superuser(
            phone_number="+919999999999",
            name="Admin User",
            password="adminpassword"
        )
        request = self.factory.get(self.article.url)
        request.user = admin_user
        request.session = MockSession()
        
        context = self.article.get_context(request)
        self.assertFalse(context["show_paywall"])

    def test_paywall_logic_subscribed_reader(self):
        """Subscribed users are exempted; history is recorded only with consent."""
        subscribed_user = User.objects.create_user(
            phone_number="+918888888888",
            name="Subscribed User",
            password="password123"
        )
        # Activate subscription
        subscribed_user.subscription_plan = "1_month"
        from django.utils import timezone
        subscribed_user.subscription_start = timezone.now()
        subscribed_user.subscription_end = timezone.now() + timezone.timedelta(days=30)
        subscribed_user.save()

        request = self.factory.get(self.article.url)
        request.user = subscribed_user
        request.session = MockSession()

        context = self.article.get_context(request)
        self.assertFalse(context["show_paywall"])
        # No read-history consent → nothing recorded (it used to be, regardless).
        self.assertFalse(subscribed_user.read_articles.exists())

        subscribed_user.read_history_consent_at = timezone.now()
        subscribed_user.save()
        self.article.get_context(request)
        self.assertTrue(subscribed_user.read_articles.filter(pk=self.article.pk).exists())

    def test_paywall_logic_unsubscribed_reader_under_limit(self):
        """Unsubscribed readers are allowed to read free articles up to the limit."""
        unsubscribed_user = User.objects.create_user(
            phone_number="+917777777777",
            name="Unsubscribed User",
            password="password123"
        )
        
        request = self.factory.get(self.article.url)
        request.user = unsubscribed_user
        request.session = MockSession()

        context = self.article.get_context(request)
        self.assertFalse(context["show_paywall"])
        # Counted on the meter; not in the history (no consent given).
        self.assertTrue(unsubscribed_user.metered_articles.filter(pk=self.article.pk).exists())
        self.assertFalse(unsubscribed_user.read_articles.exists())

    def test_paywall_logic_unsubscribed_reader_over_limit(self):
        """Unsubscribed readers over the FREE_ARTICLE_LIMIT are gated by a paywall."""
        unsubscribed_user = User.objects.create_user(
            phone_number="+916666666666",
            name="Gated User",
            password="password123"
        )

        # Create dummy articles to exceed the limit
        for i in range(5):
            art = Article(
                title=f"Dummy {i}",
                slug=f"dummy-{i}",
                date=date(2026, 1, 1)
            )
            self.article_index.add_child(instance=art)
            unsubscribed_user.metered_articles.add(art)

        request = self.factory.get(self.article.url)
        request.user = unsubscribed_user
        request.session = MockSession()

        context = self.article.get_context(request)
        self.assertTrue(context["show_paywall"])
        self.assertIn("truncated_body", context)
        self.assertEqual(len(context["truncated_body"]), 2)  # Limited to first two blocks

    def test_paywall_logic_anonymous_user_limits(self):
        """Anonymous readers are tracked via session and paywalled after the limit."""
        request = self.factory.get(self.article.url)
        # Mock session dictionary
        request.session = MockSession()
        request.user = AnonymousUser()

        # First read
        context = self.article.get_context(request)
        self.assertFalse(context["show_paywall"])
        self.assertIn(self.article.pk, request.session["free_reads"])

        # Exceed limit in session
        request.session["free_reads"] = [101, 102, 103]  # already read 3 articles
        context = self.article.get_context(request)
        self.assertTrue(context["show_paywall"])

    # ── Verified-crawler flexible sampling ─────────────────────────────
    def _crawler_request(self, ua="Googlebot/2.1 (+http://www.google.com/bot.html)", ip="66.249.66.1"):
        request = self.factory.get(self.article.url, HTTP_USER_AGENT=ua)
        request.META["HTTP_X_REAL_IP"] = ip
        request.user = AnonymousUser()
        request.session = MockSession()
        return request

    @override_settings(FREE_ARTICLE_LIMIT=0)
    @patch("articles.crawler_utils.is_verified_crawler", return_value=True)
    def test_verified_crawler_gets_full_body_at_zero_free(self, _mock):
        """A verified crawler bypasses the paywall even at 0 free articles,
        without consuming a metered read or writing the session (no Set-Cookie)."""
        request = self._crawler_request()
        context = self.article.get_context(request)
        self.assertFalse(context["show_paywall"])
        self.assertTrue(context["crawler_full_access"])
        self.assertNotIn("free_reads", request.session)

    @override_settings(FREE_ARTICLE_LIMIT=0)
    @patch("articles.crawler_utils.is_verified_crawler", return_value=False)
    def test_unverified_anonymous_is_paywalled_at_zero_free(self, _mock):
        """An ordinary (unverified) anonymous visitor is paywalled at 0 free."""
        request = self._crawler_request(ua="Mozilla/5.0")
        context = self.article.get_context(request)
        self.assertTrue(context["show_paywall"])
        self.assertFalse(context["crawler_full_access"])

    def test_is_verified_crawler_true_for_genuine_googlebot(self):
        """UA token + PTR ending in .googlebot.com + forward-confirm → verified."""
        crawler_utils._verify_cache.clear()
        request = self._crawler_request(ip="66.249.66.1")
        with patch("articles.crawler_utils.socket.gethostbyaddr",
                   return_value=("crawl-66-249-66-1.googlebot.com", [], ["66.249.66.1"])), \
             patch("articles.crawler_utils.socket.getaddrinfo",
                   return_value=[(2, 1, 6, "", ("66.249.66.1", 0))]):
            self.assertTrue(crawler_utils.is_verified_crawler(request))

    def test_is_verified_crawler_false_for_spoofed_ip(self):
        """Crawler UA from an IP whose PTR is not a Google host → rejected."""
        crawler_utils._verify_cache.clear()
        request = self._crawler_request(ip="1.2.3.4")
        with patch("articles.crawler_utils.socket.gethostbyaddr",
                   return_value=("host.evil.example.com", [], ["1.2.3.4"])):
            self.assertFalse(crawler_utils.is_verified_crawler(request))

    def test_is_verified_crawler_false_when_forward_lookup_mismatches(self):
        """PTR looks like a Bing host but forward DNS resolves elsewhere → rejected."""
        crawler_utils._verify_cache.clear()
        request = self._crawler_request(ua="bingbot/2.0", ip="5.6.7.8")
        with patch("articles.crawler_utils.socket.gethostbyaddr",
                   return_value=("foo.search.msn.com", [], ["5.6.7.8"])), \
             patch("articles.crawler_utils.socket.getaddrinfo",
                   return_value=[(2, 1, 6, "", ("9.9.9.9", 0))]):
            self.assertFalse(crawler_utils.is_verified_crawler(request))

    def test_is_verified_crawler_skips_dns_for_normal_ua(self):
        """A non-crawler User-Agent never triggers a DNS lookup."""
        crawler_utils._verify_cache.clear()
        request = self._crawler_request(ua="Mozilla/5.0", ip="10.0.0.1")
        with patch("articles.crawler_utils.socket.gethostbyaddr") as mock_ptr:
            self.assertFalse(crawler_utils.is_verified_crawler(request))
            mock_ptr.assert_not_called()


class ArticleRoutablePdfTests(TestCase):
    """
    Tests for the Article serve_pdf routable view, ensuring permission gates and generation work.
    """

    def setUp(self):
        self.factory = RequestFactory()
        # Clean up existing pages/sites correctly via instance-level deletes to prevent treebeard corruption
        Site.objects.all().delete()
        for p in Page.objects.filter(slug__in=['home', 'articles', 'issues', 'authors']):
            try:
                p.delete()
            except Exception:
                pass

        # Fetch fresh root node AFTER deletions so Treebeard's parent metadata (numchild, path) is fresh
        self.root = Page.get_first_root_node()

        # Ensure a default site is set up
        self.site = Site.objects.filter(is_default_site=True).first()
        if not self.site:
            self.site = Site.objects.create(
                hostname="testserver",
                root_page=self.root,
                is_default_site=True
            )

        # Create HomePage cleanly
        self.home = HomePage(title="Home", slug="home")
        self.root.add_child(instance=self.home)

        # Create ArticleIndexPage
        self.article_index = ArticleIndexPage(title="Articles", slug="articles")
        self.home.add_child(instance=self.article_index)

        self.article = Article(
            title="Test Article",
            slug="test-article",
            date=date(2026, 1, 1),
            body=[('paragraph', '<p>English Body Content</p>')]
        )
        self.article_index.add_child(instance=self.article)
        self.article = Article.objects.get(pk=self.article.pk)

    def test_serve_pdf_anonymous_user_redirect(self):
        """Anonymous users are redirected back to the article page."""
        request = self.factory.get(self.article.url + "pdf/")
        request.user = AnonymousUser()
        request.session = MockSession()

        response = self.article.serve_pdf(request)
        # Should redirect back to article page
        self.assertIsInstance(response, HttpResponseRedirect)
        self.assertEqual(response.url, self.article.url)

    def test_serve_pdf_unsubscribed_user_redirect(self):
        """Unsubscribed users are redirected back to the article page."""
        unsubscribed_user = User.objects.create_user(
            phone_number="+915555555555",
            name="Unsubscribed User",
            password="password123"
        )
        request = self.factory.get(self.article.url + "pdf/")
        request.user = unsubscribed_user
        request.session = MockSession()

        response = self.article.serve_pdf(request)
        self.assertIsInstance(response, HttpResponseRedirect)
        self.assertEqual(response.url, self.article.url)

    @patch('articles.pdf.HTML')
    def test_serve_pdf_subscribed_user_success(self, mock_html):
        """Subscribed users successfully get the PDF download with custom filename headers."""
        subscribed_user = User.objects.create_user(
            phone_number="+914444444444",
            name="Subscribed User",
            password="password123"
        )
        # Activate subscription
        subscribed_user.subscription_plan = "1_month"
        from django.utils import timezone
        subscribed_user.subscription_start = timezone.now()
        subscribed_user.subscription_end = timezone.now() + timezone.timedelta(days=30)
        subscribed_user.save()

        # Mock WeasyPrint PDF writing to prevent dependency failures
        mock_instance = mock_html.return_value
        mock_instance.write_pdf.return_value = b"%PDF-1.4 mock pdf data"

        request = self.factory.get(self.article.url + "pdf/?lang=en")
        request.user = subscribed_user
        request.session = MockSession()

        response = self.article.serve_pdf(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn("attachment; filename*=UTF-8''", response['Content-Disposition'])
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_pdf_draws_malayalam_with_the_bundled_fonts(self):
        """
        The server has no Malayalam font of its own, so every letter used to
        come out as an empty box.  The PDF must use the fonts shipped in
        articles/pdf_fonts/ (no system on which these tests run has them).
        """
        import fitz  # PyMuPDF, already a dependency

        self.article.title = "ക്വാണ്ടം മെക്കാനിക്സിന്റെ ചരിത്രം"
        self.article.body = [('paragraph', '<p>ശാസ്ത്രഗതി: പ്രൊഫ. ടി.പി.കുഞ്ഞിക്കണ്ണന്‍ എഴുതുന്നു.</p>')]
        self.article.save()
        staff = User.objects.create_user(
            phone_number="+913333333333", name="Archive reader", password="password123",
        )
        staff.user_permissions.add(Permission.objects.get(
            content_type__app_label="access_control", codename="read_full_archive",
        ))
        request = self.factory.get(self.article.url + "pdf/")
        request.user = staff
        request.session = MockSession()

        response = self.article.serve_pdf(request)
        self.assertEqual(response.status_code, 200)
        document = fitz.open(stream=response.content, filetype="pdf")
        fonts = {font[3] for page in document for font in page.get_fonts()}
        self.assertTrue(any("Noto-Serif-Malayalam" in name for name in fonts), fonts)
        self.assertTrue(any("Anek-Malayalam" in name for name in fonts), fonts)

    def test_pdf_body_is_not_justified(self):
        """
        Justified lines were stretched with wide gaps between words (Malayalam
        words are long and can't be hyphenated).  Body lines now end where
        their last word ends, so their right edges differ.
        """
        import fitz  # PyMuPDF, already a dependency

        sentence = "Sustainability is not an economic concept, but an ecological one."
        self.article.body = [('paragraph', '<p>' + ' '.join([sentence] * 12) + '</p>')]
        self.article.save()
        staff = User.objects.create_user(
            phone_number="+913333333334", name="Archive reader", password="password123",
        )
        staff.user_permissions.add(Permission.objects.get(
            content_type__app_label="access_control", codename="read_full_archive",
        ))
        request = self.factory.get(self.article.url + "pdf/?lang=en")
        request.user = staff
        request.session = MockSession()

        response = self.article.serve_pdf(request)
        self.assertEqual(response.status_code, 200)
        document = fitz.open(stream=response.content, filetype="pdf")
        right_edges = [
            line["bbox"][2]
            for page in document
            for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
            if "ecological" in "".join(span["text"] for span in line["spans"])
            or "Sustainability" in "".join(span["text"] for span in line["spans"])
        ]
        self.assertGreater(len(right_edges), 4, right_edges)
        lines_before_last = right_edges[:-1]
        self.assertGreater(max(lines_before_last) - min(lines_before_last), 5, right_edges)


class PdfFileFetcherTests(TestCase):
    """articles.pdf.LocalFileFetcher: site files from disk, nothing else from disk."""

    def test_bundled_fonts_exist(self):
        from articles.pdf import FONT_DIR, PDF_FONTS
        for family, weight, filename in PDF_FONTS:
            self.assertTrue((FONT_DIR / filename).is_file(), filename)

    def test_media_is_read_from_disk_and_other_files_are_refused(self):
        import tempfile
        from pathlib import Path
        from articles.pdf import LocalFileFetcher

        with tempfile.TemporaryDirectory() as media_root:
            Path(media_root, "photo.txt").write_bytes(b"from disk")
            with override_settings(MEDIA_ROOT=media_root, MEDIA_URL="/media/"):
                # Port 9 (discard) is never served here: a network fetch would fail.
                fetcher = LocalFileFetcher("http://127.0.0.1:9/")
                self.assertEqual(fetcher.fetch("http://127.0.0.1:9/media/photo.txt").read(), b"from disk")
                with self.assertRaises(ValueError):
                    fetcher.fetch("file:///etc/passwd")
                # A path that climbs out of the media folder is not read from disk.
                with self.assertRaises(Exception):
                    fetcher.fetch("http://127.0.0.1:9/media/../../../etc/passwd")


class LastEditedWarningEscapingTests(TestCase):
    """
    The "last edited by" modal is marked safe and showed the editor's
    display name raw — and any reader can set their own name.
    """

    def test_editor_name_is_escaped(self):
        from datetime import date

        from django.contrib.auth import get_user_model
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.contrib.sessions.backends.db import SessionStore
        from django.test import RequestFactory
        from wagtail.models import Page

        from articles.models import Article
        from articles.wagtail_hooks import notify_last_edited_by

        User = get_user_model()
        evil = User.objects.create_user(phone_number="+918800550001", name='<img src=x onerror="alert(1)">')
        article = Article(title="Edited", slug="edited", date=date(2026, 1, 1))
        Page.get_first_root_node().add_child(instance=article)
        article.save_revision(user=evil)

        request = RequestFactory().get("/admin/pages/1/edit/")
        request.session = SessionStore()
        request._messages = FallbackStorage(request)
        notify_last_edited_by(request, article)

        shown = "".join(str(m) for m in request._messages)
        self.assertIn("This page was last edited by", shown)
        self.assertNotIn('<img src=x onerror="alert(1)">', shown)
        self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;", shown)


class FreeArticleMeterTests(TestCase):
    """
    read_articles was both the consented reading history and the paywall
    meter, so withdrawing consent (which wipes history) reset the meter.
    """

    def setUp(self):
        from django.utils import timezone

        Site.objects.all().delete()
        for child in Page.get_first_root_node().get_children():
            child.delete()
        root = Page.get_first_root_node()
        self.index = ArticleIndexPage(title="Articles", slug="articles")
        root.add_child(instance=self.index)
        Site.objects.create(hostname="testserver", root_page=root, is_default_site=True)
        self.articles = []
        for i in range(4):
            art = Article(title=f"A{i}", slug=f"a{i}", date=date(2026, 1, 1))
            self.index.add_child(instance=art)
            self.articles.append(art)
        self.reader = User.objects.create_user(phone_number="+918800660001", name="Meter Reader")
        self.reader.read_history_consent_at = timezone.now()
        self.reader.save()
        self.factory = RequestFactory()

    def _open(self, article):
        request = self.factory.get(article.url)
        request.user = self.reader
        request.session = MockSession()
        return article.get_context(request)["show_paywall"]

    @override_settings(FREE_ARTICLE_LIMIT=3)
    def test_withdrawing_consent_does_not_reset_the_meter(self):
        from reader.forms import ReaderProfileEditForm

        for art in self.articles[:3]:
            self.assertFalse(self._open(art))
        self.assertTrue(self._open(self.articles[3]))  # limit reached
        self.assertEqual(self.reader.read_articles.count(), 3)  # consented history

        # Withdraw consent through the real profile form (box left unticked).
        form = ReaderProfileEditForm(
            data={"name": "Meter Reader", "phone_number_0": "IN", "phone_number_1": "8800660001"},
            instance=self.reader,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.reader.refresh_from_db()

        self.assertFalse(self.reader.tracking_consent)
        self.assertEqual(self.reader.read_articles.count(), 0)    # history wiped
        self.assertEqual(self.reader.metered_articles.count(), 3)  # meter kept
        self.assertTrue(self._open(self.articles[3]))  # still paywalled

    @override_settings(FREE_ARTICLE_LIMIT=3)
    def test_already_metered_articles_stay_open(self):
        self.assertFalse(self._open(self.articles[0]))
        for art in self.articles[1:3]:
            self._open(art)
        self.assertFalse(self._open(self.articles[0]))
