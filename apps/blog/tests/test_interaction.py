"""Likes on topic parts, the private bookmark list and quote replies (#93)."""

import json

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.blog.models import Bookmark, Comment, Topic, TopicPart, TopicPartLike

User = get_user_model()


class InteractionFixtures:
    @classmethod
    def setUpTestData(cls):
        cls.author = User.objects.create_user(email='author@x.de', name='Author', password='pw')
        cls.reader = User.objects.create_user(email='reader@x.de', name='Reader', password='pw')
        cls.other = User.objects.create_user(email='other@x.de', name='Other', password='pw')
        cls.topic = Topic.objects.create(title='Thema', author=cls.author, is_published=True)
        cls.part = TopicPart.objects.create(
            topic=cls.topic, author=cls.author, heading='Erster Teil', body='<p>Inhalt</p>'
        )
        cls.url = cls.topic.get_absolute_url()

    def comment(self, body='Text', topic=None, **kwargs):
        return Comment.objects.create(
            topic=topic or self.topic, author=kwargs.pop('author', self.author), body=body, **kwargs
        )

    def other_topic(self):
        topic = Topic.objects.create(title='Anderes Thema', author=self.author, is_published=True)
        part = TopicPart.objects.create(topic=topic, author=self.author, heading='Fremd', body='x')
        return topic, part


class TopicPartLikeTests(InteractionFixtures, TestCase):
    def setUp(self):
        self.like_url = reverse(
            'blog:part_like_toggle', kwargs={'slug': self.topic.slug, 'pk': self.part.pk}
        )

    def test_like_and_unlike(self):
        self.client.force_login(self.reader)
        first = json.loads(self.client.post(self.like_url).content)
        self.assertEqual(first, {'liked': True, 'count': 1})
        second = json.loads(self.client.post(self.like_url).content)
        self.assertEqual(second, {'liked': False, 'count': 0})

    def test_counts_likes_from_several_users(self):
        TopicPartLike.objects.create(part=self.part, user=self.author)
        self.client.force_login(self.reader)
        self.assertEqual(json.loads(self.client.post(self.like_url).content)['count'], 2)

    def test_anonymous_gets_401(self):
        self.assertEqual(self.client.post(self.like_url).status_code, 401)

    def test_get_is_not_allowed(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(self.like_url).status_code, 405)

    def test_part_of_another_topic_is_404(self):
        _, foreign = self.other_topic()
        self.client.force_login(self.reader)
        url = reverse('blog:part_like_toggle', kwargs={'slug': self.topic.slug, 'pk': foreign.pk})
        self.assertEqual(self.client.post(url).status_code, 404)

    def test_part_of_unpublished_topic_is_404(self):
        Topic.objects.filter(pk=self.topic.pk).update(is_published=False)
        self.client.force_login(self.reader)
        self.assertEqual(self.client.post(self.like_url).status_code, 404)

    def test_count_and_state_are_rendered(self):
        TopicPartLike.objects.create(part=self.part, user=self.reader)
        TopicPartLike.objects.create(part=self.part, user=self.author)
        self.client.force_login(self.reader)
        part = self.client.get(self.url).context['parts'][0]
        self.assertEqual((part.likes_count, part.user_liked), (2, True))

    def test_one_like_per_user(self):
        TopicPartLike.objects.create(part=self.part, user=self.reader)
        with self.assertRaises(IntegrityError):
            TopicPartLike.objects.create(part=self.part, user=self.reader)

    def test_str(self):
        like = TopicPartLike.objects.create(part=self.part, user=self.reader)
        self.assertEqual(str(like), f'Reader → {self.part.pk}')


class BookmarkConstraintTests(InteractionFixtures, TestCase):
    def assert_rejected(self, **targets):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Bookmark.objects.create(user=self.reader, **targets)

    def test_needs_a_target(self):
        self.assert_rejected()

    def test_only_one_target(self):
        self.assert_rejected(topic=self.topic, part=self.part)

    def test_same_target_only_once(self):
        Bookmark.objects.create(user=self.reader, part=self.part)
        self.assert_rejected(part=self.part)

    def test_different_users_can_bookmark_the_same_thing(self):
        Bookmark.objects.create(user=self.reader, topic=self.topic)
        Bookmark.objects.create(user=self.other, topic=self.topic)
        self.assertEqual(Bookmark.objects.count(), 2)

    def test_str(self):
        bookmark = Bookmark.objects.create(user=self.reader, part=self.part)
        self.assertEqual(str(bookmark), f'Reader → part {self.part.pk}')


class BookmarkToggleTests(InteractionFixtures, TestCase):
    def toggle(self, kind, pk, **data):
        url = reverse('blog:bookmark_toggle', kwargs={'kind': kind, 'pk': pk})
        return self.client.post(url, data)

    def setUp(self):
        self.client.force_login(self.reader)

    def test_toggle_each_kind(self):
        c = self.comment()
        for kind, pk in [('topic', self.topic.pk), ('part', self.part.pk), ('comment', c.pk)]:
            with self.subTest(kind=kind):
                self.assertEqual(json.loads(self.toggle(kind, pk).content), {'bookmarked': True})
                self.assertTrue(Bookmark.objects.filter(user=self.reader, **{f'{kind}_id': pk}).exists())
                self.assertEqual(json.loads(self.toggle(kind, pk).content), {'bookmarked': False})
                self.assertFalse(Bookmark.objects.filter(user=self.reader).exists())

    def test_unknown_kind_is_404(self):
        self.assertEqual(self.toggle('user', self.reader.pk).status_code, 404)

    def test_deleted_comment_cannot_be_bookmarked(self):
        c = self.comment()
        c.soft_delete(by=self.author)
        self.assertEqual(self.toggle('comment', c.pk).status_code, 404)

    def test_bookmark_of_deleted_comment_can_still_be_removed(self):
        c = self.comment()
        Bookmark.objects.create(user=self.reader, comment=c)
        c.soft_delete(by=self.author)
        self.assertEqual(json.loads(self.toggle('comment', c.pk).content), {'bookmarked': False})

    def test_unpublished_topic_cannot_be_bookmarked(self):
        Topic.objects.filter(pk=self.topic.pk).update(is_published=False)
        self.assertEqual(self.toggle('topic', self.topic.pk).status_code, 404)

    def test_form_post_redirects_to_next(self):
        response = self.toggle('topic', self.topic.pk, next='/merkliste/')
        self.assertRedirects(response, '/merkliste/')

    def test_next_on_another_host_is_ignored(self):
        response = self.toggle('topic', self.topic.pk, next='https://evil.example/')
        self.assertEqual(response.status_code, 200)

    def test_anonymous_gets_401(self):
        self.client.logout()
        self.assertEqual(self.toggle('topic', self.topic.pk).status_code, 401)

    def test_state_is_rendered_on_topic_page(self):
        c = self.comment()
        for target in [{'topic': self.topic}, {'part': self.part}, {'comment': c}]:
            Bookmark.objects.create(user=self.reader, **target)
        ctx = self.client.get(self.url).context
        self.assertTrue(ctx['user_bookmarked'])
        self.assertTrue(ctx['parts'][0].user_bookmarked)
        self.assertTrue(ctx['comments'][0].user_bookmarked)

    def test_state_is_per_user(self):
        Bookmark.objects.create(user=self.other, part=self.part)
        self.assertFalse(self.client.get(self.url).context['parts'][0].user_bookmarked)


class BookmarkListTests(InteractionFixtures, TestCase):
    list_url = reverse('bookmarks')

    def test_login_required(self):
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    def test_shows_topic_part_and_comment_with_links(self):
        c = self.comment('Gemerkter Kommentar')
        for target in [{'topic': self.topic}, {'part': self.part}, {'comment': c}]:
            Bookmark.objects.create(user=self.reader, **target)
        self.client.force_login(self.reader)
        response = self.client.get(self.list_url)
        self.assertContains(response, f'href="{self.url}"')
        self.assertContains(response, f'{self.url}#teil-{self.part.pk}')
        self.assertContains(response, f'{self.url}#kommentar-{c.pk}')
        self.assertContains(response, 'Gemerkter Kommentar')

    def test_other_users_do_not_see_my_bookmarks(self):
        Bookmark.objects.create(user=self.reader, part=self.part)
        self.client.force_login(self.other)
        response = self.client.get(self.list_url)
        self.assertNotContains(response, 'Erster Teil')
        self.assertContains(response, 'Noch nichts gemerkt')

    def test_deleted_comment_is_shown_as_removed(self):
        c = self.comment('Geheimer Inhalt')
        Bookmark.objects.create(user=self.reader, comment=c)
        c.soft_delete(by=self.author)
        self.client.force_login(self.reader)
        response = self.client.get(self.list_url)
        self.assertContains(response, 'Kommentar wurde entfernt')
        self.assertNotContains(response, 'Geheimer Inhalt')

    def test_unpublished_topic_is_left_out(self):
        Bookmark.objects.create(user=self.reader, topic=self.topic)
        Topic.objects.filter(pk=self.topic.pk).update(is_published=False)
        self.client.force_login(self.reader)
        self.assertNotContains(self.client.get(self.list_url), 'href="' + self.url)


class QuoteReplyTests(InteractionFixtures, TestCase):
    def setUp(self):
        self.client.force_login(self.reader)

    def post(self, **data):
        return self.client.post(self.url, {'body': 'Meine Antwort', **data})

    def test_quote_of_a_part(self):
        response = self.post(reference_part=self.part.pk, quoted_text='Inhalt')
        c = Comment.objects.get(body='Meine Antwort')
        self.assertEqual((c.reference_part, c.quoted_text), (self.part, 'Inhalt'))
        page = self.client.get(response.url)
        self.assertContains(page, f'href="#teil-{self.part.pk}"')
        self.assertContains(page, 'Bezug auf:')
        self.assertContains(page, f'id="teil-{self.part.pk}"')

    def test_reply_to_a_comment(self):
        original = self.comment('Original', author=self.other)
        self.post(reference_comment=original.pk, quoted_text='Orig')
        page = self.client.get(self.url)
        self.assertContains(page, f'href="#kommentar-{original.pk}"')
        self.assertContains(page, 'Antwort auf <em>Other</em>', html=False)

    def test_part_from_another_topic_is_rejected(self):
        _, foreign = self.other_topic()
        response = self.post(reference_part=foreign.pk)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Comment.objects.exists())

    def test_comment_from_another_topic_is_rejected(self):
        topic, _ = self.other_topic()
        foreign = self.comment('Fremd', topic=topic)
        self.post(reference_comment=foreign.pk)
        self.assertFalse(Comment.objects.filter(body='Meine Antwort').exists())

    def test_deleted_comment_cannot_be_quoted(self):
        original = self.comment('Original')
        original.soft_delete(by=self.author)
        self.post(reference_comment=original.pk)
        self.assertFalse(Comment.objects.filter(body='Meine Antwort').exists())

    def test_two_references_are_rejected(self):
        original = self.comment('Original')
        response = self.post(reference_part=self.part.pk, reference_comment=original.pk)
        self.assertContains(response, 'nur auf eine Stelle')
        self.assertFalse(Comment.objects.filter(body='Meine Antwort').exists())

    def test_database_refuses_two_references(self):
        original = self.comment('Original')
        with self.assertRaises(IntegrityError):
            self.comment(reference_part=self.part, reference_comment=original)

    def test_quote_without_reference_is_dropped(self):
        self.post(quoted_text='Ohne Quelle')
        self.assertEqual(Comment.objects.get(body='Meine Antwort').quoted_text, '')

    def test_quote_longer_than_500_characters_is_rejected(self):
        self.post(reference_part=self.part.pk, quoted_text='x' * 501)
        self.assertFalse(Comment.objects.filter(body='Meine Antwort').exists())

    def test_quoted_text_is_escaped(self):
        self.post(reference_part=self.part.pk, quoted_text='<script>alert(1)</script>')
        page = self.client.get(self.url)
        self.assertNotContains(page, '<script>alert(1)</script>')
        self.assertContains(page, '&lt;script&gt;alert(1)&lt;/script&gt;')

    def test_reply_to_deleted_comment_hides_quote(self):
        original = self.comment('Original')
        self.post(reference_comment=original.pk, quoted_text='Altes Zitat')
        original.soft_delete(by=self.author)
        page = self.client.get(self.url)
        self.assertContains(page, 'Kommentar wurde entfernt')
        self.assertNotContains(page, 'Altes Zitat')

    def test_failed_submit_keeps_body_and_reference(self):
        response = self.post(reference_part=self.part.pk, reference_comment=self.comment().pk)
        self.assertContains(response, 'Meine Antwort</textarea>')
        self.assertContains(response, f'name="reference_part" value="{self.part.pk}"')


class TopicPageQueryTests(InteractionFixtures, TestCase):
    """Likes, bookmarks and quotes must not add a query per part or comment."""

    def add_content(self, n):
        for i in range(n):
            part = TopicPart.objects.create(
                topic=self.topic, author=self.author, heading=f'Teil {i}', body='x', order=i + 1
            )
            part.tags.add(f'tag{i}')
            original = self.comment(f'Original {i}', author=self.other)
            reply = self.comment(f'Antwort {i}', reference_comment=original, quoted_text='q')
            self.comment(f'Bezug {i}', reference_part=part, quoted_text='q')
            TopicPartLike.objects.create(part=part, user=self.reader)
            Bookmark.objects.create(user=self.reader, part=part)
            Bookmark.objects.create(user=self.reader, comment=reply)

    def test_query_count_does_not_grow(self):
        self.client.force_login(self.reader)
        self.add_content(1)
        with CaptureQueriesContext(connection) as few:
            self.client.get(self.url)
        self.add_content(4)
        with CaptureQueriesContext(connection) as many:
            self.client.get(self.url)
        self.assertEqual(len(few), len(many))
