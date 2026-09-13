import logging

from django.conf import settings
from pyairtable import Table

logger = logging.getLogger(__name__)

# Airtable rejects batch requests over 10 records, and this keeps each request
# small enough that a bad record in a chunk only costs us that chunk.
CHUNK_SIZE = 10

# The field Airtable uses to match an existing row on re-export, so running
# the export twice updates records in place instead of duplicating them.
KEY_FIELD = 'TaskBoard ID'


def get_table():
    return Table(settings.AIRTABLE_API_KEY, settings.AIRTABLE_BASE_ID, settings.AIRTABLE_TABLE_NAME)


def _task_to_fields(task):
    return {
        'Title': task.title,
        'Status': task.get_status_display(),
        'Description': task.description or '',
        'Assignee': task.assignee.name if task.assignee_id else '',
        KEY_FIELD: str(task.id),
    }


def export_tasks(tasks, table=None):
    """Upsert tasks into Airtable, keyed on TaskBoard ID so re-runs update in place.

    Transient errors (429/5xx) are retried by pyairtable's default retry_strategy
    before this ever sees an exception. If a chunk still fails - typically a
    permanent, per-record problem (e.g. a bad field value) - we fall back to
    retrying that chunk's records one at a time so one bad task doesn't sink
    the whole export.
    """
    table = table or get_table()
    records = [{'fields': _task_to_fields(t)} for t in tasks]

    exported = 0
    failed = 0
    errors = []

    for i in range(0, len(records), CHUNK_SIZE):
        chunk = records[i:i + CHUNK_SIZE]
        try:
            table.batch_upsert(chunk, key_fields=[KEY_FIELD], typecast=True)
            exported += len(chunk)
        except Exception:
            logger.warning('airtable export: chunk of %d failed, retrying individually', len(chunk))
            for record in chunk:
                try:
                    table.batch_upsert([record], key_fields=[KEY_FIELD], typecast=True)
                    exported += 1
                except Exception as exc:
                    failed += 1
                    title = record['fields'].get('Title', '?')
                    errors.append(f'{title}: {exc}')
                    logger.warning('airtable export: task %r failed: %s', title, exc)

    return {'exported': exported, 'failed': failed, 'errors': errors}
