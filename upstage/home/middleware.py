from django.conf import settings
from django.http import HttpResponseRedirect
from django.urls import reverse


class OldSiteRedirectMiddleware:
    """
    The old website's address (settings.OLD_SITE_HOSTS) points at this server too: every request for it, whatever the
    address, goes to the "we have moved" page of the new site (settings.NEW_SITE_URL), which shows the new address and
    takes the visitor there. It has to be the new site's full address: a link to the home page would stay on the old name.
    It is the first middleware, so nothing else (login, the sandbox gate) gets in the way. The redirect is temporary (302).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # The host as sent, without a port: not request.get_host(), which refuses a host that is not allowed.
        host = request.META.get("HTTP_HOST", "").rsplit(":", 1)[0].lower().rstrip(".")
        if host and host in settings.OLD_SITE_HOSTS:
            return HttpResponseRedirect(settings.NEW_SITE_URL.rstrip("/") + reverse("moved"))
        return self.get_response(request)
