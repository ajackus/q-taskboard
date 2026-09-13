"""Test double for pyairtable.Table's batch_upsert - used in unit tests only.

Not a substitute for the real integration in airtable_client.py: it doesn't
exercise the network, auth, retry, or Airtable's actual upsert semantics.
"""


class MockAirtableTable:
    def __init__(self, fail_titles=None):
        self.records = {}
        self.fail_titles = fail_titles or set()
        self.calls = 0

    def batch_upsert(self, records, key_fields, typecast=False):
        self.calls += 1
        key_field = key_fields[0]
        for record in records:
            fields = record['fields']
            if fields.get('Title') in self.fail_titles:
                raise RuntimeError(f"simulated Airtable failure for {fields.get('Title')!r}")
            self.records[fields[key_field]] = fields
        return {'records': list(self.records.values())}
