# Code Review — TaskBoard

Findings are ranked by business impact. Setup, baseline test run, and bug PoCs are also captured verbatim in `TERMINAL_LOG.md`.

---

## 1. Broken access control — any authenticated user can edit any task in any project

- **File:** [backend/projects/views.py:164-185](backend/projects/views.py#L164-L185) (`TaskDetailView.patch`)
- **Category:** Security (CWE-862 Missing Authorization)
- **Severity:** Critical

`TaskDetailView.patch` loads the task by ID and saves it — there is no membership lookup and no role check, unlike every other mutating endpoint in the file (`TaskListCreateView.post`, `TaskDetailView.delete`, `MemberAddView.post` all call `_get_membership` first). Any authenticated user, whether or not they belong to the project — including a `viewer` — can rewrite the title, description, status, or assignee of any task, just by knowing its UUID. This isn't just a theoretical API gap: the frontend's `TaskDetail.tsx` calls this same endpoint with no client-side role gating either, so a viewer can silently edit tasks through the normal UI (delete is correctly blocked with a 403 and an error banner; save is not).

**Fix:** add the same `_get_membership` + `_can_edit_tasks(role)` guard used by `create`/`delete` before mutating the task.

**Proof (see `TERMINAL_LOG.md` for full output):** `dev@example.com` is a viewer on *Q3 Launch* and has **no membership at all** on *Customer Onboarding Revamp*. Confirmed they're locked out of reading that project (`403`), then PATCH the task anyway:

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

---

## 2. SQL injection in task search

- **File:** [backend/projects/views.py:110-123](backend/projects/views.py#L110-L123) (`TaskListCreateView.get`)
- **Category:** Security (CWE-89 SQL Injection)
- **Severity:** Critical

When `?q=` is present, the view drops to raw SQL and interpolates the user-supplied `q` directly into the query string via an f-string, instead of using a parameterized query or the ORM (`Q(title__icontains=q)`, already used safely elsewhere). Any project member — even the lowest-privileged role that can hit this endpoint — can inject arbitrary SQL and `UNION SELECT` their way into any table in the database, including `users.password` (PBKDF2 hashes) and every other project's data, defeating multi-tenant isolation entirely. This is compounded by `DEBUG=True` being the default in `taskboard/settings.py:8` with no production override — a malformed injection attempt returns a full Django debug page with the exact failing SQL, table/column names, and file paths, which is exactly the oracle an attacker needs to iterate a blind/error-based injection into a working one (I hit this myself while building the PoC below).

**Fix:** use the ORM filter (`Task.objects.filter(project_id=project_id).filter(Q(title__icontains=q) | Q(description__icontains=q))`) or a parameterized `cursor.execute(sql, [project_id, f'%{q}%', f'%{q}%'])`. Separately, `DEBUG` should default to `False` and only be enabled explicitly per-environment.

**Proof (see `TERMINAL_LOG.md` for full output):** logged in as `arjun@taskboard.dev` (an ordinary `member`), searching tasks in *Q3 Launch* dumps every user's email + password hash:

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

---

## 3. Race condition in task position assignment

- **File:** [backend/projects/views.py:148-149](backend/projects/views.py#L148-L149) (`TaskListCreateView.post`)
- **Category:** Data Integrity
- **Severity:** Medium

Position is computed with a non-atomic read-then-write: `last = Task.objects.filter(project_id=..., status=...).order_by('-position').first(); position = last.position + 1`, with no transaction, no `select_for_update()`, and no unique constraint on `(project, status, position)`. Two concurrent "create task" requests in the same column (plausible — the UI lets multiple members work the same board at once) will both read the same `last.position` and insert two tasks with an identical position, producing undefined/duplicate ordering in the Kanban column that silently corrupts drag-drop ordering. It's more of a "when," not "if," under real concurrent usage.

**Fix:** wrap the read + create in `transaction.atomic()` with `select_for_update()` on the filtered queryset, or use a DB-generated sequence/`F()`-based increment (`position=Coalesce(Max('position'), -1) + 1` inside `atomic()`).

---

## 4. No test coverage for update-path authorization

- **File:** [backend/projects/tests.py](backend/projects/tests.py)
- **Category:** Testing
- **Severity:** Medium (root cause enabler for Issue #1)

The test suite has `test_viewers_cannot_create_tasks` and `test_delete_task_requires_membership`, proving the team knows to test authorization boundaries — but there is no equivalent test for `PATCH /api/tasks/:id`, the one mutating endpoint that turned out to have no authorization check at all (Issue #1). The gap in the test matrix maps exactly onto the gap in the code: every endpoint *with* a membership/role test has a membership/role check; the one endpoint without a test is the one that's broken.

**Fix:** for every mutating endpoint, require both a "non-member is rejected" and a "viewer is rejected" test as a matter of course (added as part of the Issue #1 fix — see `backend/projects/tests.py::TestTaskAuthorization`).
