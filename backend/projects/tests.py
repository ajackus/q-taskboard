import pytest
from rest_framework.test import APIClient
from users.models import User
from projects.models import Project, Membership, Task, Comment
from projects import airtable_client
from projects.airtable_mock import MockAirtableTable


@pytest.fixture
def client():
    return APIClient()


@pytest.fixture
def user(db):
    return User.objects.create_user(email='meera@taskboard.dev', name='Meera Iyer', password='password123')


@pytest.fixture
def auth_client(client, user):
    response = client.post('/api/auth/login', {
        'email': 'meera@taskboard.dev',
        'password': 'password123',
    }, format='json')
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['token']}")
    return client


@pytest.mark.django_db
class TestProjects:
    def test_create_project(self, auth_client, user):
        response = auth_client.post('/api/projects', {'name': 'My Project'}, format='json')
        assert response.status_code == 201
        assert response.data['project']['name'] == 'My Project'

    def test_list_only_returns_member_projects(self, auth_client, user):
        p1 = Project.objects.create(name='Mine', owner=user)
        Membership.objects.create(user=user, project=p1, role='admin')
        other = User.objects.create_user(email='other@example.com', name='Other', password='password123')
        p2 = Project.objects.create(name='Not Mine', owner=other)
        Membership.objects.create(user=other, project=p2, role='admin')

        response = auth_client.get('/api/projects')
        assert response.status_code == 200
        names = [p['name'] for p in response.data['projects']]
        assert 'Mine' in names
        assert 'Not Mine' not in names

    def test_get_project_detail(self, auth_client, user):
        project = Project.objects.create(name='My Project', owner=user)
        Membership.objects.create(user=user, project=project, role='admin')

        response = auth_client.get(f'/api/projects/{project.id}')
        assert response.status_code == 200
        assert response.data['project']['name'] == 'My Project'

    def test_non_member_cannot_view_project(self, client, user):
        owner = User.objects.create_user(email='owner@example.com', name='Owner', password='password123')
        project = Project.objects.create(name='Private', owner=owner)
        Membership.objects.create(user=owner, project=project, role='admin')

        resp = client.post('/api/auth/login', {'email': 'meera@taskboard.dev', 'password': 'password123'}, format='json')
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.data['token']}")

        response = client.get(f'/api/projects/{project.id}')
        assert response.status_code == 403


@pytest.mark.django_db
class TestTasks:
    def test_create_task(self, auth_client, user):
        project = Project.objects.create(name='P', owner=user)
        Membership.objects.create(user=user, project=project, role='admin')

        response = auth_client.post(f'/api/projects/{project.id}/tasks', {'title': 'Do a thing'}, format='json')
        assert response.status_code == 201
        assert response.data['task']['title'] == 'Do a thing'

    def test_viewers_cannot_create_tasks(self, client, user):
        owner = User.objects.create_user(email='owner@example.com', name='Owner', password='password123')
        project = Project.objects.create(name='P', owner=owner)
        Membership.objects.create(user=owner, project=project, role='admin')
        Membership.objects.create(user=user, project=project, role='viewer')

        resp = client.post('/api/auth/login', {'email': 'meera@taskboard.dev', 'password': 'password123'}, format='json')
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.data['token']}")

        response = client.post(f'/api/projects/{project.id}/tasks', {'title': 'A task'}, format='json')
        assert response.status_code == 403

    def test_delete_task_requires_membership(self, client, user):
        owner = User.objects.create_user(email='owner@example.com', name='Owner', password='password123')
        project = Project.objects.create(name='P', owner=owner)
        Membership.objects.create(user=owner, project=project, role='admin')
        task = Task.objects.create(project=project, title='A task', created_by=owner)

        resp = client.post('/api/auth/login', {'email': 'meera@taskboard.dev', 'password': 'password123'}, format='json')
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.data['token']}")

        response = client.delete(f'/api/tasks/{task.id}')
        assert response.status_code == 403

    def test_non_member_cannot_update_task(self, client, user):
        owner = User.objects.create_user(email='owner@example.com', name='Owner', password='password123')
        project = Project.objects.create(name='P', owner=owner)
        Membership.objects.create(user=owner, project=project, role='admin')
        task = Task.objects.create(project=project, title='A task', created_by=owner)

        resp = client.post('/api/auth/login', {'email': 'meera@taskboard.dev', 'password': 'password123'}, format='json')
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.data['token']}")

        response = client.patch(f'/api/tasks/{task.id}', {'title': 'hijacked'}, format='json')
        assert response.status_code == 403
        task.refresh_from_db()
        assert task.title == 'A task'

    def test_viewer_cannot_update_task(self, client, user):
        owner = User.objects.create_user(email='owner@example.com', name='Owner', password='password123')
        project = Project.objects.create(name='P', owner=owner)
        Membership.objects.create(user=owner, project=project, role='admin')
        Membership.objects.create(user=user, project=project, role='viewer')
        task = Task.objects.create(project=project, title='A task', created_by=owner)

        resp = client.post('/api/auth/login', {'email': 'meera@taskboard.dev', 'password': 'password123'}, format='json')
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.data['token']}")

        response = client.patch(f'/api/tasks/{task.id}', {'title': 'hijacked'}, format='json')
        assert response.status_code == 403
        task.refresh_from_db()
        assert task.title == 'A task'


@pytest.mark.django_db
class TestExport:
    def _login(self, client, email='meera@taskboard.dev'):
        resp = client.post('/api/auth/login', {'email': email, 'password': 'password123'}, format='json')
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.data['token']}")

    def test_export_requires_membership(self, client, user):
        owner = User.objects.create_user(email='owner@example.com', name='Owner', password='password123')
        project = Project.objects.create(name='P', owner=owner)
        Membership.objects.create(user=owner, project=project, role='admin')

        self._login(client)
        response = client.post(f'/api/projects/{project.id}/export')
        assert response.status_code == 403

    def test_viewer_cannot_export(self, client, user):
        owner = User.objects.create_user(email='owner@example.com', name='Owner', password='password123')
        project = Project.objects.create(name='P', owner=owner)
        Membership.objects.create(user=owner, project=project, role='admin')
        Membership.objects.create(user=user, project=project, role='viewer')

        self._login(client)
        response = client.post(f'/api/projects/{project.id}/export')
        assert response.status_code == 403

    def test_export_pushes_tasks_to_airtable(self, client, user, monkeypatch):
        project = Project.objects.create(name='P', owner=user)
        Membership.objects.create(user=user, project=project, role='admin')
        t1 = Task.objects.create(project=project, title='Task one', status='todo', created_by=user)
        t2 = Task.objects.create(project=project, title='Task two', status='done', assignee=user, created_by=user)

        mock_table = MockAirtableTable()
        monkeypatch.setattr(airtable_client, 'get_table', lambda: mock_table)

        self._login(client)
        response = client.post(f'/api/projects/{project.id}/export')

        assert response.status_code == 200
        assert response.data['exported'] == 2
        assert response.data['failed'] == 0
        assert mock_table.records[str(t1.id)]['Title'] == 'Task one'
        assert mock_table.records[str(t2.id)]['Assignee'] == user.name

    def test_export_is_idempotent_on_rerun(self, client, user, monkeypatch):
        project = Project.objects.create(name='P', owner=user)
        Membership.objects.create(user=user, project=project, role='admin')
        Task.objects.create(project=project, title='Task one', status='todo', created_by=user)

        mock_table = MockAirtableTable()
        monkeypatch.setattr(airtable_client, 'get_table', lambda: mock_table)

        self._login(client)
        first = client.post(f'/api/projects/{project.id}/export')
        second = client.post(f'/api/projects/{project.id}/export')

        assert first.status_code == 200 and second.status_code == 200
        assert mock_table.calls == 2
        assert len(mock_table.records) == 1  # re-exporting updates, doesn't duplicate

    def test_export_continues_after_single_record_failure(self, client, user, monkeypatch):
        project = Project.objects.create(name='P', owner=user)
        Membership.objects.create(user=user, project=project, role='admin')
        Task.objects.create(project=project, title='Good task', status='todo', created_by=user)
        Task.objects.create(project=project, title='Bad task', status='todo', created_by=user)

        mock_table = MockAirtableTable(fail_titles={'Bad task'})
        monkeypatch.setattr(airtable_client, 'get_table', lambda: mock_table)

        self._login(client)
        response = client.post(f'/api/projects/{project.id}/export')

        assert response.status_code == 200
        assert response.data['exported'] == 1
        assert response.data['failed'] == 1
        assert len(response.data['errors']) == 1
        assert 'Good task' in [r['Title'] for r in mock_table.records.values()]


@pytest.mark.django_db
class TestComments:
    def _login(self, client, email='meera@taskboard.dev'):
        resp = client.post('/api/auth/login', {'email': email, 'password': 'password123'}, format='json')
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.data['token']}")

    def test_member_can_post_comment(self, client, user):
        project = Project.objects.create(name='P', owner=user)
        Membership.objects.create(user=user, project=project, role='member')
        task = Task.objects.create(project=project, title='A task', created_by=user)

        self._login(client)
        response = client.post(f'/api/tasks/{task.id}/comments', {'body': 'looks good'}, format='json')

        assert response.status_code == 201
        assert response.data['comment']['body'] == 'looks good'
        assert response.data['comment']['author']['email'] == 'meera@taskboard.dev'

    def test_comments_listed_chronologically_with_author(self, client, user):
        owner = User.objects.create_user(email='owner@example.com', name='Owner', password='password123')
        project = Project.objects.create(name='P', owner=owner)
        Membership.objects.create(user=owner, project=project, role='admin')
        Membership.objects.create(user=user, project=project, role='member')
        task = Task.objects.create(project=project, title='A task', created_by=owner)
        first = Comment.objects.create(task=task, author=owner, body='first')
        second = Comment.objects.create(task=task, author=user, body='second')

        self._login(client)
        response = client.get(f'/api/tasks/{task.id}/comments')

        assert response.status_code == 200
        bodies = [c['body'] for c in response.data['comments']]
        assert bodies == ['first', 'second']
        assert response.data['comments'][0]['author']['name'] == 'Owner'
        assert response.data['comments'][1]['id'] == str(second.id)
        assert response.data['comments'][0]['id'] == str(first.id)

    def test_viewer_can_read_but_not_post(self, client, user):
        owner = User.objects.create_user(email='owner@example.com', name='Owner', password='password123')
        project = Project.objects.create(name='P', owner=owner)
        Membership.objects.create(user=owner, project=project, role='admin')
        Membership.objects.create(user=user, project=project, role='viewer')
        task = Task.objects.create(project=project, title='A task', created_by=owner)
        Comment.objects.create(task=task, author=owner, body='visible to viewer')

        self._login(client)

        read_response = client.get(f'/api/tasks/{task.id}/comments')
        assert read_response.status_code == 200
        assert len(read_response.data['comments']) == 1

        write_response = client.post(f'/api/tasks/{task.id}/comments', {'body': 'nope'}, format='json')
        assert write_response.status_code == 403
        assert Comment.objects.filter(task=task).count() == 1

    def test_non_member_cannot_read_or_post_comments(self, client, user):
        owner = User.objects.create_user(email='owner@example.com', name='Owner', password='password123')
        project = Project.objects.create(name='P', owner=owner)
        Membership.objects.create(user=owner, project=project, role='admin')
        task = Task.objects.create(project=project, title='A task', created_by=owner)

        self._login(client)

        assert client.get(f'/api/tasks/{task.id}/comments').status_code == 403
        assert client.post(f'/api/tasks/{task.id}/comments', {'body': 'nope'}, format='json').status_code == 403
        assert Comment.objects.filter(task=task).count() == 0

    def test_comments_cannot_be_edited_or_deleted(self, client, user):
        project = Project.objects.create(name='P', owner=user)
        Membership.objects.create(user=user, project=project, role='admin')
        task = Task.objects.create(project=project, title='A task', created_by=user)
        comment = Comment.objects.create(task=task, author=user, body='original')

        self._login(client)

        # no route exists for mutating a single comment - append-only by design
        assert client.patch(f'/api/comments/{comment.id}', {'body': 'edited'}, format='json').status_code == 404
        assert client.delete(f'/api/comments/{comment.id}').status_code == 404
        comment.refresh_from_db()
        assert comment.body == 'original'

    def test_empty_comment_body_rejected(self, client, user):
        project = Project.objects.create(name='P', owner=user)
        Membership.objects.create(user=user, project=project, role='admin')
        task = Task.objects.create(project=project, title='A task', created_by=user)

        self._login(client)
        response = client.post(f'/api/tasks/{task.id}/comments', {'body': '   '}, format='json')
        assert response.status_code == 400
        assert Comment.objects.filter(task=task).count() == 0
