"""
The abilities the Groups screen offers, in plain words, and the raw Django /
Wagtail permissions each one stands for.

Every permission Wagtail would show in its own group editor belongs to exactly
one ability here (``tests.AbilityCoverageTests`` checks it), so nothing a
group can do is hidden from the screen.

There are four shapes of ability:

* ``GLOBAL`` - on or off; a set of ordinary Django permissions.
* ``SITE`` - on or off, for all sites or for chosen ones (Wagtail's
  site-specific settings: Site theme, Trial mode, Comment moderation).
* ``COLLECTION`` - on or off, for all collections or for chosen ones
  (creating and editing collections).
* Page sections and image/document levels, which pick a level rather than
  on/off - see ``PAGE_LEVELS`` and ``MEDIA``.

Text is written in Malayalam and translated to English in
``locale/en/LC_MESSAGES/django.po``, like the rest of Icarus.
"""
from dataclasses import dataclass

from django.utils.translation import gettext_lazy as _

GLOBAL = "global"
SITE = "site"
COLLECTION = "collection"

# Screen order of the sections below the main switch.
SECTIONS = [
    ("pages", _("പേജുകൾ")),
    ("media", _("ചിത്രങ്ങളും ഡോക്യുമെന്റുകളും")),
    ("content", _("ഉള്ളടക്കം")),
    ("readers", _("വായനക്കാരും പ്രതികരണങ്ങളും")),
    ("site", _("സൈറ്റ് ക്രമീകരണം")),
    ("reports", _("റിപ്പോർട്ടുകൾ")),
    ("admin", _("അഡ്മിനിസ്ട്രേഷൻ")),
]


@dataclass(frozen=True)
class Ability:
    key: str
    section: str  # a SECTIONS key, or "main" for the sign-in switch
    label: object
    permissions: tuple  # "app_label.codename", all of which make it "on"
    help: object = None
    kind: str = GLOBAL
    sensitive: bool = False
    # Only superusers may give it (Manage groups: otherwise a group manager
    # could make more group managers, or rewrite their own group).
    superusers_only: bool = False


def _crud(app_label, *model_names):
    return tuple(
        f"{app_label}.{action}_{model_name}"
        for model_name in model_names
        for action in ("add", "change", "delete")
    )


ACCESS_ADMIN = "wagtailadmin.access_admin"
ARRANGE_HOMEPAGE = "access_control.arrange_homepage"

ABILITIES = [
    Ability(
        "access_admin", "main", _("അഡ്മിനിൽ പ്രവേശിക്കാം"),
        (ACCESS_ADMIN,),
        help=_("ഇതില്ലാതെ ഈ പേജിലെ മറ്റൊന്നിനും ഫലമുണ്ടാകില്ല."),
    ),
    # ── Pages (the page sections themselves are PAGE_LEVELS below) ──────
    Ability(
        "arrange_homepage", "pages", _("ഹോംപേജ് ക്രമീകരിക്കാം"),
        (ARRANGE_HOMEPAGE,),
        help=_("ഹോംപേജ് ലേഔട്ട് തുറക്കാം. മറ്റ് പേജുകൾ എഡിറ്റ് ചെയ്യാൻ ഇത് പോരാ."),
    ),
    # ── Images and documents (levels are in MEDIA below) ────────────────
    Ability(
        "collections", "media", _("ശേഖരങ്ങൾ ഉണ്ടാക്കാം, എഡിറ്റ് ചെയ്യാം"),
        _crud("wagtailcore", "collection"),
        help=_("ചിത്രങ്ങളും ഡോക്യുമെന്റുകളും സൂക്ഷിക്കുന്ന ഫോൾഡറുകളാണ് ശേഖരങ്ങൾ."),
        kind=COLLECTION,
    ),
    # ── Content ─────────────────────────────────────────────────────────
    Ability(
        "topics_volumes", "content", _("വിഷയങ്ങളും വാല്യങ്ങളും"),
        _crud("issue", "topic", "volume"),
    ),
    Ability(
        "glossary", "content", _("പദാവലി"),
        _crud("glossary", "glossaryterm"),
    ),
    Ability(
        "archive_issues", "content", _("ആർക്കൈവ് ലക്കങ്ങൾ"),
        _crud("the_librarian", "archiveissue"),
        help=_("ആർക്കൈവ് തിരയലിലെ പഴയ ലക്കങ്ങൾ."),
    ),
    Ability(
        # On the public site: no paywall, every issue PDF (Icarus/access.py).
        "read_full_archive", "content", _("വരിസംഖ്യയില്ലാതെ മുഴുവൻ ആർക്കൈവും വായിക്കാം"),
        ("access_control.read_full_archive",),
    ),
    Ability(
        "editorial_board", "content", _("പത്രാധിപസമിതിയും ചരിത്രവും"),
        _crud("literati", "editorialboard", "editorialboardmembershiphistory"),
        help=_(
            "സമിതിയിൽ വരുത്തുന്ന മാറ്റം ആർക്ക് സ്റ്റാഫ് പദവി ലഭിക്കുമെന്നും ആരൊക്കെ "
            "എഡിറ്റർ, അസോസിയേറ്റ് എഡിറ്റർ, മാനേജിംഗ് എഡിറ്റർ, ബോർഡ് മെമ്പർ "
            "ഗ്രൂപ്പുകളിൽ ചേരുമെന്നും തീരുമാനിക്കും."
        ),
        sensitive=True,
    ),
    # ── Readers and responses ───────────────────────────────────────────
    Ability(
        "moderate_comments", "readers", _("അഭിപ്രായങ്ങൾ മോഡറേറ്റ് ചെയ്യാം"),
        _crud("kalapila", "comment"),
    ),
    Ability(
        "comment_settings", "readers", _("അഭിപ്രായ മോഡറേഷൻ ക്രമീകരണങ്ങൾ"),
        ("kalapila.change_commentsettings",),
        kind=SITE,
    ),
    Ability(
        "postbox", "readers", _("പോസ്റ്റ്ബോക്സ്"),
        _crud("postbox", "postbox"),
        help=_("വായനക്കാരുടെ പ്രതികരണ സന്ദേശങ്ങൾ."),
    ),
    Ability(
        "reader_accounts", "readers", _("വായനക്കാരുടെ അക്കൗണ്ടുകൾ"),
        _crud("reader", "readeruser"),
        help=_("എല്ലാ വായനക്കാരുടെയും വ്യക്തിഗത വിവരങ്ങൾ കാണാനും മാറ്റാനും കഴിയും."),
        sensitive=True,
    ),
    Ability(
        "payments", "readers", _("പേയ്‌മെന്റുകൾ"),
        _crud("reader", "paymentdetails"),
        help=_("വായനക്കാരുടെ പേയ്‌മെന്റ് രേഖകൾ."),
        sensitive=True,
    ),
    Ability(
        "subscription_history", "readers", _("വരിസംഖ്യ ചരിത്രം"),
        _crud("reader", "subscriptionhistory"),
        help=_("വായനക്കാരുടെ വരിസംഖ്യ രേഖകൾ."),
        sensitive=True,
    ),
    # ── Site setup ──────────────────────────────────────────────────────
    Ability(
        "header_footer", "site", _("ഹെഡറും ഫൂട്ടറും"),
        _crud("home", "siteheader", "sitefooter"),
    ),
    Ability(
        "site_theme", "site", _("സൈറ്റ് തീം"),
        ("home.change_sitethemesettings",),
        kind=SITE,
    ),
    Ability(
        "trial_mode", "site", _("ട്രയൽ മോഡ്"),
        ("home.change_trialmodesettings",),
        kind=SITE,
    ),
    Ability(
        "contact_settings", "site", _("ബന്ധപ്പെടാനുള്ള വിവരങ്ങൾ"),
        ("home.change_sitecontactsettings",),
    ),
    Ability(
        "redirects", "site", _("റീഡയറക്ടുകൾ"),
        _crud("wagtailredirects", "redirect"),
    ),
    Ability(
        "sites", "site", _("സൈറ്റുകളും ഡൊമെയ്‌നുകളും"),
        _crud("wagtailcore", "site"),
        help=_("ഇവിടെ തെറ്റായ മാറ്റം വരുത്തിയാൽ വെബ്സൈറ്റ് ലഭ്യമല്ലാതാകാം."),
        sensitive=True,
    ),
    Ability(
        "workflows", "site", _("അംഗീകാര പ്രക്രിയകൾ"),
        _crud("wagtailcore", "workflow", "task"),
        help=_("പ്രസിദ്ധീകരിക്കുന്നതിന് മുമ്പ് ആരാണ് പേജ് അംഗീകരിക്കേണ്ടത് എന്നത്."),
    ),
    # ── Reports ─────────────────────────────────────────────────────────
    Ability(
        "analytics", "reports", _("അനലിറ്റിക്സ്"),
        ("home.view_analytics",),
    ),
    Ability(
        "audit_log", "reports", _("ഓഡിറ്റ് ലോഗ്"),
        ("home.view_auditlog",),
        help=_("വായനക്കാരുടെ വ്യക്തിഗത വിവരങ്ങൾ ഇതിലുണ്ട്."),
        sensitive=True,
    ),
    # ── Administration ──────────────────────────────────────────────────
    Ability(
        "backups", "admin", _("ബാക്കപ്പുകൾ"),
        ("backups.manage_backups",),
        help=_("എല്ലാ വായനക്കാരുടെയും വ്യക്തിഗത വിവരങ്ങൾ ബാക്കപ്പുകളിലുണ്ട്."),
        sensitive=True,
    ),
    Ability(
        "remote_worker", "admin", _("റിമോട്ട് വർക്കർ ഓൺ/ഓഫ്"),
        ("the_librarian.change_librarianremoteingestsettings",),
        help=_("വർക്കറുടെ API കീകൾ സൂപ്പർയൂസർമാർക്ക് മാത്രം."),
    ),
    Ability(
        "manage_groups", "admin", _("ഗ്രൂപ്പുകൾ കൈകാര്യം ചെയ്യാം"),
        _crud("auth", "group"),
        help=_(
            "സ്വന്തമായി ചെയ്യാനാകുന്ന കാര്യങ്ങൾ മാത്രം ഉൾപ്പെടുത്തി ഗ്രൂപ്പുകൾ "
            "ഉണ്ടാക്കാനും ആളുകളെ ചേർക്കാനും കഴിയും. സൂപ്പർയൂസർമാർക്ക് മാത്രമേ ഇത് "
            "നൽകാനാകൂ."
        ),
        sensitive=True,
        superusers_only=True,
    ),
]

ABILITIES_BY_KEY = {ability.key: ability for ability in ABILITIES}

MANAGE_GROUPS_PERMISSIONS = frozenset(ABILITIES_BY_KEY["manage_groups"].permissions)


# ── Page sections ────────────────────────────────────────────────────────
# Each section row (a site's homepage, an Articles / Issues / Authors index)
# picks one level; Wagtail's page permissions pass down the page tree.

PAGE_LEVELS = [
    ("none", _("പ്രവേശനമില്ല"), frozenset()),
    ("own", _("സ്വന്തം കരട് എഴുതാം"), frozenset({"add_page"})),
    ("edit", _("എല്ലാം എഡിറ്റ് ചെയ്യാം"), frozenset({"add_page", "change_page"})),
    (
        "publish",
        _("എഡിറ്റ് ചെയ്ത് പ്രസിദ്ധീകരിക്കാം"),
        frozenset({"add_page", "change_page", "publish_page"}),
    ),
]
PAGE_LEVEL_CODENAMES = frozenset({"add_page", "change_page", "publish_page"})

PAGE_EXTRAS = [
    (
        "lock",
        _("പേജുകൾ ലോക്ക്/അൺലോക്ക് ചെയ്യാം"),
        _("മറ്റുള്ളവർ ലോക്ക് ചെയ്ത പേജുകൾ അൺലോക്ക് ചെയ്യുന്നതും ഉൾപ്പെടെ."),
        frozenset({"lock_page", "unlock_page"}),
    ),
    (
        "bulk_delete",
        _("ഒരു പേജും അതിനുള്ളിലെ എല്ലാം ഒന്നിച്ച് ഇല്ലാതാക്കാം"),
        None,
        frozenset({"bulk_delete_page"}),
    ),
]

WHOLE_SITE_LABEL = _("മുഴുവൻ സൈറ്റ്")
WHOLE_SITE_HELP = _("ലേഖനങ്ങളും ലക്കങ്ങളും ലേഖകരും ഉൾപ്പെടെ എല്ലാ പേജുകളും.")
PAGE_SECTIONS_HELP = _(
    '"മുഴുവൻ സൈറ്റ്" താഴെയുള്ള എല്ലാ വിഭാഗങ്ങൾക്കും ബാധകമാണ്; ഓരോ '
    "വിഭാഗത്തിലും അതിൽ കൂടുതൽ മാത്രമേ നൽകാനാകൂ."
)

# Index page types that get a row of their own, with the word shown beside
# the page's title.
PAGE_SECTION_TYPES = [
    ("articles", "ArticleIndexPage", _("ലേഖനങ്ങൾ")),
    ("issue", "IssueIndexPage", _("ലക്കങ്ങൾ")),
    ("literati", "AuthorIndexPage", _("ലേഖകർ")),
]


# ── Images and documents ─────────────────────────────────────────────────

@dataclass(frozen=True)
class MediaKind:
    key: str
    app_label: str
    model_name: str
    label: object

    def levels(self):
        """(value, label, permissions) in increasing order."""
        app, model = self.app_label, self.model_name
        return [
            ("none", _("പ്രവേശനമില്ല"), frozenset()),
            ("use", _("പേജുകളിൽ ഉപയോഗിക്കാം"), frozenset({f"{app}.choose_{model}"})),
            (
                "own",
                _("അപ്‌ലോഡ് ചെയ്യാം, സ്വന്തമായവ എഡിറ്റ് ചെയ്യാം"),
                frozenset({f"{app}.add_{model}", f"{app}.choose_{model}"}),
            ),
            (
                "all",
                _("എല്ലാം കൈകാര്യം ചെയ്യാം"),
                frozenset({
                    f"{app}.add_{model}",
                    f"{app}.change_{model}",
                    f"{app}.choose_{model}",
                }),
            ),
        ]

    @property
    def permissions(self):
        return self.levels()[-1][2]


MEDIA = [
    MediaKind("images", "wagtailimages", "image", _("ചിത്രങ്ങൾ")),
    MediaKind("documents", "wagtaildocs", "document", _("ഡോക്യുമെന്റുകൾ")),
]


# Global (group.permissions) permissions that Wagtail never consults: pages,
# images, documents and collections are only checked through their
# page / collection permission records.  Older Wagtail migrations gave the
# default Editors and Moderators groups some of these; they grant nothing,
# so they are left alone and never stop a group from being editable.
INERT_GLOBAL_APP_MODELS = {
    ("wagtailcore", "page"),
    ("wagtailcore", "collection"),
    ("wagtailimages", "image"),
    ("wagtaildocs", "document"),
}


def is_inert_global(permission_key):
    app_label, codename = permission_key.split(".", 1)
    model_name = codename.split("_", 1)[-1]
    return (app_label, model_name) in INERT_GLOBAL_APP_MODELS


# ── Shared wording ───────────────────────────────────────────────────────

ALL_SITES = _("എല്ലാ സൈറ്റുകളും")
ONLY_THESE_SITES = _("ഈ സൈറ്റുകൾ മാത്രം:")
ALL_COLLECTIONS = _("എല്ലാ ശേഖരങ്ങളും")
ONLY_THESE_COLLECTIONS = _("ഈ ശേഖരങ്ങൾ മാത്രം:")
PARTLY_ON = _("ഭാഗികം")
# What a page section gets from its site's "Whole site" row, e.g.
# "Edit all (from Whole site)".  %(level)s is a level or an extra.
FROM_WHOLE_SITE = _("%(level)s (മുഴുവൻ സൈറ്റിൽ നിന്ന്)")
# A collection ticked because a collection above it is: "(included in X)".
INCLUDED_IN = _("(%(name)s-ൽ ഉൾപ്പെടുന്നു)")
# "Sign in to the admin", ticked because something else on the screen is.
NEEDED = _("(ആവശ്യമാണ്)")
SENSITIVE = _("ജാഗ്രത")
