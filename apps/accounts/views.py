from django.contrib import messages
from django.contrib.auth import login, update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _

from .forms import EmailLoginForm, ProfileForm, RegistrationForm
from .middleware import BAN_SESSION_KEY, send_to_banned_page
from .models import UserBan


class LoginView(auth_views.LoginView):
    """Email login that turns banned users away before signing them in."""

    template_name = 'accounts/login.html'
    authentication_form = EmailLoginForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        ban = form.get_user().active_ban()
        if ban is not None:
            return send_to_banned_page(self.request, ban)
        return super().form_valid(form)


def banned(request):
    """Tells a banned user why and until when. Without a current ban in the
    session there is nothing to show, so we send them to the login page."""
    ban = (
        UserBan.objects.active()
        .filter(pk=request.session.get(BAN_SESSION_KEY))
        .first()
    )
    if ban is None:
        request.session.pop(BAN_SESSION_KEY, None)
        return redirect('accounts:login')
    return render(request, 'accounts/banned.html', {'ban': ban})


def register(request):
    if request.user.is_authenticated:
        return redirect('blog:index')
    if request.method == 'POST':
        form = RegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            return redirect('blog:index')
    else:
        form = RegistrationForm()
    return render(request, 'accounts/register.html', {'form': form})


@login_required
def profile(request):
    """Profile page where users view and edit their account details.

    Two independent sections post back to this view, distinguished by a
    hidden ``form_type`` field: ``profile`` (name/email) and ``password``.
    """
    profile_form = ProfileForm(instance=request.user)
    password_form = PasswordChangeForm(request.user)

    if request.method == 'POST':
        form_type = request.POST.get('form_type')
        if form_type == 'profile':
            profile_form = ProfileForm(request.POST, instance=request.user)
            if profile_form.is_valid():
                profile_form.save()
                messages.success(request, _('Deine Angaben wurden gespeichert.'))
                return redirect('accounts:profile')
        elif form_type == 'password':
            password_form = PasswordChangeForm(request.user, request.POST)
            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(request, user)
                messages.success(request, _('Dein Passwort wurde geändert.'))
                return redirect('accounts:profile')

    return render(
        request,
        'accounts/profile.html',
        {'profile_form': profile_form, 'password_form': password_form},
    )
