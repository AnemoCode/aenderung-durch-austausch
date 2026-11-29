from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import UserBan
from apps.blog.apps import _create_moderator_group
from apps.blog.models import Comment, Topic

User = get_user_model()
DASHBOARD = reverse('moderation:dashboard')


class DashboardFixtures:
    @classmethod
    def setUpTestData(cls):
        _create_moderator_group(sender=None)
        cls.moderator = User.objects.create_user(email='mod@x.de', name='Mod', password='pw')
        cls.moderator.groups.add(Group.objects.get(name='Moderator'))
        cls.regular = User.objects.create_user(email='user@x.de', name='Nutzerin', password='pw')
        cls.topic = Topic.objects.create(title='Thema', author=cls.moderator, is_published=True)

    def setUp(self):
        self.client.force_login(self.moderator)

    def ban_post(self, **data):
        payload = {'email': 'user@x.de', 'reason': 'Spam', 'duration': '7'}
        payload.update(data)
        return self.client.post(reverse('moderation:ban_create'), payload)


class DashboardAccessTests(DashboardFixtures, TestCase):
    def test_regular_user_gets_403(self):
        self.client.force_login(self.regular)
        self.assertEqual(self.client.get(DASHBOARD).status_code, 403)

    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        response = self.client.get(DASHBOARD)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('accounts:login'), response.url)

    def test_moderator_and_staff_get_in(self):
        self.assertEqual(self.client.get(DASHBOARD).status_code, 200)
        staff = User.objects.create_user(email='s@x.de', name='S', password='pw', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(DASHBOARD).status_code, 200)

    def test_regular_user_cannot_ban_directly(self):
        self.client.force_login(self.regular)
        self.assertEqual(self.ban_post(email='mod@x.de').status_code, 403)
        self.assertFalse(UserBan.objects.exists())

    def test_header_link_only_for_moderators(self):
        self.assertContains(self.client.get(reverse('blog:index')), DASHBOARD)
        self.client.force_login(self.regular)
        self.assertNotContains(self.client.get(reverse('blog:index')), DASHBOARD)


class BanFormTests(DashboardFixtures, TestCase):
    def test_seven_day_ban(self):
        self.assertRedirects(self.ban_post(), DASHBOARD)
        b = UserBan.objects.get()
        self.assertEqual((b.user, b.banned_by), (self.regular, self.moderator))
        self.assertAlmostEqual(b.ends_at, timezone.now() + timedelta(days=7), delta=timedelta(minutes=1))

    def test_permanent_ban(self):
        self.ban_post(duration='permanent')
        self.assertIsNone(UserBan.objects.get().ends_at)

    def test_invalid_input_is_shown_on_dashboard(self):
        cases = {
            'nobody@x.de': 'kein Konto',
            'mod@x.de': 'nicht selbst',
        }
        for email, error in cases.items():
            response = self.ban_post(email=email)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, error)
        self.assertFalse(UserBan.objects.exists())

    def test_staff_cannot_be_banned(self):
        User.objects.create_user(email='admin@x.de', name='Admin', password='pw', is_staff=True)
        self.assertContains(self.ban_post(email='admin@x.de'), 'Admins')

    def test_already_banned(self):
        self.ban_post()
        self.assertContains(self.ban_post(), 'bereits gesperrt')
        self.assertEqual(UserBan.objects.count(), 1)

    def test_prefill_from_comment_link(self):
        response = self.client.get(DASHBOARD, {'user': self.regular.pk})
        self.assertEqual(response.context['ban_form'].initial['email'], 'user@x.de')
        for junk in ('abc', '99999'):
            response = self.client.get(DASHBOARD, {'user': junk})
            self.assertEqual(response.context['ban_form'].initial['email'], '')


class DashboardActionTests(DashboardFixtures, TestCase):
    def test_lift_ban(self):
        b = UserBan.objects.create(user=self.regular, banned_by=self.moderator, reason='x')
        response = self.client.post(reverse('moderation:ban_lift', args=[b.pk]))
        self.assertRedirects(response, DASHBOARD)
        b.refresh_from_db()
        self.assertEqual(b.lifted_by, self.moderator)
        self.assertIsNone(self.regular.active_ban())

    def test_restore_comment(self):
        c = Comment.objects.create(topic=self.topic, author=self.regular, body='Gelöscht')
        c.soft_delete(by=self.moderator)
        self.assertContains(self.client.get(DASHBOARD), 'Gelöscht')
        self.assertRedirects(self.client.post(reverse('moderation:comment_restore', args=[c.pk])), DASHBOARD)
        c.refresh_from_db()
        self.assertIsNone(c.deleted_at)

    def test_restoring_visible_comment_returns_404(self):
        c = Comment.objects.create(topic=self.topic, author=self.regular, body='x')
        self.assertEqual(self.client.post(reverse('moderation:comment_restore', args=[c.pk])).status_code, 404)

    def test_recent_actions_cover_every_kind_newest_first(self):
        deleted = Comment.objects.create(topic=self.topic, author=self.regular, body='a')
        deleted.soft_delete(by=self.moderator)
        Comment.objects.create(topic=self.topic, author=self.regular, body='b').toggle_pin(by=self.moderator)
        b = UserBan.objects.create(user=self.regular, banned_by=self.moderator, reason='x')
        b.lift(by=self.moderator)
        response = self.client.get(DASHBOARD)
        kinds = [a['kind'] for a in response.context['actions']]
        self.assertEqual(kinds[0], 'lifted')
        self.assertCountEqual(kinds, ['deleted', 'pinned', 'banned', 'lifted'])
        self.assertContains(response, 'aufgehoben')
