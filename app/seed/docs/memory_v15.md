# COREADX v1.5 — Advanced Memory & RAG

This feature is included in the integrated 2.0 RC1 source snapshot. See the repository README for an isolated local demonstration.

## How to use

1. In Projects, enter a new engineering request.
2. Under **Retrieved memory (optional)** select organization knowledge only (default), or explicitly select one earlier project to include its saved workspace, completed responses, final report and completed/failed test results with confirmed cleanup.
3. Click **Find relevant memory**. Review each excerpt, its source label, revision and offset. Use **Clear retrieved references** to proceed without retrieved memory. Changing the request or scope clears the preview.
4. Choose the configured runtime and workflow mode; click **Create plan** and explicitly approve the displayed references. The server recomputes the preview inside the job creation transaction and refuses stale or empty previews. It does not trust reference bodies provided by the client.
5. Open Project details to review the fixed **Retrieved memory (approved snapshot)**. All subsequent planning, specialist and executive review calls for that project use the same approved excerpts, including retry. A later file revision does not change that snapshot. Create a new project to retrieve updated sources. The existing manual Knowledge attachment feature remains available.

## Retrieval implementation and limits

This is a local lexical RAG implementation (not vector or semantic embedding retrieval). It normalizes English/ASCII words and Korean text, using Hangul bigrams and weighted token overlap with document-frequency weighting; title matches receive extra weight. It searches saved SQLite data only, on demand, without an external embedding model, network or arbitrary filesystem access. It examines up to 500 recent knowledge entries and, if explicitly selected, one project's current 40 workspace files, up to seven completed agent outputs, its report and the latest 20 eligible test records. Long source bodies are excerpted from their first 24,000 characters (sources over 200,000 characters are skipped). Chunks are up to 1,000 characters with overlap. Up to five snippets are returned, at most two per source. Search relevance can be imperfect, especially for synonyms, long requests or mixed-language text. There is no autonomous ingestion or semantic search.

The snapshot records source type, project ID if applicable, reference ID, title, source ID, revision, offset, source text SHA-256, exact excerpt and approval digest. SQLite stores the approved snapshot; its references are injected as untrusted data with explicit citation labels. Selected project context may be sent to an external model depending on the runtime. Retrieval itself never transmits data. Existing credential pattern checks screen sources and the assembled prompt, but cannot detect every secret or personal datum. Review all references; never approve confidential information for an unauthorized provider. Prompt-injection guidance is not a security sandbox; Hermes may still have its own tool permissions. No real test execution, automatic project editing, publishing or learning is initiated by memory search. This feature does not read Hermes personal memory, GitHub or local directories outside the saved workspace records.

## Verify

```powershell
Invoke-RestMethod "http://127.0.0.1:8765/api/health" | Format-List
# From the isolated demo workspace directory
python -m unittest discover -s tests -p test_memory_v15.py -v
```

Expect `memory_version : 1.5.0`, `security_valid : True`, and `legacy_blocked : False`. The eight new offline tests cover local English/Korean retrieval, scope isolation, completed outputs and test retrieval, credential screening, caps, stale preview rejection, snapshot persistence and mock runtime handoff, empty results, and protected HTTP endpoints. Existing 64 tests are included in the complete regression suite. Real Windows installation and visual rendering still require local verification.
