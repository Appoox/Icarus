"""
The Groups screen's form: plain-language abilities instead of Wagtail's
permission grid.

Each ability becomes one control.  Only controls the person actually changed
are applied, so a value the screen can only show as "Partly on" is kept as it
is until someone picks a real value for it.  The result is checked record by
record against what the signed-in user can do themselves (``state.Holder``)
before anything is saved.
"""
from django import forms
from django.contrib.auth.models import Group
from django.utils.translation import gettext_lazy as _
from wagtail.models import Collection, Site
from wagtail.users.forms import GroupForm

from . import values as v
from .abilities import (
    ABILITIES,
    ALL_COLLECTIONS,
    ALL_SITES,
    COLLECTION,
    GLOBAL,
    MANAGE_GROUPS_PERMISSIONS,
    MEDIA,
    ONLY_THESE_COLLECTIONS,
    ONLY_THESE_SITES,
    PAGE_EXTRAS,
    PAGE_LEVELS,
    PAGE_SECTIONS_HELP,
    PARTLY_ON,
    SECTIONS,
    SITE,
)
from .state import COLLECTION as COLLECTION_RECORD
from .state import GLOBAL as GLOBAL_RECORD
from .state import PAGE as PAGE_RECORD
from .state import SITE as SITE_RECORD
from .state import AccessState, Holder, board_role_for

NOT_YOURS = _("ഇത് നിങ്ങൾക്കില്ലാത്തതിനാൽ മാറ്റാനാവില്ല.")
SUPERUSERS_ONLY = _('"ഗ്രൂപ്പുകൾ കൈകാര്യം ചെയ്യാം" നൽകാൻ സൂപ്പർയൂസർമാർക്ക് മാത്രമേ കഴിയൂ.')
ONLY_WHAT_YOU_CAN = _("നിങ്ങൾക്ക് സ്വയം ചെയ്യാനാകുന്നത് മാത്രമേ നൽകാനാകൂ.")
NAME_LOCKED = _("ഈ പേര് ഒരു സമിതി പദവിയുമായി ബന്ധിപ്പിച്ചിരിക്കുന്നതിനാൽ മാറ്റാനാവില്ല.")
NO_ACCESS = PAGE_LEVELS[0][1]
KEEP = "keep"


class Row:
    """One line on the screen: an ability, a page section or an image/document kind."""

    def __init__(self, form, kind, name, label, help_text=None, sensitive=False):
        self.form = form
        self.kind = kind  # "toggle", "scoped", "page" or "media"
        self.name = name
        self.label = label
        self.help = help_text
        self.sensitive = sensitive
        self.partial = False
        self.reason = None
        self.extras = []  # page rows: [(name, label, help, partial)]
        self.kind_label = None

    def _bound(self, suffix=""):
        name = self.name + suffix
        return self.form[name] if name in self.form.fields else None

    @property
    def field(self):
        return self._bound()

    @property
    def touched(self):
        return self._bound("__touched")

    @property
    def scope(self):
        return self._bound("__scope")

    @property
    def targets(self):
        return self._bound("__targets")

    @property
    def extra_fields(self):
        return [
            {
                "field": self.form[name],
                "touched": self.form[name + "__touched"] if partial else None,
                "label": label,
                "help": help_text,
                "partial": partial,
            }
            for name, label, help_text, partial in self.extras
        ]


class Section:
    def __init__(self, key, label, help_text=None):
        self.key = key
        self.label = label
        self.help = help_text
        self.rows = []


class GroupAccessForm(forms.ModelForm):
    class Meta:
        model = Group
        fields = ["name"]

    def __init__(self, *args, for_user, read_only=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.for_user = for_user
        self.holder = Holder(for_user)
        self.read_only = read_only

        self.original_state = AccessState.for_group(self.instance)
        # Shown as if the top-of-tree page permissions sat on each site's
        # homepage: the same access, but each "Whole site" row tells the truth.
        self.display_state = self.original_state.copy()
        self.display_state.spread_root_page_permissions()

        self.sites = list(Site.objects.order_by("-is_default_site", "hostname"))
        self.collections = list(Collection.objects.order_by("path"))
        self.root_collection_id = v.root_collection_id()
        self.page_rows = v.page_section_rows()
        self.board_role = board_role_for(self.instance) if self.instance.pk else None

        self.fields["name"].label = _("ഗ്രൂപ്പിന്റെ പേര്")
        if self.board_role:
            self.fields["name"].disabled = True
            self.fields["name"].help_text = NAME_LOCKED

        self.main_row = None
        self.sections = []
        self._build()

        if read_only:
            for field in self.fields.values():
                field.disabled = True
            # The notice at the top already says why nothing can be changed.
            for row in self._all_rows():
                row.reason = None

        self.summary = v.summary(self.display_state, self.page_rows, self.root_collection_id)

    # ── Building the controls ────────────────────────────────────────────

    def _covers(self, records):
        return self.holder.covers_all(records)

    def _add_toggle(self, row, initial, partial):
        self.fields[row.name] = forms.BooleanField(required=False, initial=initial)
        if partial:
            row.partial = True
            self.fields[row.name + "__touched"] = forms.CharField(
                required=False, widget=forms.HiddenInput
            )

    def _global_row(self, ability):
        row = Row(self, "toggle", f"ab__{ability.key}", ability.label, ability.help, ability.sensitive)
        value = v.global_value(self.display_state, ability)
        self._add_toggle(row, value == v.ON, value == v.PARTIAL)
        if ability.superusers_only and not self.holder.is_superuser:
            row.reason = SUPERUSERS_ONLY
        elif not self._covers({(GLOBAL_RECORD, None, p) for p in ability.permissions}):
            row.reason = NOT_YOURS
        if row.reason:
            self.fields[row.name].disabled = True
        return row

    def _scoped_row(self, ability, record_kind, objects, mode, ids, all_label, some_label):
        """A site or collection ability: off, everywhere, or only on some."""
        row = Row(self, "scoped", f"ab__{ability.key}", ability.label, ability.help, ability.sensitive)
        everywhere_id = None if record_kind == SITE_RECORD else self.root_collection_id

        def covered(obj_id):
            if record_kind == SITE_RECORD:
                return self._covers({(SITE_RECORD, obj_id, p) for p in ability.permissions})
            return self._covers({(COLLECTION_RECORD, obj_id, p) for p in ability.permissions})

        can_all = (
            self._covers({(GLOBAL_RECORD, None, p) for p in ability.permissions})
            if record_kind == SITE_RECORD
            else covered(everywhere_id)
        )
        offered = [obj for obj in objects if covered(obj.pk) or obj.pk in ids]

        if len(objects) <= 1:
            # One site / one collection: a plain tick-box, on = everywhere.
            row.kind = "toggle"
            self._add_toggle(row, mode in (v.ALL, v.SOME), mode == v.PARTIAL)
            if not (can_all or offered):
                row.reason = NOT_YOURS
                self.fields[row.name].disabled = True
            return row

        choices = []
        if mode == v.PARTIAL:
            row.partial = True
            choices.append((KEEP, PARTLY_ON))
        choices.append((v.OFF, NO_ACCESS))
        if can_all or mode == v.ALL:
            choices.append((v.ALL, all_label))
        if offered:
            choices.append((v.SOME, some_label))
        self.fields[row.name] = forms.ChoiceField(
            choices=choices,
            initial=KEEP if mode == v.PARTIAL else mode,
            widget=forms.RadioSelect,
        )
        self.fields[row.name + "__targets"] = forms.TypedMultipleChoiceField(
            choices=[(obj.pk, str(obj)) for obj in offered],
            coerce=int,
            required=False,
            initial=sorted(ids),
            widget=forms.CheckboxSelectMultiple,
        )
        if len(choices) == 1 + (1 if row.partial else 0):
            row.reason = NOT_YOURS
            self.fields[row.name].disabled = True
            self.fields[row.name + "__targets"].disabled = True
        return row

    def _page_row(self, page_row):
        page_id = page_row.page.pk
        row = Row(self, "page", f"pg__{page_id}", page_row.label, page_row.help)
        row.kind_label = None if page_row.whole_site else page_row.kind_label
        level = v.page_level(self.display_state, page_id)

        choices = []
        if level == v.PARTIAL:
            row.partial = True
            choices.append((KEEP, PARTLY_ON))
        for key, label, codenames in PAGE_LEVELS:
            if key == level or self._covers({(PAGE_RECORD, page_id, c) for c in codenames}):
                choices.append((key, label))
        self.fields[row.name] = forms.ChoiceField(
            choices=choices, initial=KEEP if level == v.PARTIAL else level
        )
        if len(choices) == 1:
            row.reason = NOT_YOURS
            self.fields[row.name].disabled = True

        for extra_key, label, help_text, codenames in PAGE_EXTRAS:
            name = f"{row.name}__{extra_key}"
            value = v.page_extra(self.display_state, page_id, codenames)
            partial = value == v.PARTIAL
            self.fields[name] = forms.BooleanField(required=False, initial=value == v.ON)
            if partial:
                self.fields[name + "__touched"] = forms.CharField(
                    required=False, widget=forms.HiddenInput
                )
            if not self._covers({(PAGE_RECORD, page_id, c) for c in codenames}):
                self.fields[name].disabled = True
            row.extras.append((name, label, help_text, partial))
        return row

    def _media_row(self, kind):
        row = Row(self, "media", f"md__{kind.key}", kind.label)
        level, mode, ids = v.media_value(self.display_state, kind, self.root_collection_id)

        def covers_level(perms, collection_id):
            return self._covers({(COLLECTION_RECORD, collection_id, p) for p in perms})

        choices = []
        if level == v.PARTIAL:
            row.partial = True
            choices.append((KEEP, PARTLY_ON))
        for key, label, perms in kind.levels():
            if key == level or any(covers_level(perms, c.pk) for c in self.collections):
                choices.append((key, label))
        self.fields[row.name] = forms.ChoiceField(
            choices=choices, initial=KEEP if level == v.PARTIAL else level
        )
        if len(choices) == 1:
            row.reason = NOT_YOURS
            self.fields[row.name].disabled = True

        if len(self.collections) > 1:
            self.fields[row.name + "__scope"] = forms.ChoiceField(
                choices=[(v.ALL, ALL_COLLECTIONS), (v.SOME, ONLY_THESE_COLLECTIONS)],
                initial=v.SOME if mode == v.SOME else v.ALL,
                widget=forms.RadioSelect,
            )
            self.fields[row.name + "__targets"] = forms.TypedMultipleChoiceField(
                choices=[(c.pk, str(c)) for c in self.collections],
                coerce=int,
                required=False,
                initial=sorted(ids),
                widget=forms.CheckboxSelectMultiple,
            )
        return row

    def _build(self):
        by_section = {}
        for ability in ABILITIES:
            by_section.setdefault(ability.section, []).append(ability)

        def ability_row(ability):
            if ability.kind == GLOBAL:
                return self._global_row(ability)
            if ability.kind == SITE:
                mode, ids = v.site_value(self.display_state, ability)
                return self._scoped_row(
                    ability, SITE_RECORD, self.sites, mode, ids, ALL_SITES, ONLY_THESE_SITES
                )
            mode, ids = v.collection_value(self.display_state, ability, self.root_collection_id)
            return self._scoped_row(
                ability, COLLECTION_RECORD, self.collections, mode, ids,
                ALL_COLLECTIONS, ONLY_THESE_COLLECTIONS,
            )

        (self.main_row,) = [ability_row(a) for a in by_section.get("main", [])]
        for key, label in SECTIONS:
            section = Section(key, label, PAGE_SECTIONS_HELP if key == "pages" else None)
            if key == "pages":
                section.rows.extend(self._page_row(r) for r in self.page_rows)
            if key == "media":
                section.rows.extend(self._media_row(kind) for kind in MEDIA)
            section.rows.extend(ability_row(a) for a in by_section.get(key, []))
            self.sections.append(section)

    def _all_rows(self):
        yield self.main_row
        for section in self.sections:
            yield from section.rows

    # ── Validation ───────────────────────────────────────────────────────

    def clean_name(self):
        name = self.cleaned_data["name"]
        if Group.objects.exclude(pk=self.instance.pk).filter(name=name).exists():
            # Wagtail's own wording, already translated in both languages.
            raise forms.ValidationError(GroupForm.error_messages["duplicate_name"])
        return name

    def _changed(self, name):
        return name in self.changed_data

    def _touched(self, name):
        """A "Partly on" tick-box the person actually clicked (see group_editor.js)."""
        touched_name = name + "__touched"
        return touched_name in self.fields and self.cleaned_data.get(touched_name) == "1"

    def _toggle_applies(self, name):
        if self.fields[name].disabled:
            return False
        return self._changed(name) or self._touched(name)

    def _apply(self, state):
        data = self.cleaned_data
        for ability in ABILITIES:
            name = f"ab__{ability.key}"
            field = self.fields[name]
            if field.disabled:
                continue
            if isinstance(field, forms.BooleanField):
                if not self._toggle_applies(name):
                    continue
                on = data.get(name)
                if ability.kind == GLOBAL:
                    v.set_global(state, ability, on)
                elif ability.kind == SITE:
                    v.set_site(state, ability, v.ALL if on else v.OFF)
                else:
                    v.set_collection(
                        state, ability, v.ALL if on else v.OFF, (), self.root_collection_id
                    )
                continue
            # Scoped choice: off / everywhere / only some.
            if not (self._changed(name) or self._changed(name + "__targets")):
                continue
            mode = data.get(name)
            if mode == KEEP:
                continue
            targets = data.get(name + "__targets") or []
            if mode == v.SOME and not targets:
                mode = v.OFF
            if ability.kind == SITE:
                v.set_site(state, ability, mode, targets)
            else:
                v.set_collection(state, ability, mode, targets, self.root_collection_id)

        for page_row in self.page_rows:
            page_id = page_row.page.pk
            name = f"pg__{page_id}"
            level = data.get(name)
            if self._changed(name) and level not in (None, KEEP) and not self.fields[name].disabled:
                v.set_page_level(state, page_id, level)
            for extra_key, _label, _help, codenames in PAGE_EXTRAS:
                extra_name = f"{name}__{extra_key}"
                if self._toggle_applies(extra_name):
                    v.set_page_extra(state, page_id, codenames, data.get(extra_name))

        for kind in MEDIA:
            name = f"md__{kind.key}"
            if self.fields[name].disabled:
                continue
            if not any(
                self._changed(n) for n in (name, name + "__scope", name + "__targets")
            ):
                continue
            level = data.get(name)
            if level == KEEP:
                continue
            mode = data.get(name + "__scope", v.ALL)
            targets = data.get(name + "__targets") or []
            if mode == v.SOME and not targets:
                level = "none"
            v.set_media(state, kind, level, mode, targets, self.root_collection_id)

    def clean(self):
        cleaned_data = super().clean()
        if self.read_only:
            raise forms.ValidationError(NOT_YOURS)
        if self.errors:
            return cleaned_data

        pages_changed = any(
            self._changed(name) or self._touched(name)
            for name in self.fields
            if name.startswith("pg__")
        )
        # Once a page row changes, save the "Whole site" rows as shown.
        state = (self.display_state if pages_changed else self.original_state).copy()
        self._apply(state)
        state.drop_empty()

        if not self.holder.is_superuser:
            added = state.records() - self.original_state.records()
            if any(kind == GLOBAL_RECORD and perm in MANAGE_GROUPS_PERMISSIONS
                   for kind, _id, perm in added):
                raise forms.ValidationError(SUPERUSERS_ONLY)
            if not self.holder.covers_all(added):
                raise forms.ValidationError(ONLY_WHAT_YOU_CAN)

        self.new_state = state
        return cleaned_data

    def save(self, commit=True):
        group = super().save(commit=commit)
        if commit:
            self.new_state.save_to(group)
        return group
