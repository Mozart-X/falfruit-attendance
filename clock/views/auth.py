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

from .. import throttle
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
    """The sign-in page, branded and gently rate-limited.

    The throttle is per source address, never per account — see clock/throttle.py
    for why. Head office is the account worth protecting: workers are additionally
    bound to one device, but a head-office login is the whole dashboard, every
    employee's phone number and photo, and all payroll.
    """
    template_name = "clock/login.html"

    def post(self, request, *args, **kwargs):
        wait = throttle.seconds_blocked(request)
        if wait:
            # Re-render the form rather than a bare 429: a worker who lands here
            # by accident needs a sentence they can act on, not a status code.
            return self.render_to_response(self.get_context_data(
                form=self.get_form(),
                throttled=f"Too many sign-in attempts. Wait about "
                          f"{wait // 60} minutes and try again."))
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        throttle.clear(self.request)
        return super().form_valid(form)

    def form_invalid(self, form):
        throttle.record_failure(self.request)
        return super().form_invalid(form)
