from datetime import timedelta

from django import forms
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import UserBan

PERMANENT = 'permanent'
DURATION_CHOICES = [
    ('1', _('1 Tag')),
    ('7', _('7 Tage')),
    ('30', _('30 Tage')),
    (PERMANENT, _('Dauerhaft')),
]


class BanForm(forms.Form):
    email = forms.EmailField(label=_('E-Mail-Adresse'))
    reason = forms.CharField(
        label=_('Grund'),
        widget=forms.Textarea(attrs={'rows': 3}),
        help_text=_('Die gesperrte Person sieht diesen Text.'),
    )
    duration = forms.ChoiceField(label=_('Dauer'), choices=DURATION_CHOICES, initial='7')

    def __init__(self, *args, moderator, **kwargs):
        super().__init__(*args, **kwargs)
        self.moderator = moderator
        for field in self.fields.values():
            field.widget.attrs['class'] = 'lilac-input w-full px-4 py-2 text-sm'

    def clean_email(self):
        email = self.cleaned_data['email']
        user = get_user_model().objects.filter(email__iexact=email).first()
        if user is None:
            raise forms.ValidationError(_('Es gibt kein Konto mit dieser E-Mail-Adresse.'))
        if user == self.moderator:
            raise forms.ValidationError(_('Du kannst dich nicht selbst sperren.'))
        # Otherwise a moderator could lock the admins out of the site.
        if user.is_staff:
            raise forms.ValidationError(_('Admins können hier nicht gesperrt werden.'))
        if user.active_ban() is not None:
            raise forms.ValidationError(_('Dieses Konto ist bereits gesperrt.'))
        self.banned_user = user
        return email

    def save(self):
        duration = self.cleaned_data['duration']
        now = timezone.now()
        ends_at = None if duration == PERMANENT else now + timedelta(days=int(duration))
        return UserBan.objects.create(
            user=self.banned_user,
            banned_by=self.moderator,
            reason=self.cleaned_data['reason'],
            starts_at=now,
            ends_at=ends_at,
        )
