from wagtail.users.views import users as wagtail_users
from wagtail.users.views.users import UserViewSet as WagtailUserViewSet

# Import the full implementations from forms.py.
# The old names (CustomUserCreationForm / CustomUserEditForm) matched stubs in
# wagtail_hooks.py that had no implementation — those stubs have been removed.
from .forms import CustomWagtailUserCreationForm, CustomWagtailUserEditForm


class _ForUserMixin:
    """Tell the form who is editing, so its Roles tab offers only what they may give."""

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["for_user"] = self.request.user
        return kwargs


class ReaderUserCreateView(_ForUserMixin, wagtail_users.CreateView):
    pass


class ReaderUserEditView(_ForUserMixin, wagtail_users.EditView):
    pass


class ReaderUserViewSet(WagtailUserViewSet):
    add_view_class = ReaderUserCreateView
    edit_view_class = ReaderUserEditView

    def get_form_class(self, for_update=False):
        if for_update:
            return CustomWagtailUserEditForm
        return CustomWagtailUserCreationForm