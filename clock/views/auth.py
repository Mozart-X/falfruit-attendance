"""Sign-in page.

Only exists to undo a name collision. `clock.context.site` publishes the
SiteSettings row as `site` for every template, but Django's own LoginView sets
`site` too:

    context.update({..., "site": get_current_site(self.request), ...})

A view's context beats a context processor, so on the sign-in page — and only
there — `site` was a RequestSite, which has `.name` and `.domain` and nothing
else. Django templates resolve a missing attribute to the empty string rather
than raising, so `{% if site.login_logo %}` was quietly false and
`{{ site.company_name }}` quietly blank: the sign-in page showed neither the
uploaded logo nor the company-name fallback nor the support note, and had never
shown them. Uploading a login logo in Site settings appeared to work and did
nothing.

Put our own object back. Any other view Django ships that sets `site`
(PasswordResetView, PasswordChangeView) needs the same mixin if it is ever
wired up.
"""
from django.contrib.auth.views import LoginView

from ..models import SiteSettings


class BrandedSiteMixin:
    """Restore `site` to the SiteSettings row after Django overwrites it."""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Read per request, not once at import: head office edits branding in
        # the admin and expects the sign-in page to follow without a restart.
        context["site"] = SiteSettings.load()
        return context


class BrandedLoginView(BrandedSiteMixin, LoginView):
    template_name = "clock/login.html"
