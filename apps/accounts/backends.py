from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

from .validators import normalize_gmail


class EmailBackend(ModelBackend):
    """Authenticate with Gmail + password."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        User = get_user_model()
        email = (username or kwargs.get("email") or "").strip().lower()
        if not email or password is None:
            return None
        if email.endswith("@gmail.com"):
            user = User.objects.filter(email_normalized=normalize_gmail(email)).first()
        else:
            user = User.objects.filter(email=email).first()
        if user is None:
            User().set_password(password)  # constant-ish timing
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
