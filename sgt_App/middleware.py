class SecurityHeadersMiddleware:
    """
    Adds defense-in-depth HTTP security headers to every response.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        # Restrict browser features not used by this ERP
        response.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        )

        # Prevent cross-origin window hijacking
        response.setdefault("Cross-Origin-Opener-Policy", "same-origin")

        # Content Security Policy (allows self, Chart.js CDN, Google Fonts, data URIs)
        csp = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com data:; "
            "img-src 'self' data: blob:; "
            "connect-src 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self';"
        )
        response.setdefault("Content-Security-Policy", csp)

        # Hide server/framework fingerprinting where possible
        if "Server" in response:
            del response["Server"]

        # Ensure sensitive authenticated pages aren't cached by shared proxies
        if request.user.is_authenticated and not request.path.startswith("/static/"):
            response.setdefault("Cache-Control", "no-store, no-cache, must-revalidate, private")
            response.setdefault("Pragma", "no-cache")

        return response
