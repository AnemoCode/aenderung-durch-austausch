from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView, View

from apps.accounts.models import UserBan
from apps.blog.models import Comment

from .forms import BanForm

RECENT_LIMIT = 20


class ModeratorRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Staff and the Moderator group get in, everyone else gets a 403."""

    login_url = reverse_lazy('accounts:login')
    permission_required = None

    def test_func(self):
        user = self.request.user
        if not user.is_moderator:
            return False
        return self.permission_required is None or user.has_perm(self.permission_required)


def recent_actions(deleted_comments):
    """The latest moderation actions, newest first.

    There is no audit table. We read the actions back from the *_by fields,
    so a restored comment or an unpinned comment drops out of this list.
    """
    actions = [
        {'at': c.deleted_at, 'actor': c.deleted_by, 'kind': 'deleted', 'comment': c}
        for c in deleted_comments
    ]
    pinned = (
        Comment.objects.visible()
        .filter(is_pinned=True)
        .select_related('pinned_by', 'author', 'topic')
        .order_by('-pinned_at')[:RECENT_LIMIT]
    )
    actions += [{'at': c.pinned_at, 'actor': c.pinned_by, 'kind': 'pinned', 'comment': c} for c in pinned]
    bans = UserBan.objects.select_related('user', 'banned_by').order_by('-created_at')[:RECENT_LIMIT]
    actions += [{'at': b.created_at, 'actor': b.banned_by, 'kind': 'banned', 'ban': b} for b in bans]
    lifted = (
        UserBan.objects.filter(lifted_at__isnull=False)
        .select_related('user', 'lifted_by')
        .order_by('-lifted_at')[:RECENT_LIMIT]
    )
    actions += [{'at': b.lifted_at, 'actor': b.lifted_by, 'kind': 'lifted', 'ban': b} for b in lifted]
    actions.sort(key=lambda a: a['at'], reverse=True)
    return actions[:RECENT_LIMIT]


class DashboardView(ModeratorRequiredMixin, TemplateView):
    template_name = 'moderation/dashboard.html'

    def get_context_data(self, ban_form=None, **kwargs):
        ctx = super().get_context_data(**kwargs)
        deleted = list(
            Comment.objects.filter(deleted_at__isnull=False)
            .select_related('author', 'topic', 'deleted_by')
            .order_by('-deleted_at')[:RECENT_LIMIT]
        )
        ctx['deleted_comments'] = deleted
        ctx['active_bans'] = UserBan.objects.active().select_related('user', 'banned_by')
        ctx['ban_form'] = ban_form or BanForm(
            moderator=self.request.user, initial={'email': self._prefill_email()}
        )
        ctx['actions'] = recent_actions(deleted)
        return ctx

    def _prefill_email(self):
        """The "Sperren" link on a comment passes ?user=<pk>."""
        pk = self.request.GET.get('user', '')
        if not pk.isdigit():
            return ''
        user = get_user_model().objects.filter(pk=pk).first()
        return user.email if user else ''


class BanCreateView(ModeratorRequiredMixin, View):
    permission_required = 'accounts.add_userban'

    def post(self, request):
        form = BanForm(request.POST, moderator=request.user)
        if not form.is_valid():
            view = DashboardView(request=request, args=(), kwargs={})
            return view.render_to_response(view.get_context_data(ban_form=form))
        ban = form.save()
        messages.success(request, _('%(name)s ist gesperrt.') % {'name': ban.user.name})
        return redirect('moderation:dashboard')


class BanLiftView(ModeratorRequiredMixin, View):
    permission_required = 'accounts.change_userban'

    def post(self, request, pk):
        ban = get_object_or_404(UserBan.objects.active(), pk=pk)
        ban.lift(by=request.user)
        messages.success(request, _('Sperre für %(name)s aufgehoben.') % {'name': ban.user.name})
        return redirect('moderation:dashboard')


class CommentRestoreView(ModeratorRequiredMixin, View):
    permission_required = 'blog.delete_comment'

    def post(self, request, pk):
        comment = get_object_or_404(Comment, pk=pk, deleted_at__isnull=False)
        comment.restore()
        messages.success(request, _('Kommentar wiederhergestellt.'))
        return redirect('moderation:dashboard')
