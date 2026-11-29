from django.contrib.auth import logout
from django.shortcuts import redirect

BAN_SESSION_KEY = 'ban_id'


def send_to_banned_page(request, ban):
    """Log the user out and show them why. The ban id goes into the new,
    anonymous session, so the page can show reason and end date without
    putting either in the URL."""
    logout(request)
    request.session[BAN_SESSION_KEY] = ban.pk
    return redirect('accounts:banned')


class BanMiddleware:
    """Logs out a signed-in user as soon as they have an active ban."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated:
            ban = user.active_ban()
            if ban is not None:
                return send_to_banned_page(request, ban)
        return self.get_response(request)
