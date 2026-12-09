from django.db import models
from django import forms
from django.utils.functional import cached_property
from django.utils.html import strip_tags
from django.utils.text import Truncator
from django.utils.safestring import mark_safe
from django.http import HttpResponse
from wagtail.contrib.routable_page.models import RoutablePageMixin, route
from modelcluster.fields import ParentalKey
from modelcluster.contrib.taggit import ClusterTaggableManager
from taggit.models import TaggedItemBase
from wagtail.models import Page
from wagtail.fields import RichTextField, StreamField
from wagtail.admin.panels import FieldPanel, InlinePanel, MultiFieldPanel
from wagtail.admin.forms import WagtailAdminPageForm
from .wagtail_hooks import CoverImagePreviewPanel
from wagtail import blocks
from wagtail.images.blocks import ImageChooserBlock
from wagtail.embeds.blocks import EmbedBlock
from wagtail.documents.blocks import DocumentChooserBlock
from wagtail.contrib.table_block.blocks import TableBlock
from wagtail.contrib.settings.models import BaseSiteSetting, register_setting
from .wagtail_widgets import ColorPickerBlock
from home.permissions import can_read_full_archive
from home.theme import ThemedTemplateMixin

from hitcount.models import HitCountMixin, HitCount
from django.contrib.contenttypes.fields import GenericRelation
from hitcount.views import HitCountMixin as HitCountViewMixin
from django.shortcuts import redirect

import json
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger

class ArticleTag(TaggedItemBase):
    content_object = ParentalKey(
        'Article',
        related_name='tagged_items',
        on_delete=models.CASCADE
    )

class ArticleIndexPageTag(TaggedItemBase):
    content_object = ParentalKey(
        'ArticleIndexPage',
        related_name='tagged_items',
        on_delete=models.CASCADE
    )

class ColoredHeadingBlock(blocks.StructBlock):
    text = blocks.CharBlock()
    heading_level = blocks.ChoiceBlock(choices=[
        ('h2', 'Heading 2'),
        ('h3', 'Heading 3'),
        ('h4', 'Heading 4'),
    ], default='h2')
    text_color = ColorPickerBlock(required=False, default="#000000", help_text="Pick a color for the heading text (e.g. #FF0000).")

    class Meta:
        icon = 'title'
        template = 'blocks/colored_heading_block.html'
        label = 'Colored Heading'


class BlockQuoteBlock(blocks.StructBlock):
    text = blocks.RichTextBlock()
    attribute_name = blocks.CharBlock(
        required=False,
        label='e.g. Mary Berry',
        help_text="The person to attribute the quote to"
    )

    class Meta:
        icon = 'openquote'
        label = 'Blockquote'
        template = 'blocks/blockquote_block.html'


class ImageBlock(blocks.StructBlock):
    """Image with optional caption and text-wrap alignment."""
    image = ImageChooserBlock()
    alt_text = blocks.CharBlock(
        required=False,
        label='Alt text',
        help_text="For screen readers. Leave blank to use the image's own title."
    )
    caption = blocks.RichTextBlock(
        required=False,
        label='Caption',
        help_text="Optional caption displayed below the image"
    )
    credit = blocks.CharBlock(
        required=False,
        label='Credit',
        help_text="Photo credit, e.g. 'ISRO' or a photographer's name"
    )
    alignment = blocks.ChoiceBlock(
        choices=[
            ('full',  'Full width - image fills the entire text column, no wrap'),
            ('left',  'Float left - image sits left, text flows around the right side'),
            ('right', 'Float right - image sits right, text flows around the left side'),
        ],
        default='full',
        label='Image placement',
        help_text="Choose how the image sits relative to the surrounding text"
    )
    size = blocks.ChoiceBlock(
        choices=[
            ('small', 'Small (340px)'),
            ('medium', 'Medium (680px)'),
            ('large', 'Large (1000px)'),
        ],
        default='medium',
        label='Image Size'
    )

    class Meta:
        icon = 'image'
        label = 'Image'
        template = 'blocks/image_block.html'


class AudioBlock(blocks.StructBlock):
    audio_file = DocumentChooserBlock(required=False, help_text="Upload an audio file (mp3, wav, etc.)")
    audio_embed_url = blocks.URLBlock(required=False, help_text="Or paste an embed link (SoundCloud, etc.)")
    caption = blocks.CharBlock(required=False, help_text="Optional caption for the audio")

    class Meta:
        icon = 'media'
        template = 'blocks/audio_block.html'
        label = 'Audio'


class VideoBlock(blocks.StructBlock):
    video_file = DocumentChooserBlock(required=False, help_text="Upload a video file (mp4, webm, etc.)")
    video_embed_url = blocks.URLBlock(required=False, help_text="Or paste an embed link (YouTube, Vimeo, etc.)")
    caption = blocks.CharBlock(required=False, help_text="Optional caption for the video")

    class Meta:
        icon = 'media'
        template = 'blocks/video_block.html'
        label = 'Video'

class RichTextImportBlock(blocks.TextBlock):
    """
    Paste raw HTML or plain text into this block in the Wagtail editor.

    Clicking "Convert to Blocks" in the editor toolbar adds a hidden
    `convert_block_id` field to the Save Draft form submission.
    ArticleForm.save() detects that field, converts this block's content
    into proper heading / paragraph / blockquote / image blocks,
    and the page reloads with the expanded blocks ready to edit.

    This block should never reach the live site — the conversion always
    happens before the page is saved. The template is a safety fallback only.
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('rows', 8)
        super().__init__(*args, **kwargs)

    @cached_property
    def field(self):
        # Override the default plain <textarea> with one that captures the
        # clipboard's text/html payload on paste (via rich_text_import_paste.js),
        # so headings / paragraphs / images survive into the converter instead
        # of being flattened to text/plain.
        from .wagtail_widgets import RichTextImportTextarea
        field_kwargs = {'widget': RichTextImportTextarea(attrs={'rows': self.rows})}
        field_kwargs.update(self.field_options)
        return forms.CharField(**field_kwargs)

    class Meta:
        icon      = 'clipboard-list'
        label     = 'Paste & Import'
        help_text = (
            'Paste HTML or plain text here, then click "Convert to Blocks" '
            'in the toolbar above the text area.'
        )
        template  = 'blocks/rich_text_import_block.html'


# ── Science / editorial content blocks ──────────────────────────────────

class CalloutBlock(blocks.StructBlock):
    """Info / note / tip / warning / key-point box — good for asides."""
    style = blocks.ChoiceBlock(choices=[
        ('info', 'Info'),
        ('note', 'Note'),
        ('tip', 'Tip'),
        ('warning', 'Warning'),
        ('key', 'Key point'),
    ], default='info')
    title = blocks.CharBlock(required=False)
    text  = blocks.RichTextBlock()

    class Meta:
        icon = 'help'
        label = 'Callout / Box'
        template = 'blocks/callout_block.html'


class MathBlock(blocks.StructBlock):
    """LaTeX equation — rendered client-side by KaTeX auto-render."""
    latex   = blocks.TextBlock(help_text=r"LaTeX without delimiters, e.g. E = mc^2")
    display = blocks.BooleanBlock(
        required=False, default=True,
        help_text="On = centred block equation; off = inline."
    )

    class Meta:
        icon = 'cog'
        label = 'Equation (LaTeX)'
        template = 'blocks/math_block.html'


class ReferencesBlock(blocks.StructBlock):
    """Numbered citations / footnotes."""
    heading = blocks.CharBlock(required=False, default="References")
    items   = blocks.ListBlock(
        blocks.RichTextBlock(features=['bold', 'italic', 'link'])
    )

    class Meta:
        icon = 'list-ol'
        label = 'References / Footnotes'
        template = 'blocks/references_block.html'


class CodeBlock(blocks.StructBlock):
    """Syntax-highlighted code — only needed if you publish code."""
    language = blocks.ChoiceBlock(choices=[
        ('python', 'Python'),
        ('javascript', 'JavaScript'),
        ('bash', 'Bash'),
        ('html', 'HTML'),
        ('css', 'CSS'),
        ('json', 'JSON'),
        ('sql', 'SQL'),
        ('text', 'Plain'),
    ], default='python')
    code = blocks.TextBlock()

    class Meta:
        icon = 'code'
        label = 'Code'
        template = 'blocks/code_block.html'



# ── Reusable StreamField Blocks ─────────────────────────────────────────

STREAM_BLOCKS = [
    # ── Import helper (auto-expands on save) ───────────────────────────────
    ('rich_text_import', RichTextImportBlock()),

    # ── Text ───────────────────────────────────────────────────────────────
    ('heading',         blocks.RichTextBlock(form_classname="full title")),
    ('colored_heading', ColoredHeadingBlock(label="Colored Heading")),
    ('paragraph',       blocks.RichTextBlock()),
    ('blockquote',      BlockQuoteBlock()),
    ('callout',         CalloutBlock()),
    ('references',      ReferencesBlock()),

    # ── Media & Embeds ─────────────────────────────────────────────────────
    ('image',           ImageBlock()),
    ('audio',           AudioBlock()),
    ('video',           VideoBlock()),
    ('embed',           EmbedBlock(help_text="Insert a URL to embed (e.g. YouTube, Vimeo, SoundCloud)")),
    ('document',        DocumentChooserBlock()),
    ('table',           TableBlock()),

    # ── Science ────────────────────────────────────────────────────────────
    ('math',            MathBlock()),
    ('code',            CodeBlock()),   # optional — remove if you never publish code

    # ── Structure & escape hatch ───────────────────────────────────────────
    ('divider',         blocks.StaticBlock(
        admin_text='A horizontal section divider.',
        label='Divider',
        template='blocks/divider_block.html',
    )),
    ('raw_html',        blocks.RawHTMLBlock(help_text="Raw HTML — not sanitised, use with care.")),
]

class ArticleForm(WagtailAdminPageForm):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            from django.apps import apps
            Issue = apps.get_model('issue', 'Issue')
            latest_issue = Issue.objects.live().order_by('-date_of_publishing').first()
            if latest_issue:
                self.fields['main_issue'].initial = latest_issue.pk
                self.initial['main_issue'] = latest_issue.pk

    def save(self, commit=True):
        """
        Override save() to convert rich_text_import blocks before saving.

        Two modes:
        1. Targeted — JS sets convert_block_id=<uuid> on the form when the
           editor clicks "Convert to Blocks". Only that block is converted.
           If convert_block_id='__all__', all import blocks are converted
           (used as a JS fallback when the block UUID can't be determined).

        2. Auto-fallback — if no convert_block_id is present in POST at all,
           any rich_text_import blocks are still converted automatically.
           This ensures conversion always happens even if the JS injection
           fails entirely.
        """
        page = super().save(commit=False)

        convert_block_id = (self.data.get('convert_block_id') or '').strip()

        if convert_block_id == '__all__' or not convert_block_id:
            # Convert every import block on the page
            self._convert_all_import_blocks(page)
        else:
            # Convert only the block the editor explicitly requested
            self._convert_import_block(page, convert_block_id)

        if commit:
            page.save()

        return page

    # ------------------------------------------------------------------
    def _convert_all_import_blocks(self, page):
        """Convert every rich_text_import block across all StreamFields."""
        from .richtext_import_utils import html_to_stream_blocks
        base_url = self._get_base_url()
        stream_fields = ['body', 'body_en', 'body_hi', 'body_ta']

        for field_name in stream_fields:
            stream_value = getattr(page, field_name, None)
            if not stream_value:
                continue
            try:
                raw = list(stream_value.raw_data)
            except AttributeError:
                continue

            new_blocks = []
            changed = False
            for block in raw:
                if block.get('type') == 'rich_text_import':
                    changed = True
                    raw_text = block.get('value', '') or ''
                    new_blocks.extend(html_to_stream_blocks(raw_text, base_url=base_url))
                else:
                    new_blocks.append(block)

            if changed:
                setattr(page, field_name, json.dumps(new_blocks))

    # ------------------------------------------------------------------
    def _convert_import_block(self, page, block_id):
        """
        Find the rich_text_import block whose id == block_id across all
        StreamFields on the page, convert its content, and replace it
        in-place with the resulting blocks.
        """
        from .richtext_import_utils import html_to_stream_blocks

        # Construct a base URL for resolving relative image paths.
        # Uses the Wagtail Site record for the current default site.
        base_url = self._get_base_url()

        stream_fields = ['body', 'body_en', 'body_hi', 'body_ta']

        for field_name in stream_fields:
            stream_value = getattr(page, field_name, None)
            if not stream_value:
                continue

            try:
                raw = list(stream_value.raw_data)
            except AttributeError:
                continue

            new_blocks = []
            changed    = False

            for block in raw:
                if (
                    block.get('type') == 'rich_text_import'
                    and block.get('id') == block_id
                ):
                    changed  = True
                    raw_text = block.get('value', '') or ''
                    converted = html_to_stream_blocks(raw_text, base_url=base_url)
                    new_blocks.extend(converted)
                else:
                    new_blocks.append(block)

            if changed:
                # Re-assign the field as raw JSON.
                # Wagtail's StreamField descriptor accepts a JSON string
                # and parses it correctly.
                setattr(page, field_name, json.dumps(new_blocks))
                # Stop after the first field that contained the block —
                # block IDs are unique across all fields.
                break

    # ------------------------------------------------------------------
    @staticmethod
    def _get_base_url():
        """
        Return the site's base URL for resolving relative image paths,
        or None if it cannot be determined.
        """
        try:
            from wagtail.models import Site
            site = Site.objects.filter(is_default_site=True).first()
            if not site:
                return None
            scheme = 'https' if site.port == 443 else 'http'
            base = f'{scheme}://{site.hostname}'
            if site.port not in (80, 443):
                base += f':{site.port}'
            return base
        except Exception:
            return None

                

PRINT_LAYOUT_CHOICES = [
    ('single', 'Single column, with a side rail for boxes'),
    ('columns', 'Print columns — the text set in three columns'),
]


class Article(ThemedTemplateMixin, RoutablePageMixin, Page, HitCountMixin):
    base_form_class = ArticleForm

    hit_count_generic = GenericRelation(
        HitCount, object_id_field='object_pk',
        related_query_name='hit_count_generic_relation'
    )

    tags = ClusterTaggableManager(through=ArticleTag, blank=True)

    parent_page_types = ['ArticleIndexPage']
    subpage_types = []

    # ── Relations ──────────────────────────────────────────────────────────
    main_issue = models.ForeignKey(
        'issue.Issue',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='primary_articles'
    )

    topic = models.ForeignKey(
        'issue.Topic',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='articles'
    )

    # ── Metadata ───────────────────────────────────────────────────────────
    date = models.DateField("Date of publishing")

    # ── Cover image ────────────────────────────────────────────────────────
    cover_image = models.ForeignKey(
        'wagtailimages.Image',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='+',
    )

    COVER_ASPECT_CHOICES = [
        ('3x1',  'Thin strip - very wide and short (good for landscapes & skylines)'),
        ('2x1',  'Wide banner - wide and cinematic (works well for most photos)'),
        ('16x9', 'Widescreen - standard TV shape (great for screenshots & events)'),
        ('4x3',  'Classic photo - everyday camera shape (suits portraits & objects)'),
        ('1x1',  'Square - equal width and height (good for faces & close-ups)'),
    ]

    cover_image_aspect = models.CharField(
        verbose_name="Image shape",
        max_length=10,
        choices=COVER_ASPECT_CHOICES,
        default='2x1',
        help_text=(
            "Choose how the cover photo is cropped at the top of the article. "
            "If part of the photo gets cut off, try a different shape - or open the image "
            "in the image library and set a focal point to control which part stays in frame."
        )
    )

    cover_image_caption = models.CharField(
        verbose_name="Photo caption / credit",
        max_length=500,
        blank=True,
        help_text="Short description or credit shown beneath the cover photo. e.g. 'Photo: Jane Smith / Reuters'"
    )

    # ── Body (Default) ─────────────────────────────────────────────────────
    body = StreamField(STREAM_BLOCKS, use_json_field=True, null=True, blank=True)

    # ── Translations (Optional) ────────────────────────────────────────────
    title_en = models.CharField(max_length=255, blank=True, verbose_name="Title (English)")
    body_en = StreamField(STREAM_BLOCKS, use_json_field=True, null=True, blank=True, verbose_name="Body (English)")

    title_hi = models.CharField(max_length=255, blank=True, verbose_name="Title (Hindi)")
    body_hi = StreamField(STREAM_BLOCKS, use_json_field=True, null=True, blank=True, verbose_name="Body (Hindi)")

    title_ta = models.CharField(max_length=255, blank=True, verbose_name="Title (Tamil)")
    body_ta = StreamField(STREAM_BLOCKS, use_json_field=True, null=True, blank=True, verbose_name="Body (Tamil)")

    # ── Audio ─────────────────────────────────────────────────────────────
    audio_file = models.ForeignKey(
        'wagtaildocs.Document',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='+'
    )
    audio_embed_url = models.URLField(
        blank=True,
        null=True,
        help_text="Paste an embed link for audio (e.g., SoundCloud, Spotify)"
    )

    # ── Video ─────────────────────────────────────────────────────────────
    video_file = models.ForeignKey(
        'wagtaildocs.Document',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='+'
    )
    video_embed_url = models.URLField(
        blank=True,
        null=True,
        help_text="Paste an embed link for video (e.g., YouTube, Vimeo)"
    )

    # ── Analytics ─────────────────────────────────────────────────────────
    read_fully_count = models.PositiveIntegerField(default=0, editable=False)

    # ── Print edition design ──────────────────────────────────────────────
    # Used only when Settings → Site theme is "Print edition".  All optional.
    standfirst = models.TextField(
        "Summary",
        blank=True,
        help_text="One or two sentences shown under the headline.",
    )
    standfirst_en = models.TextField(
        "Summary (English)",
        blank=True,
        help_text="Shown under the English title when a reader switches to English.",
    )
    print_page_start = models.PositiveSmallIntegerField(
        "First page in print", null=True, blank=True,
        help_text="The page this article starts on in the print issue, e.g. 15.",
    )
    print_page_end = models.PositiveSmallIntegerField(
        "Last page in print", null=True, blank=True,
        help_text="The page it ends on, e.g. 20.",
    )
    kicker = models.CharField(
        "Column name",
        max_length=60,
        blank=True,
        help_text=(
            "For a regular column, its name, e.g. പുസ്തകപരിചയം. Shown above "
            "the title in the contents, and keeps the article out of the "
            "homepage's list of main articles."
        ),
    )
    print_layout = models.CharField(
        "Layout",
        max_length=10,
        choices=PRINT_LAYOUT_CHOICES,
        default='single',
    )
    # ── Admin panels ───────────────────────────────────────────────────────
    content_panels = Page.content_panels + [
        FieldPanel('slug', help_text="The slug is a URL-friendly name for this page. It is used as the end portion of the page's web address (URL), e.g., 'dr-john-watson'. It should only contain lowercase letters, numbers, and hyphens. Changing the slug will change the URL of the page and may break existing links."),
        FieldPanel('tags'),
        FieldPanel('main_issue'),
        FieldPanel('date'),
        FieldPanel('topic'),
        MultiFieldPanel([
            FieldPanel('cover_image'),
            FieldPanel('cover_image_aspect'),
            FieldPanel('cover_image_caption'),
            CoverImagePreviewPanel(),
        ], heading="Cover Image"),
        MultiFieldPanel([
            FieldPanel('audio_file'),
            FieldPanel('audio_embed_url'),
        ], heading="Audio (Main)"),
        MultiFieldPanel([
            FieldPanel('video_file'),
            FieldPanel('video_embed_url'),
        ], heading="Video (Main)"),
        InlinePanel('article_authors', label="Authors"),
        FieldPanel('body'),
        MultiFieldPanel([
            FieldPanel('read_fully_count', read_only=True),
        ], heading="Analytics"),
        MultiFieldPanel([
            FieldPanel('standfirst'),
            FieldPanel('print_page_start'),
            FieldPanel('print_page_end'),
            FieldPanel('kicker'),
            FieldPanel('print_layout'),
        ], heading="Print edition design",
           help_text="Used only by the Print edition site design. All optional.",
           classname="collapsible"),
        MultiFieldPanel([
            FieldPanel('title_en'),
            FieldPanel('standfirst_en'),
            FieldPanel('body_en'),
            FieldPanel('title_hi'),
            FieldPanel('body_hi'),
            FieldPanel('title_ta'),
            FieldPanel('body_ta'),
        ], heading="Translations (Optional)", classname="collapsible collapsed"),
    ]

    promote_panels = [
        MultiFieldPanel([
            FieldPanel('seo_title'),
            FieldPanel('search_description'),
        ], heading="For Search Engines"),
        MultiFieldPanel([
            FieldPanel('show_in_menus'),
        ], heading="Settings"),
    ]

    # ── Helpers ────────────────────────────────────────────────────────────
    @property
    def cover_fill_spec(self):
        """
        Returns a Wagtail image fill spec string for the chosen aspect ratio,
        scaled to a fixed width of 1200px so the template stays simple.
        """
        specs = {
            '3x1':  'fill-1200x400',
            '2x1':  'fill-1200x600',
            '16x9': 'fill-1200x675',
            '4x3':  'fill-1200x900',
            '1x1':  'fill-1200x1200',
        }
        return specs.get(self.cover_image_aspect, 'fill-1200x600')

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        from django.conf import settings as django_settings
        from .crawler_utils import is_verified_crawler

        # A DNS-verified search crawler (Googlebot/Bingbot) gets the full body
        # regardless of the paywall, so paywalled articles stay indexable at
        # FREE_ARTICLE_LIMIT = 0 (flexible sampling).
        is_crawler = (
            getattr(django_settings, 'SERVE_FULL_TO_VERIFIED_CRAWLERS', True)
            and is_verified_crawler(request)
        )

        # ── Analytics: Increment Opened Count ──────────────────────────
        # Skip bots so they don't inflate view counts: staff, DNS-verified
        # crawlers, and (via is_countable_human) any bot-UA or datacenter IP.
        from home.hit_filters import is_countable_human
        if not is_crawler and is_countable_human(request):
            hit_count = HitCount.objects.get_for_object(self)
            HitCountViewMixin().hit_count(request, hit_count)

        # Query Article siblings directly (not the base Page queryset) so that
        # topic filtering and specific fields are available without extra joins.
        siblings = (
            Article.objects
            .live()
            .not_page(self)
            .child_of(self.get_parent())
            .order_by('-first_published_at')
        )

        # Prefer articles in the same topic if there are enough of them
        if self.topic_id:
            same_topic = siblings.filter(topic=self.topic_id)
            if same_topic.count() >= 3:
                siblings = same_topic

        context['related_articles'] = siblings[:3]

        # ── Paywall Logic ─────────────────────────────────────────────
        free_limit = getattr(django_settings, 'FREE_ARTICLE_LIMIT', 3)
        show_paywall = False
        truncated_body = None
        reader = None

        # 1. Reader Profile Fetch
        if request.user.is_authenticated:
            reader = request.user

        # 2. "Read the full archive without a subscription" (and superusers)
        if can_read_full_archive(request.user):
            show_paywall = False

        # 2b. Verified search crawler → full body, without touching the session
        #     or read counters (no Set-Cookie / metered-read consumption for bots).
        elif is_crawler:
            show_paywall = False

        # 3. Authenticated Reader Logic
        elif request.user.is_authenticated:

            # The meter (metered_articles) runs the paywall; the reading
            # history (read_articles) is personal data and is only written
            # through record_read_article(), which checks consent.
            if reader and reader.is_subscribed:
                # Subscribed reader → full access
                show_paywall = False
                reader.record_read_article(self)
            elif reader:
                # Logged-in but not subscribed
                if reader.metered_articles.filter(pk=self.pk).exists():
                    show_paywall = False
                    reader.record_read_article(self)
                elif reader.metered_articles.count() < free_limit:
                    show_paywall = False
                    reader.metered_articles.add(self)
                    reader.record_read_article(self)
                else:
                    show_paywall = True
            else:
                # Authenticated but no reader profile (shouldn't happen with signals but as fallback)
                show_paywall = True
        
        # 3. Anonymous User Logic (Session-based tracking)
        else:
            free_reads = request.session.get('free_reads', [])
            if self.pk in free_reads:
                show_paywall = False
            else:
                if len(free_reads) < free_limit:
                    show_paywall = False
                    free_reads.append(self.pk)
                    request.session['free_reads'] = free_reads
                    request.session.modified = True
                else:
                    show_paywall = True

        if show_paywall:
            # Provide only the first 2 body blocks for the truncated preview
            context['truncated_body'] = list(self.body)[:2] if self.body else []
            if self.body_en:
                context['truncated_body_en'] = list(self.body_en)[:2]
            if self.body_hi:
                context['truncated_body_hi'] = list(self.body_hi)[:2]
            if self.body_ta:
                context['truncated_body_ta'] = list(self.body_ta)[:2]

        context['show_paywall'] = show_paywall
        context['reader'] = reader
        context['crawler_full_access'] = is_crawler

        # Inject approved comments (top-level only, replies rendered recursively).
        # Removed comments are kept when they still have renderable replies so the
        # thread survives as a "deleted" placeholder; should_render filters the rest.
        top_level_comments = self.comments.filter(
            is_approved=True, parent__isnull=True
        ).prefetch_related('replies', 'user', 'user__profile_image')
        context['comments'] = [c for c in top_level_comments if c.should_render]
        context['comment_count'] = self.comments.filter(is_approved=True, is_removed=False).count()

        from home.theme import get_theme, THEME_PRINT
        if get_theme(request) == THEME_PRINT:
            context.update(self.print_context(context))

        return context

    PRINT_LANGUAGES = [
        ('en', 'English'),
        ('hi', 'हिन्दी'),
        ('ta', 'தமிழ்'),
    ]

    def print_context(self, context):
        """
        The print edition template's view of the translations: the languages
        on offer (Malayalam plus any with a title or body), and one body per
        language that has its own.  A language with a title but no body of
        its own shows the Malayalam body under a notice, as designed.
        """
        langs = [{
            'code': 'ml', 'label': 'മലയാളം',
            'title': self.title, 'standfirst': self.standfirst, 'has_body': True,
        }]
        for code, label in self.PRINT_LANGUAGES:
            title = getattr(self, f'title_{code}', '')
            body = getattr(self, f'body_{code}', None)
            if title or body:
                langs.append({
                    'code': code, 'label': label,
                    'title': title or self.title,
                    'standfirst': getattr(self, f'standfirst_{code}', '') or '',
                    'has_body': bool(body),
                })

        without_body = [lang['code'] for lang in langs if not lang['has_body']]
        paywalled = context.get('show_paywall')
        bodies = []
        for lang in langs:
            if not lang['has_body']:
                continue
            code = lang['code']
            suffix = '' if code == 'ml' else f'_{code}'
            if paywalled:
                blocks = context.get(f'truncated_body{suffix}') or []
            else:
                blocks = getattr(self, f'body{suffix}') or []
            shown_for = [code] + (without_body if code == 'ml' else [])
            bodies.append({'code': code, 'langs': ' '.join(shown_for), 'blocks': blocks})

        # The PDF download is offered to whoever serve_pdf lets through.
        from Icarus.access import may_read_archive
        request = context.get('request')
        return {
            'pt_langs': langs,
            'pt_bodies': bodies,
            'pt_notice_langs': ' '.join(without_body),
            'pt_single': self.print_layout != 'columns',
            'pt_can_pdf': bool(request is not None and may_read_archive(request.user)),
        }

    @route(r'^pdf/$')
    def serve_pdf(self, request):
        # 1. Permission Check — the same rule as every other archive path
        from Icarus.access import may_read_archive
        if not may_read_archive(request.user):
            return redirect(self.url)

        context = self.get_context(request)
        context['lang'] = request.GET.get('lang', 'ml')
        # Renders with the Malayalam/Hindi/Tamil fonts bundled in
        # articles/pdf_fonts/ and this site's images read from disk.
        from articles.pdf import render_article_pdf
        pdf = render_article_pdf(self, request, context)

        from django.utils.encoding import escape_uri_path
        lang = request.GET.get('lang', 'ml')
        filename_title = self.title
        if lang == 'en' and self.title_en:
            filename_title = self.title_en
        elif lang == 'hi' and self.title_hi:
            filename_title = self.title_hi
        elif lang == 'ta' and self.title_ta:
            filename_title = self.title_ta

        filename = f"{filename_title}.pdf"
        response = HttpResponse(pdf, content_type='application/pdf')
        # Use filename*=UTF-8'' to support non-ASCII characters (like Malayalam) in the filename
        response['Content-Disposition'] = f"attachment; filename*=UTF-8''{escape_uri_path(filename)}"
        return response

    # ── Print edition helpers ─────────────────────────────────────────────

    @property
    def print_pages_label(self):
        """'15–20', '15', or '' when the print pages aren't known."""
        start, end = self.print_page_start, self.print_page_end
        if start and end and end != start:
            return f"{start}–{end}"
        return str(start) if start else ''

    @cached_property
    def reading_minutes(self):
        """Rough reading time of the Malayalam body, at ~150 words a minute."""
        words = 0
        for block in self.body or []:
            for text in block.block.get_searchable_content(block.value):
                words += len(strip_tags(str(text)).split())
        return max(1, round(words / 150)) if words else 0

    @cached_property
    def authors(self):
        return [rel.author for rel in self.article_authors.all()]

    def next_in_issue(self, count=3):
        """The articles after this one in its issue's print order, wrapping round."""
        if not self.main_issue_id:
            return []
        others = self.main_issue.print_articles
        ids = [a.pk for a in others]
        if self.pk in ids:
            at = ids.index(self.pk)
            others = others[at + 1:] + others[:at]
        return [a for a in others if a.pk != self.pk][:count]

    @property
    def excerpt(self):
        for block in self.body:
            if block.block_type in ['paragraph', 'text', 'rich_text']:
                return block.value
        return ""

    @property
    def meta_description(self):
        """
        Description used for <meta name="description"> and social cards.

        Prefers the editor-supplied `search_description`; otherwise derives a
        clean, truncated snippet from the first prose block so pages never ship
        with an empty description (which lets search engines invent one from
        arbitrary page text, often the paywall CTA copy).
        """
        if self.search_description:
            return self.search_description
        for block in self.body:
            if block.block_type in ('paragraph', 'rich_text', 'text'):
                text = strip_tags(str(block.value)).strip()
                if text:
                    return Truncator(text).chars(158)
        return ''

    def ld_json(self):
        """
        schema.org Article JSON-LD for rich results (article carousels, author
        bylines, publish dates). Built in Python so values are escaped safely
        rather than assembled by hand in a template.
        """
        site_root = "https://sasthragathy.org"

        published = self.date or self.first_published_at
        modified = self.last_published_at or self.first_published_at or self.date

        authors = []
        for rel in self.article_authors.all():
            author = rel.author
            author_url = author.url
            authors.append({
                "@type": "Person",
                "name": author.title,
                "url": (site_root + author_url) if author_url else site_root,
            })

        data = {
            "@context": "https://schema.org",
            "@type": "Article",
            "headline": self.seo_title or self.title,
            "inLanguage": "ml",
            "mainEntityOfPage": self.full_url,
            "author": authors,
            "publisher": {
                "@type": "Organization",
                "name": "ശാസ്ത്രഗതി",
                "url": site_root,
            },
            # Paywall signalling: tells Google the truncation is a subscription
            # gate, not thin content, which avoids quality penalties on the
            # lead-in that anonymous crawlers see.
            "isAccessibleForFree": False,
            "hasPart": {
                "@type": "WebPageElement",
                "isAccessibleForFree": False,
                "cssSelector": ".paywall-wrapper",
            },
        }

        if published is not None:
            data["datePublished"] = published.isoformat()
        if modified is not None:
            data["dateModified"] = modified.isoformat()

        if self.meta_description:
            data["description"] = self.meta_description

        if self.cover_image:
            try:
                rendition = self.cover_image.get_rendition('fill-1200x675|format-jpeg')
                data["image"] = [rendition.full_url]
            except Exception:
                pass

        # `<`-escape prevents `</script>` injection via a title or description.
        return mark_safe(
            json.dumps(data, ensure_ascii=False).replace('<', '\\u003c')
        )


SORT_CHOICES = [
    ('latest',    'Latest First'),
    ('oldest',    'Oldest First'),
    ('most_read', 'Most Read (30-day views)'),
]

class ArticleIndexPage(ThemedTemplateMixin, Page):
    intro = RichTextField(blank=True)
    tags = ClusterTaggableManager(through=ArticleIndexPageTag, blank=True)
    sort_by = models.CharField(
        max_length=20,
        choices=SORT_CHOICES,
        default='latest',
        help_text="How to order issues on this page.",
    )

    max_count = 2

    content_panels = Page.content_panels + [
        FieldPanel('intro'),
        FieldPanel('sort_by'),
    ]

    subpage_types = ['Article']

    def get_context(self, request):
        context = super().get_context(request)
        from django.apps import apps
        Article = apps.get_model('articles', 'Article')
    
        if self.sort_by == 'most_read':
            from datetime import timedelta
            from django.utils import timezone
            from django.db.models import Count
            from django.contrib.contenttypes.models import ContentType
            from hitcount.models import Hit
            from wagtail.models import Page as WagtailPage
    
            one_month_ago = timezone.now() - timedelta(days=30)
            article_ct = ContentType.objects.get_for_model(Article)
            page_ct    = ContentType.objects.get_for_model(WagtailPage)
    
            live_pks = [str(pk) for pk in Article.objects.live().values_list('id', flat=True)]
    
            top_hits = (
                Hit.objects.filter(
                    created__gte=one_month_ago,
                    hitcount__content_type__in=[article_ct, page_ct],
                    hitcount__object_pk__in=live_pks,
                )
                .values('hitcount__object_pk')
                .annotate(total_views=Count('id'))
                .order_by('-total_views')
            )
            hit_map = {}
            for h in top_hits:
                try:
                    hit_map[int(h['hitcount__object_pk'])] = h['total_views']
                except (ValueError, TypeError):
                    pass
    
            articles = list(Article.objects.live())
            for article in articles:
                article.total_views = hit_map.get(article.id, 0)
            articles.sort(key=lambda x: x.total_views, reverse=True)
    
        elif self.sort_by == 'oldest':
            articles = Article.objects.live().order_by('date')
        else:
            articles = Article.objects.live().order_by('-date')
    
        # ── Pagination (10 per page) ──────────────────────────────────────────
        paginator = Paginator(articles, 10)
        page_number = request.GET.get('page')
        try:
            page_obj = paginator.page(page_number)
        except PageNotAnInteger:
            page_obj = paginator.page(1)
        except EmptyPage:
            page_obj = paginator.page(paginator.num_pages)
    
        context['articles']  = page_obj
        context['page_obj']  = page_obj
        context['paginator'] = paginator
        return context