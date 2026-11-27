# SDD ledger — plan: docs/superpowers/plans/2026-11-26-agenttg-phase-a-core.md
Pre-flight: self-consistent interfaces; ruling: bash task scripts not runnable on Windows → manual ledger; uv run python -m pytest (uv run pytest shim broken on PowerShell)
Task 1: complete (commits 60e5592..63dd18a, tests: uv run python -m pytest tests/test_config.py → 3/3 pass; ruff green)
Task 2: complete (commits ..4fdc0f2, tests: uv run python -m pytest tests/test_models_registry.py → 4/4 pass; ruff green; ruling: RunnableWithFallbacks.runnable not .bound — test assumption fixed)
Ruling: ruff.exe locked in project dir (OneDrive sync) → run copied binary from Temp\opencode\ruff-x.exe
Task 3: complete (..c166fcd, tests: tests/test_memory.py → 5/5 pass); ruling: venv relocated to C:\Users\g\.venvs\agenttg via UV_PROJECT_ENVIRONMENT (OneDrive locks)
Task 4: complete (..cdd76ca, tests: tests/test_prompts.py → 2/2 pass)
Task 5: complete (..9d8bc1f, tests: tests/test_tools_datetime.py → 1/1 pass; ruling: اعداد فارسی در خروجی ابزار طبق spec)
Task 6: complete (..02878d1, tests: tests/test_tools_web_search.py → 4/4 pass)
Task 7: complete (..7e558f7, tests: tests/test_tools_fetch_url.py → 3/3 pass)
Task 8: complete (..0a77e1e, tests: tests/test_agent_core.py → 7/7 pass, full suite green); rulings: create_agent(checkpointer/store/context_schema) directly (no builder.compile); Deps dataclass not NamedTuple; ModelRequest.override(system_message=...); keep_messages param added (summarization no-op when keep>history)
Ruling: E501 disabled globally (Persian prose lines)
Task 9: complete (..280ddb7, tests: tests/test_streaming.py → 5/5 pass)
Task 10: complete (..7be18a3, tests: tests/test_telegram_auth.py → 3/3 pass); ruling: PTB has no middleware API → AuthMiddleware as TypeHandler group=-1 callable
Task 11: complete (..f2111c8, tests: tests/test_telegram_handlers.py → 7/7, tests/test_telegram_app.py → 2/2, suite green); ruling: /new via thread_suffix in user_state (fresh thread, old threads kept)
Task 11 fix: monotonic timestamps in MemoryStore (flaky ordering on Windows) — suite 46/46 twice
Task 12: complete (..5cb0b51, tests: tests/test_e2e_core.py → 2/2, suite 48/48); ruling: sqlite CMs held in Deps.resources (GC closed connections); base-interpreter test runs bypass locked venv shim
Final: fixed 1 Critical + 11 Important findings (reviewer ses_de8bd2e57ffeR5aPuVGZL5He2R) — suite 66/66, ruff green, commit a8a9aa7
Final: minor (deferred): nav:model back button + HTML entity formatting of model output
Final: Declined-to-judge rulings: live telegram/provider behaviors untestable offline — accepted, manual smoke test needed with real token
Phase B tasks B1-B3: complete (..2376b28, suite 80/80, ruff green)
Phase C: complete (..d09cf48, suite 94/94, ruff green); rulings: approvals cross-process via SQLite; journal instead of Bot API history; fastmcp-slim[client]+pywin32 needed; uv run (not base python) for .pth packages
Phase D: complete (..7326700, suite 102/102, ruff green)
All phases A-D complete and committed. Workspace retained for STT benchmark follow-up.
