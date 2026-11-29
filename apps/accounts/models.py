from django.conf import settings
from django.contrib.auth.models import (
    AbstractBaseUser,
    BaseUserManager,
    PermissionsMixin,
)
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _

MODERATOR_GROUP = 'Moderator'


class UserManager(BaseUserManager):
    def create_user(self, email, name, password=None, **extra_fields):
        if not email:
            raise ValueError(_('Eine E-Mail-Adresse ist erforderlich.'))
        email = self.normalize_email(email)
        user = self.model(email=email, name=name, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, name, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        return self.create_user(email, name, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    email = models.EmailField(unique=True, verbose_name=_('E-Mail-Adresse'))
    name = models.CharField(max_length=255, verbose_name=_('Name'))
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['name']

    objects = UserManager()

    class Meta:
        verbose_name = _('Benutzer')
        verbose_name_plural = _('Benutzer')

    def __str__(self):
        return self.email

    def get_full_name(self):
        return self.name

    def get_short_name(self):
        return self.name

    def active_ban(self):
        """Return the ban that applies right now, or None."""
        return self.bans.active().order_by('-starts_at').first()

    @cached_property
    def is_moderator(self):
        """Staff and members of the Moderator group can moderate."""
        return self.is_staff or self.groups.filter(name=MODERATOR_GROUP).exists()

    @property
    def initials(self):
        """Returns up to two initials from the display name (e.g. 'John Doe' → 'JD')."""
        parts = self.name.split()
        if len(parts) >= 2:
            return (parts[0][0] + parts[-1][0]).upper()
        return self.name[:2].upper()


class UserBanQuerySet(models.QuerySet):
    def active(self, now=None):
        """Bans that have started, have not ended and were not lifted."""
        now = now or timezone.now()
        return self.filter(
            Q(ends_at__isnull=True) | Q(ends_at__gt=now),
            starts_at__lte=now,
            lifted_at__isnull=True,
        )


class UserBan(models.Model):
    """A temporary or permanent ban. Lifting a ban keeps the row as history."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='bans',
        verbose_name=_('Benutzer'),
    )
    banned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='bans_issued',
        verbose_name=_('Gesperrt von'),
    )
    reason = models.TextField(verbose_name=_('Grund'))
    starts_at = models.DateTimeField(default=timezone.now, verbose_name=_('Beginn'))
    ends_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Ende'),
        help_text=_('Leer lassen für eine dauerhafte Sperre.'),
    )
    lifted_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Aufgehoben am'))
    lifted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='bans_lifted',
        verbose_name=_('Aufgehoben von'),
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = UserBanQuerySet.as_manager()

    class Meta:
        ordering = ['-created_at']
        verbose_name = _('Sperre')
        verbose_name_plural = _('Sperren')

    def __str__(self):
        return f'{self.user} ({self.starts_at:%d.%m.%Y})'

    @property
    def is_permanent(self):
        return self.ends_at is None

    def lift(self, by):
        self.lifted_at = timezone.now()
        self.lifted_by = by
        self.save(update_fields=['lifted_at', 'lifted_by'])
