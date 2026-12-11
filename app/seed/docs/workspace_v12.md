# COREADX Workspace v1.2.0

This feature is included in the integrated 2.0 RC1 source snapshot. See the repository README for an isolated local demonstration.

## Workflow

1. Open Studio, choose Workspace and select a project.
2. Choose New file and enter a relative path, for example `docs/requirements.md` or `src/main.py`.
3. Type or paste reviewed text, or load a completed agent's saved response into the editor. Loading never saves, calls an agent or executes code. Extract code manually from prose or Markdown fences. Oversized output is not silently truncated.
4. Approve & save revision. Existing files use optimistic revision checking; stale writes are rejected. To restore, select an old revision, inspect it and save as a new revision.
5. Export approved file snapshot. The current file revisions must match the approved list. The server creates a new directory below `workspace/<project-id>/exports/<export-id>/`. Copy the shown path to File Explorer. UTF-8 content is exported as actual files. Existing export directories are never overwritten. A failed export can leave a `.pending-...` directory; it is not a successful snapshot.

## Limits and boundaries

- SQLite is the authoritative workspace; exported files are snapshots, not live synced directories. Edits made externally are not imported. No delete or rename in this release; use a new path if needed.
- Maximum 40 files and 200 total revisions per project, 16,000 UTF-8 bytes per file. Relative ASCII names, supported text/code extensions, at most five path components and 160 characters. Windows device names, traversal, absolute paths, alternate streams and reparse-point directories are rejected. Extremely long Windows filesystem paths may still fail.
- Workspace reads require the existing session token; saving and export require explicit approval and idle Core. No files are automatically sent to models. If needed, manually share a reviewed excerpt via existing collaboration notes. No autonomous file-writing tools, binary uploads, Git integration or code execution are provided.
- The existing credential pattern check is not comprehensive DLP. Local files and SQLite are not encrypted. Exported code is untrusted until independently reviewed. The filesystem checks are not an OS sandbox and assume no concurrent hostile local filesystem modification.

## Verification

Restart Studio, then check `GET /api/health` for `workspace_version: 1.2.0`. Existing API version remains 0.3.0. Run `python -m unittest discover -s tests -p test_workspace_v12.py -v` from the COREADX root. Tests use temporary databases and files and do not call real models. Verify UI creation, revision restore and export on Windows separately.
