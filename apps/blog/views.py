from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views.generic import (
    DetailView,
    FormView,
    ListView,
    RedirectView,
    TemplateView,
    View,
)
from taggit.models import Tag

from .forms import CommentForm, TopicPartCreateForm, TopicPartEditForm
from .models import (
    BOOKMARK_KINDS,
    COMMENT_SORTS,
    Bookmark,
    Comment,
    CommentLike,
    Like,
    Topic,
    TopicPart,
    TopicPartLike,
)


def _is_banned(user):
    """Second line of defence behind BanMiddleware, for every write a user makes."""
    return user.is_authenticated and user.active_ban() is not None


GROUP_CHOICES = ("topic", "author", "none")
SORT_CHOICES = ("date_desc", "date_asc", "likes_desc")


class TopicListView(ListView):
    """Part-centric blog index with grouping (topic/author/none) and sorting."""

    template_name = "blog/topic_list.html"
    context_object_name = "parts"

    def _group(self):
        value = self.request.GET.get("group", "topic")
        return value if value in GROUP_CHOICES else "topic"

    def _sort(self):
        value = self.request.GET.get("sort", "date_desc")
        return value if value in SORT_CHOICES else "date_desc"

    def get_queryset(self):
        qs = (
            TopicPart.objects.filter(topic__is_published=True)
            .select_related("topic", "topic__author", "author")
            .prefetch_related("tags", "topic__tags")
            .annotate(topic_likes=Count("topic__likes", distinct=True))
        )
        sort = self._sort()
        if sort == "date_asc":
            return qs.order_by("created_at")
        if sort == "likes_desc":
            return qs.order_by("-topic_likes", "-created_at")
        return qs.order_by("-created_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        parts = list(ctx["parts"])
        group = self._group()
        ctx["active_nav"] = "index"
        ctx["group"] = group
        ctx["sort"] = self._sort()
        ctx["groups"] = self._build_groups(parts, group)
        ctx["total_parts"] = len(parts)
        ctx["show_topic_on_card"] = group != "topic"
        ctx["show_author_on_card"] = group != "author"
        return ctx

    @staticmethod
    def _build_groups(parts, group):
        """Return a list of (key, label, meta, parts) tuples preserving sort order."""
        if group == "none":
            return [(None, None, None, parts)] if parts else []

        buckets = {}
        order = []
        for part in parts:
            if group == "topic":
                key = part.topic.pk
                label = part.topic.title
                meta = {
                    "type": "topic",
                    "topic": part.topic,
                }
            else:  # author
                key = part.author.pk
                label = part.author.name
                meta = {
                    "type": "author",
                    "author": part.author,
                }
            if key not in buckets:
                buckets[key] = (key, label, meta, [])
                order.append(key)
            buckets[key][3].append(part)
        return [buckets[k] for k in order]


class TopicDetailView(DetailView):
    model = Topic
    template_name = "blog/topic_detail.html"
    context_object_name = "topic"

    def get_queryset(self):
        return (
            Topic.objects.filter(is_published=True)
            .select_related("author")
            .prefetch_related("tags")
            .annotate(
                likes_count=Count("likes", distinct=True),
                comments_count=Count(
                    "comments",
                    filter=Q(comments__deleted_at__isnull=True),
                    distinct=True,
                ),
            )
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["active_nav"] = "index"
        user = self.request.user
        ctx["parts"] = TopicPart.objects.filter(topic=self.object).for_display(user)
        ctx["comment_sort"] = self._comment_sort()
        ctx["comments"] = Comment.objects.filter(topic=self.object).for_display(
            user=user, sort=ctx["comment_sort"]
        )
        ctx.setdefault("comment_form", CommentForm(topic=self.object))
        if user.is_authenticated:
            ctx["user_liked"] = Like.objects.filter(topic=self.object, user=user).exists()
            ctx["user_bookmarked"] = Bookmark.objects.filter(
                topic=self.object, user=user
            ).exists()
        else:
            ctx["user_liked"] = False
            ctx["user_bookmarked"] = False
        return ctx

    def _comment_sort(self):
        value = self.request.GET.get("sort", "top")
        return value if value in COMMENT_SORTS else "top"

    def post(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(f"{reverse('accounts:login')}?next={request.path}")
        if _is_banned(request.user):
            return HttpResponseForbidden()
        self.object = self.get_object()
        form = CommentForm(request.POST, topic=self.object)
        if form.is_valid():
            comment = form.save(commit=False)
            comment.topic = self.object
            comment.author = request.user
            comment.save()
            messages.success(request, _("Kommentar hinzugefügt."))
            return redirect(f"{self.object.get_absolute_url()}#kommentar-{comment.pk}")
        return self.render_to_response(self.get_context_data(comment_form=form))


class PostDetailRedirectView(RedirectView):
    permanent = True

    def get_redirect_url(self, *args, **kwargs):
        topic = get_object_or_404(Topic, legacy_post_id=kwargs["pk"], is_published=True)
        return topic.get_absolute_url()


class TagDetailView(TemplateView):
    template_name = "blog/tag_detail.html"

    def get_context_data(self, **kwargs):
        # Inline imports: keep cross-app references local so the blog app
        # doesn't pay the import cost of definitions / medienkompetenz on
        # every request that doesn't hit this view.
        from apps.definitions.models import Definition
        from apps.medienkompetenz.models import Article as MedienkompetenzArticle

        ctx = super().get_context_data(**kwargs)
        slug = kwargs["slug"]
        tag = get_object_or_404(Tag, slug=slug)
        ctx["tag"] = tag
        ctx["topics"] = (
            Topic.objects.filter(tags__slug=slug, is_published=True)
            .select_related("author")
            .prefetch_related("tags")
            .distinct()
        )
        ctx["parts"] = (
            TopicPart.objects.filter(tags__slug=slug, topic__is_published=True)
            .select_related("topic")
            .prefetch_related("tags")
            .distinct()
        )
        ctx["definitions"] = (
            Definition.objects.filter(tags__slug=slug, is_published=True)
            .prefetch_related("tags")
            .distinct()
        )
        ctx["medienkompetenz_articles"] = (
            MedienkompetenzArticle.objects.filter(tags__slug=slug, is_published=True)
            .select_related("author")
            .prefetch_related("tags")
            .distinct()
        )
        ctx["active_nav"] = "index"
        return ctx


class TopicPartCreateView(LoginRequiredMixin, FormView):
    template_name = "blog/post_form.html"
    form_class = TopicPartCreateForm
    login_url = reverse_lazy("accounts:login")

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not (
            request.user.is_staff or request.user.has_perm("blog.add_topicpart")
        ):
            return redirect("blog:index")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["active_nav"] = "index"
        return ctx

    def form_valid(self, form):
        user = self.request.user
        with transaction.atomic():
            topic = form.cleaned_data.get("topic")
            if topic is None:
                topic = Topic.objects.create(
                    author=user,
                    title=form.cleaned_data["new_topic_title"],
                    is_published=True,
                )
            part = TopicPart.objects.create(
                topic=topic,
                author=user,
                heading=form.cleaned_data["heading"],
                body=form.cleaned_data["body"],
                order=topic.parts.count(),
            )
            tags = form.parsed_tags()
            if tags:
                part.tags.add(*tags)
        messages.success(self.request, _("Beitrag veröffentlicht."))
        self._created_topic = topic
        return super().form_valid(form)

    def get_success_url(self):
        return self._created_topic.get_absolute_url()


class TopicPartUpdateView(LoginRequiredMixin, FormView):
    template_name = "blog/post_edit_form.html"
    form_class = TopicPartEditForm
    login_url = reverse_lazy("accounts:login")

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            if not (
                request.user.is_staff or request.user.has_perm("blog.change_topicpart")
            ):
                return redirect("blog:index")
            self.object = get_object_or_404(TopicPart, pk=kwargs["pk"])
        return super().dispatch(request, *args, **kwargs)

    def get_initial(self):
        part = self.object
        return {
            "heading": part.heading,
            "body": part.body,
            "tags": ", ".join(t.name for t in part.tags.all()),
        }

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["active_nav"] = "index"
        ctx["part"] = self.object
        return ctx

    def form_valid(self, form):
        part = self.object
        part.heading = form.cleaned_data["heading"]
        part.body = form.cleaned_data["body"]
        part.save()
        part.tags.set(form.parsed_tags())
        messages.success(self.request, _("Beitrag aktualisiert."))
        return super().form_valid(form)

    def get_success_url(self):
        return self.object.topic.get_absolute_url()


class CommentDeleteView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "blog.delete_comment"
    login_url = reverse_lazy("accounts:login")
    raise_exception = False

    def post(self, request, slug, pk):
        comment = get_object_or_404(Comment.objects.visible(), pk=pk, topic__slug=slug)
        comment.soft_delete(by=request.user)
        messages.success(request, _("Kommentar entfernt."))
        return redirect("blog:topic_detail", slug=slug)

    def handle_no_permission(self):
        if not self.request.user.is_authenticated:
            return super().handle_no_permission()
        return redirect("blog:index")


class CommentPinToggleView(LoginRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "blog.pin_comment"
    login_url = reverse_lazy("accounts:login")

    def post(self, request, slug, pk):
        comment = get_object_or_404(Comment.objects.visible(), pk=pk, topic__slug=slug)
        comment.toggle_pin(by=request.user)
        if comment.is_pinned:
            messages.success(request, _("Kommentar angepinnt."))
        else:
            messages.success(request, _("Kommentar losgelöst."))
        return redirect(f"{comment.topic.get_absolute_url()}#kommentar-{comment.pk}")


def _like_guard(request):
    """Shared checks for the JSON like endpoints. Returns an error response or None."""
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed"}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Authentication required"}, status=401)
    if _is_banned(request.user):
        return JsonResponse({"error": "Account banned"}, status=403)
    return None


def topic_like_toggle(request, slug):
    if (error := _like_guard(request)) is not None:
        return error
    topic = get_object_or_404(Topic, slug=slug, is_published=True)
    like, created = Like.objects.get_or_create(topic=topic, user=request.user)
    if not created:
        like.delete()
    return JsonResponse(
        {
            "liked": created,
            "count": topic.likes.count(),
        }
    )


def comment_like_toggle(request, slug, pk):
    if (error := _like_guard(request)) is not None:
        return error
    comment = get_object_or_404(
        Comment.objects.visible(), pk=pk, topic__slug=slug, topic__is_published=True
    )
    like, created = CommentLike.objects.get_or_create(comment=comment, user=request.user)
    if not created:
        like.delete()
    return JsonResponse({"liked": created, "count": comment.likes.count()})


def part_like_toggle(request, slug, pk):
    if (error := _like_guard(request)) is not None:
        return error
    part = get_object_or_404(TopicPart, pk=pk, topic__slug=slug, topic__is_published=True)
    like, created = TopicPartLike.objects.get_or_create(part=part, user=request.user)
    if not created:
        like.delete()
    return JsonResponse({"liked": created, "count": part.likes.count()})


def _bookmark_target(kind, pk):
    """The published object a new bookmark of this kind may point to, or 404."""
    querysets = {
        "topic": Topic.objects.filter(is_published=True),
        "part": TopicPart.objects.filter(topic__is_published=True),
        "comment": Comment.objects.visible().filter(topic__is_published=True),
    }
    return get_object_or_404(querysets[kind], pk=pk)


def bookmark_toggle(request, kind, pk):
    """Adds or removes a bookmark. Answers with JSON, or redirects to `next`
    when the bookmark list page sends a plain form.

    Removing works even when the target was deleted or unpublished since,
    so nobody gets stuck with an entry they can't get rid of.
    """
    if (error := _like_guard(request)) is not None:
        return error
    if kind not in BOOKMARK_KINDS:
        raise Http404
    removed, _ = Bookmark.objects.filter(user=request.user, **{f"{kind}_id": pk}).delete()
    if not removed:
        Bookmark.objects.get_or_create(user=request.user, **{kind: _bookmark_target(kind, pk)})
    next_url = request.POST.get("next")
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_url)
    return JsonResponse({"bookmarked": not removed})


class BookmarkListView(LoginRequiredMixin, TemplateView):
    """The signed-in user's own bookmarks, grouped by kind. Bookmarks on
    content that was unpublished since are left out, because their links
    would 404."""

    template_name = "blog/bookmarks.html"
    login_url = reverse_lazy("accounts:login")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        mine = Bookmark.objects.filter(user=self.request.user)
        ctx["topic_bookmarks"] = mine.filter(topic__is_published=True).select_related("topic")
        ctx["part_bookmarks"] = mine.filter(part__topic__is_published=True).select_related(
            "part__topic"
        )
        ctx["comment_bookmarks"] = mine.filter(
            comment__topic__is_published=True
        ).select_related("comment__author", "comment__topic")
        return ctx
