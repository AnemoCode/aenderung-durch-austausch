import json
from datetime import timedelta

from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.blog.admin import CommentAdmin, DeletedFilter
from apps.blog.models import Comment, CommentLike, Topic

User = get_user_model()


def moderator_group():
    group, _ = Group.objects.get_or_create(name='Moderator')
    group.permissions.set(Permission.objects.filter(content_type__app_label='blog'))
    return group


class CommentFixtures:
    @classmethod
    def setUpTestData(cls):
        cls.author = User.objects.create_user(email='author@x.de', name='Author', password='pw')
        cls.reader = User.objects.create_user(email='reader@x.de', name='Reader', password='pw')
        cls.moderator = User.objects.create_user(email='mod@x.de', name='Mod', password='pw')
        cls.moderator.groups.add(moderator_group())
        cls.topic = Topic.objects.create(title='Thema', author=cls.author, is_published=True)
        cls.url = reverse('blog:topic_detail', kwargs={'slug': cls.topic.slug})

    def comment(self, body='Text', author=None, age_minutes=0, **kwargs):
        c = Comment.objects.create(topic=self.topic, author=author or self.author, body=body, **kwargs)
        if age_minutes:
            Comment.objects.filter(pk=c.pk).update(
                created_at=timezone.now() - timedelta(minutes=age_minutes)
            )
        return c

    def shown(self, response):
        return [c.body for c in response.context['comments']]


class SoftDeleteTests(CommentFixtures, TestCase):
    def test_deleted_comment_is_hidden_but_kept(self):
        c = self.comment('Weg damit')
        c.soft_delete(by=self.moderator)
        response = self.client.get(self.url)
        self.assertNotContains(response, 'Weg damit')
        self.assertTrue(Comment.objects.filter(pk=c.pk).exists())

    def test_deleted_comment_is_not_counted(self):
        self.comment('Bleibt')
        self.comment('Weg').soft_delete(by=self.moderator)
        response = self.client.get(self.url)
        self.assertEqual(response.context['topic'].comments_count, 1)

    def test_restore_shows_comment_again(self):
        c = self.comment('Zurück')
        c.soft_delete(by=self.moderator)
        c.restore()
        self.assertContains(self.client.get(self.url), 'Zurück')

    def test_deleting_twice_returns_404(self):
        c = self.comment()
        c.soft_delete(by=self.moderator)
        self.client.force_login(self.moderator)
        url = reverse('blog:comment_delete', kwargs={'slug': self.topic.slug, 'pk': c.pk})
        self.assertEqual(self.client.post(url).status_code, 404)


class CommentAdminTests(CommentFixtures, TestCase):
    def setUp(self):
        self.admin = CommentAdmin(Comment, AdminSite())

    def test_admin_lists_deleted_comments(self):
        c = self.comment()
        c.soft_delete(by=self.moderator)
        self.assertIn(c, self.admin.get_queryset(request=None))

    def test_restore_action(self):
        c = self.comment()
        c.soft_delete(by=self.moderator)
        superuser = User.objects.create_superuser(email='root@x.de', name='Root', password='pw')
        self.client.force_login(superuser)
        response = self.client.post(
            reverse('admin:blog_comment_changelist'),
            {'action': 'restore_comments', '_selected_action': [c.pk]},
        )
        self.assertEqual(response.status_code, 302)
        c.refresh_from_db()
        self.assertIsNone(c.deleted_at)

    def test_deleted_filter(self):
        kept = self.comment('kept')
        gone = self.comment('gone')
        gone.soft_delete(by=self.moderator)
        qs = Comment.objects.all()
        for value, expected in [('yes', [gone]), ('no', [kept]), (None, [kept, gone])]:
            f = DeletedFilter(None, {'deleted': [value]} if value else {}, Comment, self.admin)
            self.assertCountEqual(f.queryset(None, qs), expected)
        self.assertEqual(len(f.lookups(None, self.admin)), 2)


class PinTests(CommentFixtures, TestCase):
    def pin_url(self, c):
        return reverse('blog:comment_pin_toggle', kwargs={'slug': self.topic.slug, 'pk': c.pk})

    def test_moderator_pins_and_unpins(self):
        c = self.comment()
        self.client.force_login(self.moderator)
        response = self.client.post(self.pin_url(c))
        self.assertRedirects(response, f'{self.url}#kommentar-{c.pk}')
        c.refresh_from_db()
        self.assertTrue(c.is_pinned)
        self.assertEqual(c.pinned_by, self.moderator)
        self.client.post(self.pin_url(c))
        c.refresh_from_db()
        self.assertFalse(c.is_pinned)
        self.assertIsNone(c.pinned_by)

    def test_regular_user_cannot_pin(self):
        c = self.comment()
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(self.pin_url(c)).status_code, 403)
        c.refresh_from_db()
        self.assertFalse(c.is_pinned)

    def test_pinned_comment_is_first_in_both_sorts(self):
        self.comment('Alt und angepinnt', age_minutes=60).toggle_pin(by=self.moderator)
        liked = self.comment('Beliebt', age_minutes=30)
        CommentLike.objects.create(comment=liked, user=self.reader)
        self.comment('Neu')
        for sort in ('top', 'new'):
            response = self.client.get(self.url, {'sort': sort})
            self.assertEqual(self.shown(response)[0], 'Alt und angepinnt')
        self.assertContains(response, 'Angepinnt')


class SortTests(CommentFixtures, TestCase):
    def setUp(self):
        self.popular = self.comment('Fünf Likes', age_minutes=60)
        for i in range(5):
            user = User.objects.create_user(email=f'l{i}@x.de', name=f'L{i}', password='pw')
            CommentLike.objects.create(comment=self.popular, user=user)
        self.comment('Neu ohne Likes')

    def test_top_puts_liked_comment_above_newer_one(self):
        self.assertEqual(self.shown(self.client.get(self.url)), ['Fünf Likes', 'Neu ohne Likes'])

    def test_new_sorts_newest_first(self):
        response = self.client.get(self.url, {'sort': 'new'})
        self.assertEqual(self.shown(response), ['Neu ohne Likes', 'Fünf Likes'])
        self.assertEqual(response.context['comment_sort'], 'new')

    def test_unknown_sort_falls_back_to_top(self):
        response = self.client.get(self.url, {'sort': 'quatsch'})
        self.assertEqual(response.context['comment_sort'], 'top')


class ModeratorHighlightTests(CommentFixtures, TestCase):
    def test_moderator_and_staff_comments_are_marked(self):
        staff = User.objects.create_user(email='s@x.de', name='Staff', password='pw', is_staff=True)
        self.comment('von mod', author=self.moderator)
        self.comment('von staff', author=staff)
        self.comment('von reader', author=self.reader)
        marked = {c.body: c.from_moderator for c in Comment.objects.for_display()}
        self.assertEqual(marked, {'von mod': True, 'von staff': True, 'von reader': False})

    def test_badge_is_rendered(self):
        self.comment('von mod', author=self.moderator)
        self.assertContains(self.client.get(self.url), 'border-l-4')


class CommentListQueryTests(CommentFixtures, TestCase):
    def test_comment_list_is_one_query(self):
        for i in range(5):
            c = self.comment(f'c{i}', author=self.moderator if i % 2 else self.author)
            CommentLike.objects.create(comment=c, user=self.reader)
        with self.assertNumQueries(1):
            for c in Comment.objects.for_display(user=self.reader):
                _ = (c.author.name, c.likes_count, c.from_moderator, c.user_liked)

    def test_page_query_count_does_not_grow_with_comments(self):
        self.client.force_login(self.reader)
        self.comment('erster')
        with CaptureQueriesContext(connection) as few:
            self.client.get(self.url)
        for i in range(6):
            self.comment(f'mehr {i}', author=self.moderator)
        with CaptureQueriesContext(connection) as many:
            self.client.get(self.url)
        self.assertEqual(len(few), len(many))


class CommentLikeTests(CommentFixtures, TestCase):
    def setUp(self):
        self.c = self.comment()
        self.like_url = reverse(
            'blog:comment_like_toggle', kwargs={'slug': self.topic.slug, 'pk': self.c.pk}
        )

    def test_like_and_unlike(self):
        self.client.force_login(self.reader)
        data = json.loads(self.client.post(self.like_url).content)
        self.assertEqual(data, {'liked': True, 'count': 1})
        data = json.loads(self.client.post(self.like_url).content)
        self.assertEqual(data, {'liked': False, 'count': 0})

    def test_anonymous_gets_401(self):
        self.assertEqual(self.client.post(self.like_url).status_code, 401)

    def test_get_returns_405(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(self.like_url).status_code, 405)

    def test_deleted_comment_returns_404(self):
        self.c.soft_delete(by=self.moderator)
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(self.like_url).status_code, 404)

    def test_user_liked_flag_on_page(self):
        CommentLike.objects.create(comment=self.c, user=self.reader)
        self.client.force_login(self.reader)
        self.assertContains(self.client.get(self.url), 'aria-pressed="true"')

    def test_str(self):
        like = CommentLike.objects.create(comment=self.c, user=self.reader)
        self.assertEqual(str(like), f'Reader → {self.c.pk}')
