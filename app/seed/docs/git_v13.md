# COREADX Git & Review v1.3.0

## Prerequisites

- Git CLI is required for local Git functions: `git --version`. GitHub CLI is optional for remote publication: `gh --version` and `gh auth status --hostname github.com`. If necessary, install Git for Windows and the official GitHub CLI from their respective official sites; restart Studio and its idle Core after PATH changes. If not authenticated, run `gh auth login --hostname github.com` and follow its instructions. Do not paste tokens into COREADX. Check the account and repository permissions.
- Restart Studio. `/api/health` reports `git_version: 1.3.0`; the existing Core API version stays 0.3.0. `python -m unittest discover -s tests -p test_git_v13.py -v` uses real local Git, temporary databases, and a mocked GitHub service. Git-specific tests are skipped if Git is missing.

## Local Git review

1. Save reviewed files in Workspace. Unsaved edits and exported folders are not sources for Git.
2. Open Git & Review, select a project, and click Review current changes. Inspect the unified text diffs, hashes and full snapshot. The local Git parent is the prior approved commit (or an empty repository for the first commit).
3. Enter a single-line commit title and a human review note. Approve & commit locally. The server checks that the current revision manifest and parent still match the review. A bare Git repository is created under `workspace/<project-id>/git-v13.git` on the first commit. Git blobs contain the exact approved UTF-8 bytes. The outer COREADX repository is not changed. Local commits use the generic `COREADX Local Review` author, not a verified identity. The note is saved in the local commit message. A local commit is not an executed code test or certification.
4. Review again after further edits. Up to 20 recent commits are shown. If Git data is corrupted or manually modified, inspect it before retrying. Do not edit the internal bare repository directly. No checkout, executable bit, hooks, arbitrary commands or automatic merge are supported. Local review does not invoke AI.

## Optional GitHub draft PR

1. Commit all current Workspace files. Enter an existing initialized GitHub repository as `owner/repository`. Check GitHub destination; metadata only is read at this step. The UI shows authenticated account, visibility, base branch/commit, proposed branch, and exact paths, sizes and hashes of files to be sent. Review all snapshot contents. Do not enter private keys, credentials, proprietary or personal content that is not approved for sharing. Secret-pattern detection is not complete DLP.
2. Approve & publish new branch. This rechecks the account, visibility, default branch and local commit. GitHub receives the reviewed text files in a fresh `coreadx/<project-id>/` subdirectory via its Git Data REST API. Existing remote paths/default branch are not modified; the branch is created as `coreadx/<project-id>-<local-commit-first-12>`. Existing branch references are not updated or force-pushed. Remote commit is based on the selected repository's existing default-branch commit and is not the same object as the local commit. Local review notes are not sent. This version supports new project directories only; if the directory already exists on the default branch, publishing is blocked. It does not edit arbitrary existing repositories or synchronize future changes into an already merged project folder.
3. Select the published branch from the locally recorded receipts, enter a title and explicitly approve Create draft PR. The server checks the original account, repository visibility, head and base commit before creating the draft. If the default branch has advanced, inspect GitHub and create the PR manually. Existing matching PRs can be recorded without creating duplicates. Draft availability depends on the repository plan and permissions. A rejected PR request does not delete the published branch. The URL is displayed for manual opening. No auto-merge or branch deletion is provided.
4. GitHub publication can trigger repository workflows, webhooks, notifications, CI usage and billing, even before merging. Choose a repository you are authorized to use, preferably a private test repository; verify its automation policies first. A remote write may succeed despite an interrupted response. If an error occurs, check the displayed proposed branch and existing PR on GitHub before retrying. If the branch was created but not recorded locally, create/review the PR manually. No forced remote rollback is performed.

## Security boundaries

The loopback API uses the existing session token. All commits, remote metadata checks, branch publication and PR creation require explicit user approval. Repository mutations and active agent jobs are serialized. Git commands use argument lists and a separate bare repository, empty hooks directory, clean Git environment, and no worktree execution. These safeguards assume trusted local Git/gh installations and no hostile concurrent local filesystem changes; they are not an OS sandbox. GitHub uses the existing authenticated CLI and its credentials (which may be supplied by the environment); COREADX does not store tokens. Requests are restricted to GitHub.com with validated owner/repository names, fixed API operations and no shell. External operations are not covered by the model call quota; existing model pause settings govern AI requests, not manually approved Git actions. Invalid security policy blocks remote writes. SQLite and Git object files are not encrypted. Source and API errors are not copied into external review notes or raw credential logs.

## References

- https://git-scm.com/docs/git-update-index
- https://cli.github.com/manual/gh_api
- https://docs.github.com/en/rest/git/trees
- https://docs.github.com/en/rest/git/commits
- https://docs.github.com/en/rest/git/refs
- https://docs.github.com/en/rest/pulls/pulls
