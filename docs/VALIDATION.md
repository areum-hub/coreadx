# Validation and limitations

The public source snapshot was verified with 108 Python Core tests and 9 Node desktop tests, all passing in the development environment. The original private updater has its own 7 tests and is intentionally excluded here with its private migration manifests. The included tests use synthetic fixtures and fake model, Docker and GitHub implementations where external services would be required. Local SQLite and Git tests use actual implementations.

The public snapshot is not a signed Windows release. Its desktop shell and integrated Core can be reviewed independently, but a full Windows installer and the embedded runtime are not included. No claim is made about real model responses, live Docker isolation, remote PR creation, production performance or readiness based solely on these tests.

Relevant module notes: [Security](../app/seed/docs/security_v09.md), [Testing](../app/seed/docs/testing_v14.md), [Pipeline](../app/seed/docs/pipeline_v18.md), [Operations](../app/seed/docs/operations_v19.md).
