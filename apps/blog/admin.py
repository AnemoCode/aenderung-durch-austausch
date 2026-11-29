from django.contrib import admin
from django.utils.translation import gettext_lazy as _

from .models import Comment, CommentLike, Like, Topic, TopicPart, TopicPartLike


class TopicPartInline(admin.StackedInline):
    model = TopicPart
    extra = 1
    fields = ['order', 'author', 'heading', 'body', 'tags']
    ordering = ['order']


@admin.register(Topic)
class TopicAdmin(admin.ModelAdmin):
    list_display = ['title', 'slug', 'author', 'is_published', 'created_at']
    list_filter = ['is_published', 'author', 'tags']
    search_fields = ['title', 'slug', 'tags__name']
    ordering = ['-created_at']
    prepopulated_fields = {'slug': ('title',)}
    readonly_fields = ['created_at', 'updated_at']
    inlines = [TopicPartInline]


@admin.register(TopicPart)
class TopicPartAdmin(admin.ModelAdmin):
    list_display = ['topic', 'order', 'heading', 'author', 'created_at']
    list_filter = ['topic', 'author', 'tags']
    search_fields = ['heading', 'body', 'topic__title', 'author__name', 'tags__name']
    ordering = ['topic', 'order']


class DeletedFilter(admin.SimpleListFilter):
    title = _('Gelöscht')
    parameter_name = 'deleted'

    def lookups(self, request, model_admin):
        return [('yes', _('Ja')), ('no', _('Nein'))]

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.filter(deleted_at__isnull=False)
        if self.value() == 'no':
            return queryset.filter(deleted_at__isnull=True)
        return queryset


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    """Shows every comment, soft-deleted ones included, so they can be restored."""

    list_display = ['author', 'topic', 'created_at', 'is_pinned', 'deleted_at', 'deleted_by']
    list_filter = [DeletedFilter, 'is_pinned', 'topic']
    search_fields = ['body', 'author__name', 'author__email']
    readonly_fields = ['created_at', 'deleted_at', 'deleted_by', 'pinned_at', 'pinned_by']
    ordering = ['-created_at']
    actions = ['restore_comments']

    @admin.action(description=_('Wiederherstellen'), permissions=['delete'])
    def restore_comments(self, request, queryset):
        count = queryset.filter(deleted_at__isnull=False).update(deleted_at=None, deleted_by=None)
        self.message_user(request, _('%(count)d Kommentar(e) wiederhergestellt.') % {'count': count})


@admin.register(CommentLike)
class CommentLikeAdmin(admin.ModelAdmin):
    list_display = ['user', 'comment', 'created_at']
    ordering = ['-created_at']


@admin.register(TopicPartLike)
class TopicPartLikeAdmin(admin.ModelAdmin):
    list_display = ['user', 'part', 'created_at']
    ordering = ['-created_at']


@admin.register(Like)
class LikeAdmin(admin.ModelAdmin):
    list_display = ['user', 'topic', 'created_at']
    list_filter = ['topic']
    ordering = ['-created_at']
