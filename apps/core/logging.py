"""Ensure FIN and secrets are never included in error reports or logs (SEC-3)."""

from django.views.debug import SafeExceptionReporterFilter


class SafeFinExceptionReporterFilter(SafeExceptionReporterFilter):
    SENSITIVE_KEYS = frozenset({
        "fin", "fin_encrypted", "fin_hash",
        "password", "password1", "password2",
        "code", "totp_secret_encrypted", "totp_recovery_hashes",
    })

    def get_post_parameters(self, request):
        params = super().get_post_parameters(request)
        if hasattr(params, "copy"):
            params = params.copy()
            for key in list(params.keys()):
                if key.lower() in self.SENSITIVE_KEYS:
                    params[key] = self.cleansed_substitute
        return params
