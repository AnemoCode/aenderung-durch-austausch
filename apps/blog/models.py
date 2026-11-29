from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.db.models import BooleanField, Count, Exists, ExpressionWrapper, OuterRef, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from taggit.managers import TaggableManager


class Topic(models.Model):
    title = models.CharField(max_length=200, verbose_name=_('Titel'))
    slug = models.SlugField(
        max_length=220,
        unique=True,
        blank=True,
        verbose_name=_('URL-Kürzel'),
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='topics',
        verbose_name=_('Autor'),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_published = models.BooleanField(default=False, verbose_name=_('Veröffentlicht'))
    legacy_post_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        unique=True,
        editable=False,
        help_text='PK des migrierten MVP-Posts (für Redirect-Backwards-Compat).',
    )
    tags = TaggableManager(blank=True, verbose_name=_('Tags'))

    class Meta:
        ordering = ['-created_at']
        verbose_name = _('Thema')
        verbose_name_plural = _('Themen')

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse('blog:topic_detail', kwargs={'slug': self.slug})

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.title, allow_unicode=False) or 'thema'
            slug = base
            counter = 1
            while Topic.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f'{base}-{counter}'
                counter += 1
            self.slug = slug
        super().save(*args, **kwargs)


class TopicPartQuerySet(models.QuerySet):
    def for_display(self, user=None):
        """Parts with their like count and, for a signed-in user, whether they
        liked or bookmarked each one. One query for any number of parts."""
        qs = self.prefetch_related('tags').annotate(likes_count=Count('likes', distinct=True))
        if user is not None and user.is_authenticated:
            qs = qs.annotate(
                user_liked=Exists(TopicPartLike.objects.filter(part=OuterRef('pk'), user=user)),
                user_bookmarked=Exists(Bookmark.objects.filter(part=OuterRef('pk'), user=user)),
            )
        return qs


class TopicPart(models.Model):
    topic = models.ForeignKey(
        Topic,
        on_delete=models.CASCADE,
        related_name='parts',
        verbose_name=_('Thema'),
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='topic_parts',
        verbose_name=_('Autor'),
    )
    heading = models.CharField(max_length=300, verbose_name=_('Unterüberschrift'))
    body = models.TextField(verbose_name=_('Inhalt'))
    order = models.PositiveIntegerField(default=0, verbose_name=_('Reihenfolge'))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    tags = TaggableManager(blank=True, verbose_name=_('Tags'))

    class Meta:
        ordering = ['order', 'created_at']
        verbose_name = _('Thementeil')
        verbose_name_plural = _('Thementeile')

    objects = TopicPartQuerySet.as_manager()

    def __str__(self):
        return f'{self.topic.title} — {self.heading}'


COMMENT_SORTS = ('top', 'new')
QUOTE_MAX_LENGTH = 500


class CommentQuerySet(models.QuerySet):
    def visible(self):
        """Comments that were not soft-deleted. Use this in every public view."""
        return self.filter(deleted_at__isnull=True)

    def for_display(self, user=None, sort='top'):
        """Visible comments with everything the comment list needs, in one query.

        Pinned comments always come first. "top" then sorts by likes and
        "new" by date, newest first.
        """
        from apps.accounts.models import MODERATOR_GROUP

        memberships = get_user_model().groups.through.objects.filter(
            user_id=OuterRef('author_id'), group__name=MODERATOR_GROUP,
        )
        qs = (
            self.visible()
            .select_related('author', 'reference_part', 'reference_comment__author')
            .annotate(
                likes_count=Count('likes', distinct=True),
                from_moderator=ExpressionWrapper(
                    Q(author__is_staff=True) | Q(Exists(memberships)),
                    output_field=BooleanField(),
                ),
            )
        )
        if user is not None and user.is_authenticated:
            qs = qs.annotate(
                user_liked=Exists(
                    CommentLike.objects.filter(comment=OuterRef('pk'), user=user)
                ),
                user_bookmarked=Exists(
                    Bookmark.objects.filter(comment=OuterRef('pk'), user=user)
                ),
            )
        if sort == 'new':
            return qs.order_by('-is_pinned', '-created_at')
        return qs.order_by('-is_pinned', '-likes_count', '-created_at')


class Comment(models.Model):
    topic = models.ForeignKey(
        Topic,
        on_delete=models.CASCADE,
        related_name='comments',
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='comments',
    )
    body = models.TextField(verbose_name=_('Kommentar'))
    created_at = models.DateTimeField(auto_now_add=True)
    deleted_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Gelöscht am'))
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='comments_deleted',
        verbose_name=_('Gelöscht von'),
    )
    is_pinned = models.BooleanField(default=False, verbose_name=_('Angepinnt'))
    pinned_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Angepinnt am'))
    pinned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='comments_pinned',
        verbose_name=_('Angepinnt von'),
    )
    # A comment can quote either a topic part or another comment, never both.
    reference_part = models.ForeignKey(
        TopicPart,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='quoting_comments',
        verbose_name=_('Bezug auf Thementeil'),
    )
    reference_comment = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='replies',
        verbose_name=_('Antwort auf Kommentar'),
    )
    quoted_text = models.CharField(
        max_length=QUOTE_MAX_LENGTH, blank=True, verbose_name=_('Zitierter Text'),
    )

    objects = CommentQuerySet.as_manager()

    class Meta:
        ordering = ['created_at']
        verbose_name = _('Kommentar')
        verbose_name_plural = _('Kommentare')
        permissions = [('pin_comment', _('Kann Kommentare anpinnen'))]
        constraints = [
            models.CheckConstraint(
                condition=Q(reference_part__isnull=True) | Q(reference_comment__isnull=True),
                name='comment_at_most_one_reference',
            ),
        ]

    def __str__(self):
        return f'{self.author.name} → {self.topic.title}'

    def soft_delete(self, by):
        self.deleted_at = timezone.now()
        self.deleted_by = by
        self.save(update_fields=['deleted_at', 'deleted_by'])

    def restore(self):
        self.deleted_at = None
        self.deleted_by = None
        self.save(update_fields=['deleted_at', 'deleted_by'])

    def toggle_pin(self, by):
        self.is_pinned = not self.is_pinned
        self.pinned_at = timezone.now() if self.is_pinned else None
        self.pinned_by = by if self.is_pinned else None
        self.save(update_fields=['is_pinned', 'pinned_at', 'pinned_by'])


class CommentLike(models.Model):
    """A like on a comment. Its own table, not a generic FK, so it is easy to index."""

    comment = models.ForeignKey(
        Comment,
        on_delete=models.CASCADE,
        related_name='likes',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='comment_likes',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['comment', 'user'], name='unique_comment_like'),
        ]
        verbose_name = _('Gefällt mir (Kommentar)')
        verbose_name_plural = _('Gefällt mir (Kommentare)')

    def __str__(self):
        return f'{self.user.name} → {self.comment_id}'


class Like(models.Model):
    topic = models.ForeignKey(
        Topic,
        on_delete=models.CASCADE,
        related_name='likes',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='likes',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [('topic', 'user')]
        verbose_name = _('Gefällt mir')
        verbose_name_plural = _('Gefällt mir')

    def __str__(self):
        return f'{self.user.name} → {self.topic.title}'


class TopicPartLike(models.Model):
    part = models.ForeignKey(
        TopicPart,
        on_delete=models.CASCADE,
        related_name='likes',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='topic_part_likes',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['part', 'user'], name='unique_topic_part_like'),
        ]
        verbose_name = _('Gefällt mir (Thementeil)')
        verbose_name_plural = _('Gefällt mir (Thementeile)')

    def __str__(self):
        return f'{self.user.name} → {self.part_id}'


BOOKMARK_KINDS = ('topic', 'part', 'comment')


class Bookmark(models.Model):
    """Something a user saved to their private list. Exactly one of the three
    targets is set. Nobody but the user ever sees these."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='bookmarks',
    )
    topic = models.ForeignKey(
        Topic, on_delete=models.CASCADE, null=True, blank=True, related_name='bookmarks',
    )
    part = models.ForeignKey(
        TopicPart, on_delete=models.CASCADE, null=True, blank=True, related_name='bookmarks',
    )
    comment = models.ForeignKey(
        Comment, on_delete=models.CASCADE, null=True, blank=True, related_name='bookmarks',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(topic__isnull=False, part__isnull=True, comment__isnull=True)
                    | Q(topic__isnull=True, part__isnull=False, comment__isnull=True)
                    | Q(topic__isnull=True, part__isnull=True, comment__isnull=False)
                ),
                name='bookmark_exactly_one_target',
            ),
            models.UniqueConstraint(
                fields=['user', 'topic'], condition=Q(topic__isnull=False),
                name='unique_bookmark_topic',
            ),
            models.UniqueConstraint(
                fields=['user', 'part'], condition=Q(part__isnull=False),
                name='unique_bookmark_part',
            ),
            models.UniqueConstraint(
                fields=['user', 'comment'], condition=Q(comment__isnull=False),
                name='unique_bookmark_comment',
            ),
        ]
        verbose_name = _('Merkliste-Eintrag')
        verbose_name_plural = _('Merkliste')

    def __str__(self):
        kind = next(k for k in BOOKMARK_KINDS if getattr(self, f'{k}_id'))
        return f'{self.user.name} → {kind} {getattr(self, f"{kind}_id")}'
