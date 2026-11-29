from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.middleware import BAN_SESSION_KEY
from apps.accounts.models import UserBan
from apps.blog.apps import _create_moderator_group
from apps.blog.models import Comment, Topic, TopicPart

User = get_user_model()

# The same stack without BanMiddleware, to prove the views check bans themselves.
NO_BAN_MIDDLEWARE = [m for m in settings.MIDDLEWARE if not m.endswith('BanMiddleware')]


def ban(user, days=7, **kwargs):
    ends_at = None if days is None else timezone.now() + timedelta(days=days)
    return UserBan.objects.create(user=user, reason='Beleidigungen', ends_at=ends_at, **kwargs)


class BanFixtures:
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(email='troll@x.de', name='Troll', password='pw')
        cls.topic = Topic.objects.create(title='Thema', author=cls.user, is_published=True)


class ActiveBanTests(BanFixtures, TestCase):
    def test_no_ban(self):
        self.assertIsNone(self.user.active_ban())

    def test_temporary_ban_is_active(self):
        b = ban(self.user, days=7)
        self.assertEqual(self.user.active_ban(), b)
        self.assertFalse(b.is_permanent)

    def test_expired_ban_is_not_active(self):
        ban(self.user, days=-1)
        self.assertIsNone(self.user.active_ban())

    def test_permanent_ban_stays_active(self):
        b = ban(self.user, days=None)
        self.assertTrue(b.is_permanent)
        self.assertEqual(self.user.active_ban(), b)

    def test_future_ban_is_not_active_yet(self):
        ban(self.user, starts_at=timezone.now() + timedelta(days=1))
        self.assertIsNone(self.user.active_ban())

    def test_lifted_ban_is_kept_but_inactive(self):
        b = ban(self.user, days=None)
        b.lift(by=None)
        self.assertIsNone(self.user.active_ban())
        self.assertEqual(self.user.bans.count(), 1)

    def test_str(self):
        self.assertIn('troll@x.de', str(ban(self.user)))


class BanMiddlewareTests(BanFixtures, TestCase):
    def test_banned_user_is_logged_out_and_redirected(self):
        self.client.force_login(self.user)
        ban(self.user)
        response = self.client.get(reverse('blog:index'))
        self.assertRedirects(response, reverse('accounts:banned'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_banned_page_shows_reason_and_end(self):
        b = ban(self.user)
        self.client.force_login(self.user)
        response = self.client.get(reverse('blog:index'), follow=True)
        self.assertContains(response, 'Beleidigungen')
        self.assertContains(response, b.ends_at.strftime('%Y'))

    def test_permanent_ban_page(self):
        ban(self.user, days=None)
        self.client.force_login(self.user)
        response = self.client.get(reverse('blog:index'), follow=True)
        self.assertContains(response, 'dauerhaft')

    def test_user_without_ban_passes(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('blog:index')).status_code, 200)


class BannedLoginTests(BanFixtures, TestCase):
    def login(self):
        return self.client.post(reverse('accounts:login'), {'username': 'troll@x.de', 'password': 'pw'})

    def test_banned_user_cannot_log_in(self):
        ban(self.user)
        self.assertRedirects(self.login(), reverse('accounts:banned'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_login_works_again_after_ban_ends(self):
        ban(self.user, days=-1)
        self.assertRedirects(self.login(), settings.LOGIN_REDIRECT_URL, fetch_redirect_response=False)
        self.assertIn('_auth_user_id', self.client.session)


class BannedPageTests(BanFixtures, TestCase):
    def test_without_ban_in_session_redirects_to_login(self):
        self.assertRedirects(self.client.get(reverse('accounts:banned')), reverse('accounts:login'))

    def test_lifted_ban_in_session_redirects_to_login(self):
        b = ban(self.user)
        session = self.client.session
        session[BAN_SESSION_KEY] = b.pk
        session.save()
        b.lift(by=None)
        self.assertRedirects(self.client.get(reverse('accounts:banned')), reverse('accounts:login'))


@override_settings(MIDDLEWARE=NO_BAN_MIDDLEWARE)
class BannedWritesTests(BanFixtures, TestCase):
    """Without the middleware the views must still refuse a banned user."""

    def setUp(self):
        ban(self.user)
        self.client.force_login(self.user)

    def test_comment_post_is_forbidden(self):
        response = self.client.post(self.topic.get_absolute_url(), {'body': 'Trotzdem'})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Comment.objects.exists())

    def test_topic_like_is_forbidden(self):
        url = reverse('blog:topic_like_toggle', kwargs={'slug': self.topic.slug})
        self.assertEqual(self.client.post(url).status_code, 403)

    def test_comment_like_is_forbidden(self):
        c = Comment.objects.create(topic=self.topic, author=self.user, body='x')
        url = reverse('blog:comment_like_toggle', kwargs={'slug': self.topic.slug, 'pk': c.pk})
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertFalse(c.likes.exists())

    def test_part_like_is_forbidden(self):
        part = TopicPart.objects.create(topic=self.topic, author=self.user, heading='H', body='b')
        url = reverse('blog:part_like_toggle', kwargs={'slug': self.topic.slug, 'pk': part.pk})
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertFalse(part.likes.exists())

    def test_bookmark_is_forbidden(self):
        url = reverse('blog:bookmark_toggle', kwargs={'kind': 'topic', 'pk': self.topic.pk})
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertFalse(self.user.bookmarks.exists())


class ModeratorGroupBanPermissionTests(TestCase):
    def test_moderator_group_can_manage_bans(self):
        _create_moderator_group(sender=None)
        codenames = set(Group.objects.get(name='Moderator').permissions.values_list('codename', flat=True))
        self.assertTrue({'add_userban', 'change_userban', 'pin_comment'} <= codenames)


class IsModeratorTests(TestCase):
    def test_is_moderator(self):
        regular = User.objects.create_user(email='r@x.de', name='R', password='pw')
        staff = User.objects.create_user(email='s@x.de', name='S', password='pw', is_staff=True)
        mod = User.objects.create_user(email='m@x.de', name='M', password='pw')
        mod.groups.add(Group.objects.get_or_create(name='Moderator')[0])
        self.assertEqual([u.is_moderator for u in (regular, staff, mod)], [False, True, True])
