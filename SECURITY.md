# Security and data handling

COREADX is an experimental single-user local control plane, not a security-certified service. Do not expose the API on the public internet or trust the session token as multi-user authentication. Keep it on loopback.

- Hermes compatibility mode can retain the original agent tools and permissions. Text instructions do not constitute a sandbox.
- Direct text-only mode restricts provider selection; it does not guarantee that a remote provider retains no data.
- Docker testing uses a restricted local Linux container. Only use trusted images and benign code; isolation requires verification on the target machine.
- Credentials are supplied locally via the chosen runtime or existing CLI authentication. Never commit keys, tokens, user profiles, local project requests, model outputs, logs, SQLite files, or backups.
- GitHub publishing can trigger workflows in the destination. Use an isolated private test repository, review visibility and approvals, and never publish sensitive project material.
- Stock example settings are included only to document the architecture. Run experiments in a separate copy and do not commit changed runtime settings.
- Credential-pattern detection is partial and does not replace review or a dedicated secret scanner.

If a sensitive item is committed, do not make the repository public. Revoke affected credentials and clean the full Git history before reconsidering publication. No security contact address is included to avoid disclosing private contact information.
