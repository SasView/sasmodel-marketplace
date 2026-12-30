from builtins import bytes
import tempfile
from pathlib import Path
from unittest import mock
from django.template import Context, Template
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, RequestFactory
from django.utils import timezone
from django.urls import reverse
from django.contrib.auth.models import User
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from marketplace.models import SasviewModel, ModelFile, Comment, Category, Vote
from marketplace.forms import SasviewModelForm
from marketplace.templatetags import deploy_info

def create_user(username=None, email=None, password="testpassword",
    commit=True, sign_in=False, client=None):
    if username is None:
        username = "testuser{}".format(create_user.id)
        create_user.id += 1
    if email is None:
        email = username + "@test.com"
    user = User(username=username, email=email)
    user.set_password(password)
    if commit:
        user.save()
    if sign_in:
        if client is None:
            raise ValueError("client cannot be None is sign_in is True")
        client.force_login(user)
    return user
create_user.id = 0

def create_model(user=None, name="Model", desc="Description", category=None, commit=True):
    if user is None:
        user = create_user()
    model = SasviewModel(name=name, description=desc, owner=user, category=category)
    if commit:
        model.save()
    return model

def create_file(model=None, name='model_name.py', commit=True):
    if model is None:
        model = create_model()
    f = SimpleUploadedFile(name, b'class MyModel(Model):\n  def__init__(self):\n    print("init")')
    model_file = ModelFile(name=name, model=model, model_file=f)

    if commit:
        model_file.save()

    return model_file

def create_comment(user=None, model=None, content="This is a comment", commit=True):
    if user is None:
        user = create_user()
    if model is None:
        model = create_model()
    comment = Comment(user=user, model=model, content=content)
    if commit:
        comment.save()
    return comment


class MathJaxTests(TestCase):
    def test_home_page_does_not_load_mathjax(self):
        response = self.client.get(reverse('index'))
        self.assertNotContains(response, 'mathjax')
        self.assertNotContains(response, 'MathJax')

    def test_model_pages_load_local_mathjax(self):
        owner = create_user(sign_in=True, client=self.client)
        model = create_model(user=owner, desc=r"Inline $x$ and display \[y\]")
        script = 'mathjax/es5/tex-mml-chtml.js'
        pages = [
            reverse('view_category'),
            reverse('search') + '?query=Inline',
            reverse('detail', args=[model.id]),
            reverse('create'),
            reverse('edit', args=[model.id]),
        ]
        for url in pages:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, static(script), count=1)
                self.assertNotContains(response, 'cdn.mathjax.org')
                self.assertNotContains(response, 'MathJax.Hub')
        self.assertTrue(finders.find(script))
        self.assertTrue(finders.find('mathjax/es5/ui/safe.js'))

    def test_previews_clear_previous_math_before_typesetting(self):
        owner = create_user(sign_in=True, client=self.client)
        model = create_model(user=owner)
        for url in [reverse('create'), reverse('edit', args=[model.id])]:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertContains(response, 'MathJax.typesetClear')
                self.assertContains(response, 'MathJax.typesetPromise')


class SasviewModelTests(TestCase):

    def test_upload_date(self):
        model = create_model()
        self.assertEqual(model.upload_date.date(), timezone.now().date())

    def test_ownership(self):
        owner = create_user()
        model = create_model(user=owner)

        found_model = SasviewModel.objects.filter(owner__pk=owner.id).first()
        self.assertEqual(model, found_model)

    def test_search(self):
        model = create_model(name="Adsorbed Layer")
        response = self.client.get(reverse('search'), { 'query': 'layer' })
        self.assertContains(response, "Adsorbed Layer")

    def test_cascade_deletion(self):
        user = create_user()
        create_model(user=user)
        create_model(user=user)

        all_models = SasviewModel.objects.all()
        self.assertEqual(len(all_models), 2)

        user.delete()
        all_models = SasviewModel.objects.all()
        self.assertEqual(len(all_models), 0)

    def test_upload_example_data(self):
        model = create_model()
        post_dict = {
            'name': model.name,
            'description': model.description,
            'category': None
        }
        upload = open('marketplace/test_data/M1 [guinier]_out.txt', 'r')
        file_dict = { 'example_data': SimpleUploadedFile(upload.name, upload.read().encode()) }
        form = SasviewModelForm(post_dict, file_dict)

        self.assertTrue(form.is_valid())
        model.example_data_x = form.cleaned_data['example_data'][0]
        model.example_data_y = form.cleaned_data['example_data'][1]
        model.save()

        # Ensure file is parsed and saved correctly
        self.assertTrue(model.example_data_x.startswith("0.0005,0.0106939,0.02"))
        self.assertTrue(model.example_data_y.startswith("1.0007,0.872769,0.593"))


class ModelFileTests(TestCase):

    def test_ownership(self):
        model = create_model()
        model_file = create_file(model=model)

        found_file = ModelFile.objects.filter(model__pk=model.id).first()
        self.assertEqual(model_file, found_file)

    def test_cascade_deletion(self):
        model = create_model()
        file1 = create_file(model=model, name='file_one.py')
        file2 = create_file(model=model, name='file_two.py')

        all_files = ModelFile.objects.all()
        self.assertEqual(len(all_files), 2)

        model.delete()
        all_files = ModelFile.objects.all()
        self.assertEqual(len(all_files), 0)


class DatabaseStorageTests(TestCase):
    """File names reach the SQL as parameters, so quotes in them are harmless."""

    def test_quoted_name_round_trip(self):
        from django.core.files.base import ContentFile
        from marketplace.backends.database import DatabaseStorage
        storage = DatabaseStorage()
        name = "it's a model'); DROP TABLE x; --.py"
        self.assertFalse(storage.exists(name))
        storage._save(name, ContentFile(b"first"))
        self.assertTrue(storage.exists(name))
        storage._save(name, ContentFile(b"second"))          # the UPDATE path
        self.assertEqual(storage._open(name).read(), "second")
        self.assertGreater(storage.size(name), 0)
        storage.delete(name)
        self.assertFalse(storage.exists(name))

    def test_saved_size_matches_content_length(self):
        from django.core.files.base import ContentFile
        from marketplace.backends.database import DatabaseStorage
        storage = DatabaseStorage()
        for index, content in enumerate((b"", b"second", "\u00b5".encode("utf-8"))):
            with self.subTest(content=content):
                name = "size-test-{}.py".format(index)
                storage._save(name, ContentFile(content))
                self.assertEqual(storage.size(name), len(content))

    def test_replacement_size_matches_content_length(self):
        from django.core.files.base import ContentFile
        from marketplace.backends.database import DatabaseStorage
        storage = DatabaseStorage()
        name = "replacement-size-test.py"
        storage._save(name, ContentFile(b"original content"))
        for content in (b"second", "\u00b5".encode("utf-8"), b""):
            with self.subTest(content=content):
                storage._save(name, ContentFile(content))
                self.assertEqual(storage.size(name), len(content))


class MissingDeletionTests(TestCase):

    def setUp(self):
        self.user = create_user(sign_in=True, client=self.client)

    def test_missing_file_returns_404(self):
        response = self.client.post(reverse('delete_file',
            kwargs={'file_id': 99999}))
        self.assertEqual(response.status_code, 404)

    def test_missing_comment_returns_404(self):
        response = self.client.post(reverse('delete_comment',
            kwargs={'comment_id': 99999}))
        self.assertEqual(response.status_code, 404)

    def test_already_deleted_file_returns_404(self):
        model_file = create_file(model=create_model(user=self.user))
        url = reverse('delete_file', kwargs={'file_id': model_file.id})
        response = self.client.post(url)
        self.assertRedirects(response, reverse('edit_files',
            kwargs={'model_id': model_file.model.id}))
        self.assertFalse(ModelFile.objects.filter(pk=model_file.id).exists())
        self.assertEqual(self.client.post(url).status_code, 404)

    def test_already_deleted_comment_returns_404(self):
        comment = create_comment(user=self.user)
        url = reverse('delete_comment', kwargs={'comment_id': comment.id})
        response = self.client.post(url)
        self.assertRedirects(response, reverse('detail',
            kwargs={'model_id': comment.model.id}))
        self.assertFalse(Comment.objects.filter(pk=comment.id).exists())
        self.assertEqual(self.client.post(url).status_code, 404)

    def test_anonymous_missing_targets_require_login(self):
        anonymous_client = self.client_class()
        for view, parameter in (('delete_file', 'file_id'),
                                ('delete_comment', 'comment_id')):
            with self.subTest(view=view):
                url = reverse(view, kwargs={parameter: 99999})
                response = anonymous_client.post(url)
                self.assertRedirects(response, reverse('login') + '?next=' + url)

class UserTests(TestCase):

    def test_sign_in(self):
        user = create_user()
        self.client.post(reverse('login'),
            { 'username': user.username, 'password': 'testpassword' })

        response = self.client.get(reverse('index'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, user.username)

    def test_sign_out(self):
        user = create_user(sign_in=True, client=self.client)
        response = self.client.post(reverse('logout'), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertRedirects(response, reverse('index'))
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertContains(response, "Log In")

    def test_profile_permissions(self):
        other_user = create_user()
        current_user = create_user(sign_in=True, client=self.client)

        their_model = create_model(other_user, name="Their Model")
        my_model = create_model(current_user, name="My Model")

        response1 = self.client.get(reverse('profile', kwargs={ 'user_id': current_user.id }))
        response2 = self.client.get(reverse('profile'))

        self.assertContains(response1, current_user.email)
        self.assertContains(response2, current_user.email)
        self.assertContains(response1, "Change Password")
        self.assertContains(response2, "Change Password")
        self.assertContains(response1, "My Model")
        self.assertContains(response2, "My Model")
        self.assertNotContains(response1, "Their Model")
        self.assertNotContains(response2, "Their Model")

        response = self.client.get(reverse('profile',
            kwargs={ 'user_id': other_user.id }))
        self.assertContains(response, other_user.username)
        self.assertNotContains(response, "Change Password")
        self.assertContains(response, "Their Model")
        self.assertNotContains(response, "My Model")

    def test_model_detail_permissions(self):
        user = create_user()
        model = create_model(user=user, name="My Model")

        response = self.client.get(reverse('detail',
            kwargs={ 'model_id': model.id }))
        self.assertContains(response, "My Model")
        self.assertNotContains(response, "Edit Details")
        self.assertNotContains(response, "Delete")

        self.client.force_login(user)

        response = self.client.get(reverse('detail',
            kwargs={ 'model_id': model.id }))
        self.assertContains(response, "My Model")
        self.assertContains(response, "Edit Details")
        self.assertContains(response, "Delete")

    def test_edit_permissions(self):
        owner = create_user()
        current = create_user(sign_in=True, client=self.client)
        model = create_model(user=owner)

        response = self.client.get(reverse('edit', kwargs={ 'model_id': model.id }))
        self.assertRedirects(response, reverse('detail',
            kwargs={ 'model_id': model.id }), fetch_redirect_response=False)

        self.client.force_login(owner)

        response = self.client.get(reverse('edit',
            kwargs={ 'model_id': model.id }), follow=True)
        self.assertContains(response, "Edit")

    def test_delete_permissions(self):
        owner = create_user()
        current = create_user(sign_in=True, client=self.client)
        model = create_model(user=owner)

        # Check unauthorised user can't delete
        response = self.client.post(reverse('delete',
            kwargs={ 'model_id': model.id }))
        self.assertRedirects(response, reverse('detail',
            kwargs={ 'model_id': model.id }), fetch_redirect_response=False)

        self.client.force_login(owner)

        # Test authorised user can delete
        self.client.force_login(owner)
        response = self.client.post(reverse('delete',
            kwargs={ 'model_id': model.id }))
        self.assertRedirects(response, reverse('profile'),
            fetch_redirect_response=False)

    def test_upload_permissions(self):
        owner = create_user()
        current = create_user(sign_in=True, client=self.client)
        model = create_model(user=owner)

        # Check unauthorised user can't edit files
        response = self.client.get(reverse('edit_files',
            kwargs={ 'model_id': model.id }))
        self.assertRedirects(response, reverse('detail',
            kwargs={ 'model_id': model.id }), fetch_redirect_response=False)

        self.client.force_login(owner)
        # Check authorised user can edit files
        response = self.client.get(reverse('edit_files',
            kwargs={ 'model_id': model.id }))
        self.assertContains(response, "Upload")


    def test_file_delete_permission(self):
        owner = create_user()
        current = create_user(sign_in=True, client=self.client)
        model = create_model(user=owner)
        model_file = create_file(model=model)

        # Check unauthorised user can't delete
        response = self.client.post(reverse('delete_file',
            kwargs={ 'file_id': model_file.id }), follow=True)
        self.assertRedirects(response, reverse('detail',
            kwargs={ 'model_id': model.id }), fetch_redirect_response=False)
        my_files = ModelFile.objects.filter(model__pk=model.id)
        self.assertEqual(len(my_files), 1)

        self.client.force_login(owner)
        # Check authorised user can delete
        response = self.client.post(reverse('delete_file',
            kwargs={ 'file_id': model_file.id }))
        self.assertRedirects(response, reverse('edit_files',
            kwargs={ 'model_id': model.id }), fetch_redirect_response=False)
        my_files = ModelFile.objects.filter(model__pk=model.id)
        self.assertEqual(len(my_files), 0)

    def test_comment_delete_permission(self):
        owner = create_user()
        comment = create_comment(user=owner)
        current = create_user(sign_in=True, client=self.client)

        # Check unauthorised user can't delete
        response = self.client.post(reverse('delete_comment',
            kwargs={ 'comment_id': comment.id }))
        self.assertRedirects(response, reverse('detail',
            kwargs={ 'model_id': comment.model.id }))
        my_comments = Comment.objects.filter(user__pk=owner.id)
        self.assertEqual(len(my_comments), 1)

        # Check authorised user can delete
        self.client.force_login(owner)
        response = self.client.post(reverse('delete_comment',
            kwargs={ 'comment_id': comment.id }))
        self.assertRedirects(response, reverse('detail',
            kwargs={ 'model_id': comment.model.id }))
        my_comments = Comment.objects.filter(user__pk=owner.id)
        self.assertEqual(len(my_comments), 0)

    def test_verification_permissions(self):
        user = create_user(sign_in=True, client=self.client)
        model = create_model(user=user)

        # Check unauthorised user can't verify
        response = self.client.post(reverse('verify', kwargs={'model_id':model.id}),
            follow=True)
        self.assertContains(response, "not been verified")

        user.is_staff = True
        user.first_name = "Someone"
        user.save()

        # Check authorised user can verify
        response = self.client.post(reverse('verify', kwargs={'model_id':model.id}),
            follow=True)
        self.assertContains(response, "Verified by {}".format(user.first_name))

    def test_toggle_library_permissions(self):
        user = create_user(sign_in=True, client=self.client)
        model = create_model(user=user)

        # Check unauthorised user can't toggle library status
        response = self.client.post(reverse('toggle_in_library', kwargs={ 'model_id': model.id }),
            follow=True)
        self.assertContains(response, "not currently included")

        user.is_staff = True
        user.save()

        # Check authorised user can toggle library status
        response = self.client.post(reverse('toggle_in_library', kwargs={ 'model_id': model.id }),
            follow=True)
        self.assertContains(response, "is included in")

    def test_voting_permissions(self):
        user = create_user(sign_in=True, client=self.client)
        model = create_model(user=user)

        response = self.client.post(reverse('vote', kwargs={ 'model_id': model.id }),
            { 'vote': 'up' }, follow=True)
        self.assertContains(response, "You cannot vote on your own model")
        self.assertEqual(model.score, 0)

        new_user = create_user(sign_in=True, client=self.client)

        response = self.client.post(reverse('vote', kwargs={ 'model_id': model.id }),
            { 'vote': 'up' }, follow=True)
        self.assertContains(response, "Vote successful.")
        model.refresh_from_db()
        self.assertEqual(model.score, 1)

    def test_own_profile_requires_login(self):
        url = reverse('profile')
        response = self.client.get(url)
        self.assertRedirects(response, reverse('login') + '?next=' + url)

        # Other users' profiles stay public
        other_user = create_user()
        response = self.client.get(reverse('profile',
            kwargs={ 'user_id': other_user.id }))
        self.assertContains(response, other_user.username)


class StateChangingActionTests(TestCase):
    """Actions that change data accept only a POST carrying a CSRF token."""

    def setUp(self):
        self.owner = create_user()
        self.owner.is_staff = True
        self.owner.save()
        self.model = create_model(user=self.owner)
        self.model_file = create_file(model=self.model)
        self.comment = create_comment(user=self.owner, model=self.model)
        self.actions = [
            ('vote', { 'model_id': self.model.id }),
            ('delete', { 'model_id': self.model.id }),
            ('verify', { 'model_id': self.model.id }),
            ('toggle_in_library', { 'model_id': self.model.id }),
            ('delete_file', { 'file_id': self.model_file.id }),
            ('delete_comment', { 'comment_id': self.comment.id }),
        ]

    def assertNothingChanged(self):
        self.model.refresh_from_db()
        self.assertFalse(self.model.verified)
        self.assertFalse(self.model.in_library)
        self.assertTrue(ModelFile.objects.filter(pk=self.model_file.id).exists())
        self.assertTrue(Comment.objects.filter(pk=self.comment.id).exists())
        self.assertFalse(Vote.objects.exists())

    def test_get_is_refused(self):
        self.client.force_login(self.owner)
        for view, kwargs in self.actions:
            with self.subTest(view=view):
                response = self.client.get(reverse(view, kwargs=kwargs)
                    + '?vote=up')
                self.assertEqual(response.status_code, 405)
        self.assertNothingChanged()

    def test_post_without_csrf_token_is_refused(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)
        for view, kwargs in self.actions:
            with self.subTest(view=view):
                response = client.post(reverse(view, kwargs=kwargs),
                    { 'vote': 'up' })
                self.assertEqual(response.status_code, 403)
        self.assertNothingChanged()

    def test_anonymous_post_redirects_to_login(self):
        for view, kwargs in self.actions:
            with self.subTest(view=view):
                url = reverse(view, kwargs=kwargs)
                response = self.client.post(url, { 'vote': 'up' })
                self.assertRedirects(response, reverse('login') + '?next=' + url,
                    fetch_redirect_response=False)
        self.assertNothingChanged()

    def test_buttons_are_forms_with_csrf_token(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse('detail',
            kwargs={ 'model_id': self.model.id }))
        for view, kwargs in self.actions:
            if view in ('vote', 'delete_file'):
                continue
            with self.subTest(view=view):
                self.assertContains(response, '<form action="{}" method="post"'
                    .format(reverse(view, kwargs=kwargs)))
        self.assertContains(response, 'csrfmiddlewaretoken')

        response = self.client.get(reverse('edit_files',
            kwargs={ 'model_id': self.model.id }))
        self.assertContains(response, '<form action="{}" method="post"'.format(
            reverse('delete_file', kwargs={ 'file_id': self.model_file.id })))

        self.client.force_login(create_user())
        response = self.client.get(reverse('detail',
            kwargs={ 'model_id': self.model.id }))
        self.assertContains(response, '<form action="{}" method="post"'.format(
            reverse('vote', kwargs={ 'model_id': self.model.id })))


class CommentTests(TestCase):

    def test_time(self):
        comment = create_comment()
        self.assertEqual(comment.time.date(), timezone.now().date())

    def test_user_delete(self):
        user = create_user()
        create_comment(user=user)
        create_comment(user=user)

        my_comments = Comment.objects.filter(user__pk=user.id)
        self.assertEqual(len(my_comments), 2)

        user.delete()
        my_comments = Comment.objects.all()
        self.assertEqual(len(my_comments), 0)

    def test_model_delete(self):
        model = create_model()
        create_comment(model=model)
        create_comment(model=model)

        comments = Comment.objects.filter(model__pk=model.id).all()
        self.assertEqual(len(comments), 2)

        model.delete()
        comments = Comment.objects.all()
        self.assertEqual(len(comments), 0)


class VoteTests(TestCase):

    def test_update_score(self):
        model = create_model()
        user = create_user()

        vote = Vote(model=model, user=user, value=1)
        vote.save()

        self.assertEqual(model.score, 1)

    def test_delete_vote(self):
        model = create_model()
        user = create_user()

        vote = Vote(model=model, user=user, value=1)
        vote.save()
        vote.delete()

        self.assertEqual(model.score, 0)

    def test_change_vote(self):
        model = create_model()
        user = create_user(sign_in=True, client=self.client)

        response = self.client.post(reverse('vote', kwargs={ 'model_id': model.id }),
            { 'vote': 'up' }, follow=True)
        model.refresh_from_db()
        self.assertEqual(model.score, 1)

        response = self.client.post(reverse('vote', kwargs={ 'model_id': model.id }),
            { 'vote': 'down' }, follow=True)
        model.refresh_from_db()
        self.assertEqual(model.score, -1)
        self.assertEqual(Vote.objects.filter(model=model).count(), 1)

    def test_repeated_vote_counts_once(self):
        model = create_model()
        create_user(sign_in=True, client=self.client)
        url = reverse('vote', kwargs={ 'model_id': model.id })

        for i in range(3):
            self.client.post(url, { 'vote': 'up' })
        model.refresh_from_db()
        self.assertEqual(model.score, 1)

    def test_invalid_vote_changes_nothing(self):
        # An invalid vote used to undo the user's previous vote and then fail,
        # so repeating it pushed the score up by one each time
        model = create_model()
        create_user(sign_in=True, client=self.client)
        url = reverse('vote', kwargs={ 'model_id': model.id })

        self.client.post(url, { 'vote': 'up' })
        for data in ({ 'vote': 'bogus' }, {}, { 'vote': 'bogus' }):
            with self.subTest(data=data):
                response = self.client.post(url, data)
                self.assertEqual(response.status_code, 400)
        self.client.post(url, { 'vote': 'up' })

        model.refresh_from_db()
        self.assertEqual(model.score, 1)
        self.assertEqual(Vote.objects.get(model=model).value, 1)

    def test_one_vote_per_user_and_model(self):
        model = create_model()
        user = create_user()
        Vote.objects.create(model=model, user=user, value=1)

        with self.assertRaises(IntegrityError), transaction.atomic():
            Vote.objects.create(model=model, user=user, value=1)

    def test_score_follows_votes_when_voter_deleted(self):
        model = create_model()
        voters = [create_user() for i in range(3)]
        for user in voters:
            Vote.objects.create(model=model, user=user, value=1)
        model.refresh_from_db()
        self.assertEqual(model.score, 3)

        voters[0].delete()
        model.refresh_from_db()
        self.assertEqual(model.score, 2)

    def test_migration_recounts_scores(self):
        # Migration 0021 recomputes every score from the votes, which repairs
        # any score pushed up by the old invalid-vote bug
        from importlib import import_module
        from django.apps import apps
        migration = import_module(
            'marketplace.migrations.0021_vote_unique_per_user_and_model')

        model = create_model()
        Vote.objects.create(model=model, user=create_user(), value=1)
        unvoted = create_model()
        SasviewModel.objects.filter(pk=model.pk).update(score=4)
        SasviewModel.objects.filter(pk=unvoted.pk).update(score=2)

        migration.remove_duplicate_votes_and_recount(apps, None)
        model.refresh_from_db()
        unvoted.refresh_from_db()
        self.assertEqual(model.score, 1)
        self.assertEqual(unvoted.score, 0)

class CategoryTests(TestCase):

    def test_delete_model(self):
        category = Category(name="Shapes")
        category.save()
        model = create_model(category=category)

        self.assertEqual(model.category, category)

        category.delete()
        model.refresh_from_db()
        self.assertIsNone(model.category)


class SearchTests(TestCase):

    def test_search_name(self):
        model = create_model(name="Guinier-Porod")
        response = self.client.get(reverse('search'), { 'query': 'Guinier' })
        self.assertContains(response, "Guinier-Porod")

    def test_search_description(self):
        model = create_model(name="Guinier-Porod", desc="Blah blah keyword blah")
        response = self.client.get(reverse('search'), { 'query': 'keyword' })
        self.assertContains(response, "Guinier-Porod")

    def test_search_verified(self):
        model = create_model(name="Guinier-Porod", desc="Blah blah keyword blah")
        staff = create_user()
        staff.is_staff = True
        staff.save()

        response = self.client.get(reverse('search'), { 'query': 'keyword', 'verified': '1' })
        self.assertContains(response, "no results")

        model.verify(staff)

        response = self.client.get(reverse('search'), { 'query': 'keyword', 'verified': '1' })
        self.assertContains(response, "Guinier-Porod")


class DeployedVersionTagTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(deploy_info.read_deployed.cache_clear)
        deploy_info.read_deployed.cache_clear()

    def render(self):
        return Template("{% load deploy_info %}{% deployed_version %}").render(Context())

    def test_no_file_shows_unknown(self):
        with mock.patch.object(deploy_info, "DEPLOYED_FILE", Path(self.tmp.name) / "DEPLOYED"):
            self.assertEqual(self.render(), "version unknown")

    def test_file_shows_linked_short_sha(self):
        path = Path(self.tmp.name) / "DEPLOYED"
        path.write_text("34840cb69e6105ce45d463445f02067f05e67c51 master 2026-09-22T16:38Z\n")
        with mock.patch.object(deploy_info, "DEPLOYED_FILE", path):
            html = self.render()
        self.assertIn('/commit/34840cb69e6105ce45d463445f02067f05e67c51">34840cb</a>', html)
        self.assertIn("(master, deployed 2026-09-22)", html)

    def test_base_template_has_footer(self):
        with mock.patch.object(deploy_info, "DEPLOYED_FILE", Path(self.tmp.name) / "DEPLOYED"):
            response = self.client.get(reverse("index"))
        self.assertContains(response, '<footer class="container site-footer">')
        self.assertContains(response, "version unknown")
