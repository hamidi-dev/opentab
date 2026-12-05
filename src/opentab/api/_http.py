"""One HTTPS GET for the usage endpoints that never follows a redirect.

urllib's default redirect handler copies every header, Authorization included, to
whatever host a 3xx names, even over plain HTTP. The usage endpoints never redirect,
so any redirect is answered as an HTTP error and the bearer token stays put.
"""

from __future__ import annotations

import urllib.request


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None  # the 3xx surfaces as HTTPError(code)


_OPENER = urllib.request.build_opener(_NoRedirect)


def urlopen(request: urllib.request.Request, timeout: float):
    return _OPENER.open(request, timeout=timeout)
