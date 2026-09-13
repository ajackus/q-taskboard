# Terminal Log

This log is assembled from the actual commands run against the app (Docker Compose stack:
Postgres 16 + Django backend + Vite frontend), in the order the assignment specifies.
(`terminal_log.txt` in this repo is a raw `script -a` capture from a local terminal session
covering the same ground — it's kept for reference but is not used here because line-redraws
and retyped keystrokes make it unreliable to quote directly.)

## 1. Setup

```
$ git config core.hooksPath .git-hooks && chmod +x .git-hooks/*
$ cp .env.example .env
$ docker compose up -d --build
 Image q-taskboard-backend Built
 Image q-taskboard-frontend Built
 Container q-taskboard-db-1        Running
 Container q-taskboard-backend-1   Started
 Container q-taskboard-frontend-1  Started

$ docker compose exec -T backend python manage.py migrate
Operations to perform:
  Apply all migrations: auth, contenttypes, projects, users
Running migrations:
  No migrations to apply.

$ docker compose exec -T backend python manage.py seed
seeding...
seed complete.
login with any of these (password: password123):
  meera@taskboard.dev   — admin on Q3 Launch, Internal Tools
  arjun@taskboard.dev   — admin on Onboarding, member on Q3 Launch
  kavya@example.com     — member on Q3 Launch
  dev@example.com       — viewer on Q3 Launch
  lina@example.com      — member on Onboarding
```

## 2. Initial test run (baseline, before any fixes)

```
$ docker compose exec -T backend python -m pytest -v
collected 15 items

projects/tests.py::TestProjects::test_create_project PASSED
projects/tests.py::TestProjects::test_list_only_returns_member_projects PASSED
projects/tests.py::TestProjects::test_get_project_detail PASSED
projects/tests.py::TestProjects::test_non_member_cannot_view_project PASSED
projects/tests.py::TestTasks::test_create_task PASSED
projects/tests.py::TestTasks::test_viewers_cannot_create_tasks PASSED
projects/tests.py::TestTasks::test_delete_task_requires_membership PASSED
users/tests.py::TestRegister::test_creates_user_and_returns_token PASSED
users/tests.py::TestRegister::test_rejects_short_password PASSED
users/tests.py::TestRegister::test_rejects_duplicate_email PASSED
users/tests.py::TestRegister::test_rejects_missing_name PASSED
users/tests.py::TestLogin::test_returns_token_on_valid_credentials PASSED
users/tests.py::TestLogin::test_rejects_wrong_password PASSED
users/tests.py::TestLogin::test_rejects_missing_email PASSED
users/tests.py::TestLogin::test_rejects_unknown_email PASSED

======================= 15 passed, 16 warnings in 2.70s ========================

$ docker compose exec -T frontend npm test
 ✓ src/tests/schemas.test.ts (6 tests) 2ms
 ✓ src/tests/TaskCard.test.tsx (3 tests) 38ms

 Test Files  2 passed (2)
      Tests  9 passed (9)
```

Notably absent: any test exercising authorization on `PATCH /api/tasks/:id` — see below.

## 3. Bug proof — before the fix (see `REVIEW.md` #1 and #2)

### 3a. Broken access control on task PATCH

`dev@example.com` is a viewer on *Q3 Launch* and has **no membership at all** on *Customer
Onboarding Revamp*.

```
$ curl -s -o /dev/null -w "GET project detail status: %{http_code}\n" \
  "http://localhost:8000/api/projects/$ONBOARDING_ID" -H "Authorization: Bearer $DEV_TOKEN"
GET project detail status: 403

$ curl -s -w "\nHTTP status: %{http_code}\n" -X PATCH "http://localhost:8000/api/tasks/$TASK_ID" \
  -H "Authorization: Bearer $DEV_TOKEN" -H "Content-Type: application/json" \
  -d '{"title":"PWNED by a non-member viewer","status":"done"}'
{"task":{"id":"0425dc38-...","title":"PWNED by a non-member viewer", ... }}
HTTP status: 200
```

A user with zero access to the project silently rewrote a task in it.

### 3b. SQL injection in task search

Logged in as `arjun@taskboard.dev`, an ordinary `member` — dumping the entire `users` table
(including password hashes) through the search box:

```
$ curl -s -G "http://localhost:8000/api/projects/$LAUNCH_ID/tasks" \
  -H "Authorization: Bearer $ARJUN_TOKEN" \
  --data-urlencode "q=X') UNION SELECT id, '$LAUNCH_ID', email, password, 'leak', NULL, id, 0, created_at, updated_at FROM users -- "
{
  "tasks": [
    {"title": "meera@taskboard.dev", "description": "pbkdf2_sha256$1000000$i0oySKktxHck6zzQGYO5OM$8Ln9ew32NILuKSnX3aukvw2yixiTegJY5Dmp50RVvQM=", ...},
    {"title": "dev@example.com",     "description": "pbkdf2_sha256$1000000$aogRPd8bS20zATH2hhJAhe$T9ulov73WDjoDQym3X7vD8asogP5OzgDZcaAKO0nac4=", ...},
    {"title": "arjun@taskboard.dev", "description": "pbkdf2_sha256$1000000$wsMJVMOrc3oeWuNt6j2zrJ$M2lO0V40HDT7+kda7HqoeLOv1tA0+odI4EKDFKm9GR4=", ...},
    ...
  ]
}
```

Database reseeded immediately after capturing both PoCs to restore clean seed data.

## 4. Fix proof — after the fix (Part 2: broken access control on task PATCH)

`TaskDetailView.patch` now runs the same `_get_membership` + `_can_edit_tasks(role)` guard used
by create/delete. Two new regression tests added first (`test_non_member_cannot_update_task`,
`test_viewer_cannot_update_task`), confirmed failing against the old code, then the fix applied:

```
$ docker compose exec -T backend python -m pytest projects/tests.py -v -k "update_task"
FAILED projects/tests.py::TestTasks::test_non_member_cannot_update_task - assert 200 == 403
FAILED projects/tests.py::TestTasks::test_viewer_cannot_update_task - assert 200 == 403
2 failed, 7 deselected in 0.86s

# ... fix applied to backend/projects/views.py ...

$ docker compose exec -T backend python -m pytest -v
======================= 17 passed, 20 warnings in 3.33s ========================
```

Live re-run of the same exploit from step 3a, after the fix:

```
$ curl -s -w "\nHTTP status: %{http_code}\n" -X PATCH "http://localhost:8000/api/tasks/$TASK_ID" \
  -H "Authorization: Bearer $DEV_TOKEN" -H "Content-Type: application/json" \
  -d '{"title":"PWNED by a non-member viewer","status":"done"}'
{"error":"forbidden"}
HTTP status: 403

# sanity: a legitimate admin/member on the project can still update
$ curl -s -w "\nHTTP status: %{http_code}\n" -X PATCH "http://localhost:8000/api/tasks/$TASK_ID" \
  -H "Authorization: Bearer $ARJUN_TOKEN" -H "Content-Type: application/json" \
  -d '{"title":"Map current onboarding funnel"}'
{"task":{"id":"...","title":"Map current onboarding funnel", ...}}
HTTP status: 200
```

Database reseeded again afterward.

## 5. Part 3c — Airtable export demo

```
$ docker compose up -d backend   # picks up AIRTABLE_API_KEY / AIRTABLE_BASE_ID / AIRTABLE_TABLE_NAME

$ curl -s -w "\nHTTP status: %{http_code}\n" -X POST \
  "http://localhost:8000/api/projects/$LAUNCH_ID/export" -H "Authorization: Bearer $MEERA_TOKEN"
{"exported":7,"failed":0,"errors":[]}
HTTP status: 200
```

Second run of the same export, to prove it's safe to re-run:

```
$ curl -s -w "\nHTTP status: %{http_code}\n" -X POST \
  "http://localhost:8000/api/projects/$LAUNCH_ID/export" -H "Authorization: Bearer $MEERA_TOKEN"
{"exported":7,"failed":0,"errors":[]}
HTTP status: 200
```

Verified directly against the Airtable API that the base holds exactly 7 of our records after
both runs (no duplicates) — upsert keyed on the `TaskBoard ID` field:

```
$ curl -s "https://api.airtable.com/v0/$AIRTABLE_BASE_ID/$AIRTABLE_TABLE_NAME" \
  -H "Authorization: Bearer $AIRTABLE_API_KEY"
- QA the new signup flow end-to-end | To Do | Arjun Rao | 7443b1d6-880d-442c-9cc1-2eaf5ab69e1f
- Prepare customer email blast | To Do | Kavya Reddy | cfa4e749-54f2-4fac-b553-94d0e206b1c5
- Record demo video | In Progress | Kavya Reddy | 67fa4f82-0b67-4fce-8076-9389dc4f30d7
- Finalize launch date with marketing | Done | Meera Iyer | bb8621f2-6363-4ad6-a13f-5b275c2e330e
- Update pricing page copy | To Do | None | 54e2a288-b6db-4fa9-b224-5c9e9175cbdf
- Draft press release | Review | Arjun Rao | 3e11d2ee-943e-4bea-838a-2f74afee2a6e
- Set up analytics dashboards | In Progress | Arjun Rao | fafd5edc-b0b0-49c1-ab5e-594369369885
```

(3 pre-existing blank rows in that table from before this feature was built are unrelated and
untouched.) Share link: see the Airtable base referenced in the screenshot shared during
development — base `appdx9UCtHtskX69G`, table `Task`.

Unit tests (`TestExport`, using `airtable_mock.py`'s `MockAirtableTable` double, no network) cover:
membership/role enforcement, correct field mapping, idempotent re-run, and continuing past a
single failed record.

## 6. Part 3a — Task comments demo

```
$ curl -s -X POST "http://localhost:8000/api/tasks/$TASK_ID/comments" \
  -H "Authorization: Bearer $MEERA_TOKEN" -H "Content-Type: application/json" \
  -d '{"body":"Kicking off this task."}'
{"comment":{"id":"e9189685-...","body":"Kicking off this task.","created_at":"2026-09-13T22:38:35.162645Z","author":{"id":"...","email":"meera@taskboard.dev","name":"Meera Iyer"}}}

# dev (viewer on Q3 Launch) tries to post -> blocked
$ curl -s -w "\nstatus:%{http_code}\n" -X POST "http://localhost:8000/api/tasks/$TASK_ID/comments" \
  -H "Authorization: Bearer $DEV_TOKEN" -H "Content-Type: application/json" \
  -d '{"body":"sneaky"}'
{"error":"viewers cannot post comments"}
status:403

# dev (viewer) can still read the thread
$ curl -s -w "\nstatus:%{http_code}\n" "http://localhost:8000/api/tasks/$TASK_ID/comments" \
  -H "Authorization: Bearer $DEV_TOKEN"
{"comments":[{"id":"e9189685-...","body":"Kicking off this task.", ...}]}
status:200
```

Database reseeded afterward. See `REVIEW.md`/session notes for the full test list
(`TestComments`, 6 tests: post, chronological ordering with author, viewer read-only, non-member
blocked entirely, no route exists to edit/delete a comment, empty body rejected).

## 7. Final test run

```
$ docker compose exec -T backend python -m pytest -v
collected 28 items
... all PASSED ...
======================= 28 passed, 41 warnings in 6.25s ========================

$ docker compose exec -T frontend npm test
 ✓ src/tests/schemas.test.ts (6 tests)
 ✓ src/tests/TaskCard.test.tsx (3 tests)
 Test Files  2 passed (2)
      Tests  9 passed (9)
```
