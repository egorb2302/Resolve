# Resolve · engineering log

## R10 · 2027-01-01

D38. Retain the graph run UUID and trace ID. The scoped trace API projects operational fields from PostgreSQL, including source IDs, tool status, timings and cost. No new external collector or personal-content log. Execution in the English desk opens after graph preparation. Existing session expiry and deletion cover the run and its steps. Migration 0011 records elapsed milliseconds once per step including backoff. Older events have no such measurement and use legacy attempt durations. Machine time covers graph steps and associated model attempts, excluding queue delay, intake, delivery and approval. Approval wait is capped at expiry.

D39. Local model comparisons reserve worst-case cost per example before each attempt. Rates are user-supplied USD per million input and output tokens. Missing pricing or missing usage remains unknown, and a monetary ceiling blocks continuing on unknown cost. The formatted prompt byte count plus 128 is a conservative input check. Ollama context and output options bound the local adapter. No paid integration. The dashboard aggregates all visible analysis costs divided by distinct completed cases, with null for no successes or unknown price. First-pass approval uses the first submitted draft of each case with a human decision, even if an earlier field edit advanced its revision.

D40. Keep the 16 development labels, three synthetic recording fixtures and four knowledge searches separate. Do not infer model performance from replay checks. Report escalation precision and recall alongside macro-F1. See [R10 evidence](learning/R10/review.md). Reserve independent holdout work for R11.

## R09 integration · 2027-01-01

D35. Serve the React and TypeScript build at /desk/ on the existing FastAPI origin. Keep the older intake at / with a separate session. The operator desk starts Iris in a disposable English workspace with five synthetic cases. The final session key uses en.v2 so pre-release Russian drafts and KB editions stay untouched in their original expiring sessions. Approval decisions are bound to one revision and payload hash. Only the local CRM receives work. No external email or live model.

D36. Store corrections as additional analyses, preserving message bytes, quotes, previous fields and author attribution. Explicit repairs can resolve disputed fields, with hard review gates intact. Carry edits across compatible replies. An unrelated text reply with unchanged extraction may reuse the prior resolution. New numeric evidence, attachments and changes to the rules result require reassessment. Keep pending questions in PostgreSQL and unfinished clarification text in tab storage by account, request and revision.

D37. Migration 0010 adds scoped questions and event IDs. Serialize event numbering per organization in the transaction, read the starting cursor before the inbox snapshot, and batch up to 100 changes into one invalidation. Authenticated fetch sends Last-Event-ID and the access scope on reconnect. A superseded response leaves the cursor unchanged. Changes in visibility invalidate the displayed workspace. Polling once a second with a new short transaction per listener and reading the complete authorized queue favor simplicity at local demo scale. Owner filtering uses the last editor. SLA is a demo estimate.

Verification and review limits are recorded in [R09](learning/R09/review.md). The design choice applies to the personal English desk. No release or final design approval implied.

## R09 kickoff · 2026-12-31

> Оператор исправляет данные без потери оригинала. Возврат после обрыва не удваивает события.

Owner requested the start of R09 on work/r09 from 36aa388. Personal local Resolve only. The temporary SSR design waiver ended with R08. Keep R08 available and unchanged until implementation.

Design decision on 2026-12-31. A–C were rejected for excessive scale and wrong language. Resolve serves English speakers. Use English for the product, including statuses, errors, empty states, mail templates and demo examples. Keep user-supplied originals verbatim. The learning notes are in Russian. See the [R09 verification report](learning/R09/review.md) for the English workflow.

Owner correction on 2026-12-31, row 2. D–F rejected for poor first-use clarity. Keep English and compact desktop sizing. Separate choosing a request from resolving it. The two new screens form one proposed flow. Counts and cases are illustrative. No visual direction accepted yet.

### R09 clickable prototype · 2026-12-31

The early Operations Desk prototype combined dark surfaces and lavender selection with a two-step inbox and request review. It used synthetic browser state only. The integrated version is documented in [README](README.md).

Playwright in Edge verified widths 1440, 768, 375 and 320. Historical commit references in this log and the learning notes refer to local development before the first public snapshot.

### First-use scenario for design review

- At Inbox, answer “What needs my attention?” with a short verb phrase per case. Surface the reason before operational metadata. Group actionable work, requests waiting for replies and completed work. Preserve all six underlying queue filters and the existing permission checks. Hide advanced filters until needed.
- Review opens the selected case with a back link that restores list context. Show the original and the specific missing evidence next to the proposed action. R-101 highlights “by March” and asks for the missing year. Never infer the year from today's date. View extracted details expands the existing source, fields and draft layout for deeper review.
- Ask Anna to clarify uses the editable reply in the local demo. On success show “Waiting for Anna’s reply” and move the case to Waiting for replies. No external email. On failure retain the draft and leave the case actionable. Repeated clicks or reconnects must not duplicate the request.
- I know the year opens one labeled year input and Save changes. Saving creates a new revision with operator attribution and leaves the original intact. Re-evaluate the next step before showing approval. Never treat a manual correction as a customer quote.
- Usability check after implementation: ask a first-time operator to identify the missing information, find the source phrase, request clarification and locate the waiting case without guidance. Repeat with a known year and verify no message was created. Preserve the active input during SSE refresh, keyboard navigation and a narrow layout.

### Implementation plan after direction selection

1. Mount React, TypeScript and Vite locally. Reuse scoped demo profiles, six inbox queues, department, deadline, owner and risk filters, waiting time and duplicate signals. Reach source text, attachments, evidence highlights, editable values and draft from one case. Use the existing approval and CRM endpoints. Keep external delivery off.
2. Preserve messages.original and normalized, files, evidence and prior analyses. A separate operator revision must enter analysis.snapshot because case_analyses is unique by input_hash per case. Authorize the team under lock and compare expected_revision. Invalidate outdated drafts through R08 before accepting another decision. Preserve unsaved input on 409 and show both values for explicit resolution.
3. Keep a durable, scope-filtered event cursor separate from the Celery outbox. Emit after commit. Replay after Last-Event-ID and deduplicate by stable event ID. Recheck access after role changes or reset. Do not retain an organization lock during an SSE connection.
4. Prove concurrent edits, unchanged source, draft invalidation, attachment isolation, SSE loss and reconnect, narrow keyboard operation and the full CRM journey. Independent review, migration and browser checks, then teaching notes on optimistic concurrency. No production authorization.

## R08 plan · 2026-12-30

Local engineering acceptance verified at e9ec8b2, browser selector only at 3b922e5. Learning pending. See [R08 evidence](learning/R08/review.md) and [walkthrough](learning/R08/index.md). Static review 6d39424..271cef5 raised F1–F6. Eight failing checks before fixes. Independent confirmation 271cef5..31293a6 confirmed F1, F2, F4–F6 and the original F3 race fix. Reproduced F3 batch starvation, fixed it at e9ec8b2 and tested both locked and failing batches without a third review. Windows and Docker each passed 185 tests. Edge initially passed 25 of 26 with two cases requesting clarification. Bound the test to R-101 and all 26 passed. Local 0008 to 0009 upgrade, disposable downgrade and upgrade verified. Populated test downgrade refused with all 42 approvals preserved. API restart restored the same pending thread. Repeated decision returned 409, one completed lead. At handoff the demo had 14 completed actions matching 14 CRM references across synthetic sessions. Runtime image 07372a3aef4a on API, worker and relay. Only loopback port 3720 exposed. Test services stopped. No hosted CI or release. R09 operator workspace next on request, outside the prior design waiver.

> Двойной клик, смена получателя, отзыв роли и старая ревизия не порождают побочный эффект.

From 6d39424 on work/r08. Add durable LangGraph interrupt/resume for reviewed CRM drafts, checked commands, role-scoped decisions, 24-hour expiry, revision invalidation, append-only events and manual reconciliation by evidence. Reuse R07 for local leads, tickets and review tasks. Keep reply text unsent. Verify API, Russian demo, races, worker rechecks, migration, independent review and teaching notes. Local demo only. No external recipients, paid services or deployment.

### R08 decisions

- D31. Keep approval checkpoints under resolve_approval in the same PostgreSQL transaction as the decision. Reuse the analysis thread identifier with a separate schema and a foreign key to approvals. Only a proposal ID, revision, digest and decision belong in graph state. The organization owns the approval, event trail and checkpoints. Session purge or reset cascades through them. Refuse downgrade with approval history.
- D32. Lock the organization, current case, draft, membership and target grant through the relevant mutations. Only an operator may submit, supersede or reconcile. A distinct authorized approver can approve, reject or return with a reason. Create the action and outbox atomically on approval. Recheck approval, grant, sender, target, fields, knowledge and current analysis before executing. A revision starts a new analysis even when the payload is identical.
- D33. Keep 24 hours from submission for a decision and 24 hours from session creation for demo retention. Show the earlier deadline in UTC. Offer an explicit one-minute demo submission to observe expiry and recovery. Each cleanup pass handles up to 25 candidates, ordered by deadline and ID. Advance the scan after skipped or failed candidates, wrap at the end, recheck under the organization lock and isolate each transaction. Reads also expire overdue approvals.
- D34. Local CRM stores lead, ticket and review task details under a deterministic action reference. Unknown outcomes block automatic retries. Confirm only an exact match including reference and fields. Allow cancellation and reopening only on proven absence in the same local database. No external consistency or delivery guarantee. Replies remain drafts. No dependencies added.

## R07 plan · 2026-12-29

Local engineering acceptance verified at eb663f5. Learning pending. See [R07 evidence](learning/R07/review.md) and [walkthrough](learning/R07/index.md). Static review 1a53d6a..87825c1 raised F1 analysis exhaustion, F2 broker backlog, F3 approval invalidation and F4 expiry while waiting for locks. Reproduced five failures. Fresh independent confirmation 87825c1..eb663f5 closed all four. Windows and Docker PostgreSQL and Redis suites passed 160 tests each, Edge passed 21. Crash after CRM commit before ack, real Redis redelivery and one lead verified on both platforms. Local 0007 to 0008 upgrade processed 116 pending events. Disposable migration DB verified 0008 to 0007 and back. Downgrade refuses existing actions. API ready on loopback 3720. Demo ledger at handoff contained 135 completed analyses and zero actions. Both test services stopped. No hosted CI or release. R08 human approval next on request.

Dependency references checked before installation include [Celery on PyPI](https://pypi.org/project/celery/), [Redis transport](https://docs.celeryq.dev/en/stable/getting-started/backends-and-brokers/redis.html), [Celery acknowledgement semantics](https://docs.celeryq.dev/en/stable/userguide/tasks.html) and the [Redis image](https://hub.docker.com/_/redis).

> Остановить тестовый worker после записи лида до подтверждения доставки. Повтор не создаёт второй лид.

From 1a53d6a on work/r07. Reuse the PostgreSQL intake outbox for background analysis. Add durable action identity and outbox insertion in the same transaction, lease fencing, bounded backoff and local CRM commit. Redis and Celery carry only internal identifiers. Exercise real pre-ack worker loss and redelivery on isolated synthetic data. Keep approval creation inaccessible until R08. No external recipients, services, paid models or release. Verify migrations, permissions, replay, independent review and teaching notes.

### R07 decisions

- D27. One local Compose relay, one solo worker, one internal Redis queue. Lock Celery 5.7.0 with Redis support, Kombu 5.7.0, redis-py 8.2.1 and Redis 8.12.2 Alpine by digest. uv resolved packaging 26.3 from 26.4 for dependency compatibility. No hosted broker, result backend or model calls. Intake analysis shares the existing scoped pipeline under an organization context without assuming an operator identity.
- D28. PostgreSQL owns work. Reserve with SKIP LOCKED, publish outside the transaction and reoffer unclaimed work after 45 seconds. One waiting job applies backpressure to the single relay. A 30 second lease and random token fence completion. Retain the organization lock through each short transaction and check expiry after acquiring it. At most three claims with 1 or 2 seconds plus up to 500 ms jitter on confirmed temporary failures. Unknown effects require reconciliation. A failed current analysis permits a scoped manual retry.
- D29. Only the test fixture supplies an approved Sales draft until R08. Check the bound approver, active queue grant, address, current input, revision, 24-hour validity and payload hash before accepting the action and again before committing it. The action UUID doubles as the local idempotency key and determines the CRM reference. Commit result, lead and completion together. Revocation supersedes the matching approval. Reuse the R06 case refresh counter (physical column knowledge_revision) to invalidate the old analysis without overwriting newer revisions. No provider delivery, email, ticket or financial action.
- D30. The Windows synchronous consumer initially left a crashed worker's delivery pending. A 3 second Redis polling interval gives the 2 second consumer loop an opportunity to restore abandoned messages. Restore throttle one, production visibility timeout 60 seconds. The isolated test shortens visibility and scan interval to one second. A second process must observe Redis redelivery and acknowledge the same event. Keep the durable PostgreSQL reoffer path for broker data loss.

## R06 plan · 2026-12-29

Local engineering acceptance verified at 26463d6. Learning pending. See [R06 evidence](learning/R06/review.md) and [walkthrough](learning/R06/index.md). Static review 6e3f931..e0b7a0c raised F1 release ambiguity, F2 graph routing and evidence drift, F3 draft refresh. Reproduced before fixes. Independent recheck e0b7a0c..27c6e70 confirmed F3 and identified additional F1 and F2 cases. Reproduced all four failures before 26463d6. No third review. Two concurrent refresh requests produced one revision and one 409. Windows and Docker PostgreSQL suites passed 140 tests each, Edge passed 21. Local demo upgraded 0006 to 0007 with all 118 existing organizations seeded. API and DB healthy on local Compose, test DB stopped. No hosted CI, model calls, worker, dispatch or release. R07 queue and retries next on request.

> Устаревший ответ не использован при наличии актуального. При неизвестной версии задан вопрос.

From 6e3f931 on work/r06. Seed twelve synthetic articles with two editions per organization, including existing sessions. Search only customer publications for the exact release and product at the Support step. Bind the reply to its source, surface conflicts and withhold superseded evidence. Verify upgrade, negative cases, narrow browser navigation, independent review and teaching notes. Local demo only. No sending, external services, paid calls or deployment.

### R06 decisions

- D23. Migration 0007 seeds twelve short synthetic articles per organization, two editions per article and one fragment per edition. Product release and editorial revision are independent. Composite keys enforce organization ownership. Organization reset or expiry cascades to the corpus. Seed v1 remains frozen for migration replay.
- D24. Use PostgreSQL Russian lexical vectors with a small topic vocabulary. Filter the company, exact release, product, customer audience and publication status before ranking. No nearest-version fallback. Conflicting publications trigger manual review. This is a demo retrieval baseline. Held-out quality evaluation belongs to R10.
- D25. At the Support step of triage-2, persist only the outcome, fragment ID and evidence digest in the transaction with the checkpoint. Resume a triage-1 run at a pending Support step by moving to triage-2 with the same state schema, thread and checkpoint. Other legacy runs retain their graph. Preserve completed history.
- D26. Bind the R05 draft to a checked fragment. If evidence differs at preparation, read or link resolution, withhold the reply and hash. An explicit scoped refresh increments the case knowledge revision under the organization lock. Analysis input hashes include that revision only after refresh, preserving old snapshots. The original draft remains immutable. No approval or dispatch.

## R05 plan · 2026-12-29

Local engineering acceptance verified at 0815aff. Learning pending. See [R05 evidence](learning/R05/review.md) and [walkthrough](learning/R05/index.md). Static review a7e05c5..446e96a identified F1 legacy sender binding, F2 missing undrafted matches and F3 wrong-route action feedback. Reproduced each before fixes. Independent recheck 446e96a..0815aff confirmed all three. Verified all 86 existing customer links against their R-102 sender after local upgrade. Windows and Docker PostgreSQL suites passed 111 tests each, Edge passed 17. Repeated all three proposals via loopback HTTP. CRM and mailbox unchanged. API ready on 127.0.0.1:3720, test database stopped. No real model, dispatch, hosted CI or release. R06 support knowledge base next.

> Расхождение суммы помечено, чужая подписка недоступна, предложение модели не выполняет действие.

From a7e05c5 on work/r05. Add an explicit operator proposal step after an eligible R04 run. Bind the customer to the verified case sender, compare invoice supplier, number and calendar month with exact amount and currency, and prepare typed drafts through local preview adapters. No executor, model calls, approvals, delivery, outbox consumption or remote release. Verify roles and cross-session boundaries, malformed suggestions, stale revisions, duplicate attempts, migrations, Edge, independent review and a learning package.

### R05 decisions

- D19. The operator explicitly requests a preview after the R04 graph finishes or waits for fields. This is a separate step, preserving the existing graph version and historical runs. Recheck case and destination queue access, analysis revision, input snapshot and terminal graph status under the demo organization lock. Allow one draft per run. A new reply invalidates the displayed draft. Approval, expiry, dispatch and decisions remain separate.
- D20. Resolve the customer from the authenticated case sender and the organization's CRM mapping. Only the server reads the subscription for a scoped Support case. No address, reference, recipient, role or customer selector is accepted from a model or the proposal command. Only the authorized read includes the current summary. Legacy customer C-037 maps to the R-102 fixture sender. The subscription is absent from the model input, general CRM list, stored action and reply.
- D21. Match invoices by normalized supplier and number plus calendar month and year of issue. Preserve leading zeros, compare exact decimals and currency independently. Check scoped CRM records and other current authorized analyses, including those without a draft. A possible duplicate remains distinct. Never auto-merge, approve or pay. Compute matches on read under current grants, keeping restricted cases out of another reader's view. The open demo set is small. A larger corpus would need indexed analysis keys and paginated comparisons.
- D22. Static LangChain recordings for three exact inputs include a typed action suggestion. Other cases use deterministic defaults. Disallow unknown properties and wrong-route actions. The server builds CRM and mailbox previews from cited fields and fixed text, binds the queue and sender, and fingerprints canonical JSON. Only the draft is written. One composite run reference per company. Draft rows expire with the demo on reset or after 24 hours. Migration 0006 downgrade removes the previews and structured CRM fields, tested only on a disposable database.

## R04 plan · 2026-12-29

Local engineering acceptance verified at f1b1de3. Learning pending. See [R04 evidence](learning/R04/review.md) and [walkthrough](learning/R04/index.md). Static review 36cfe3d..6ea67cf identified F1 stale starts and F2 retry response loss. Fresh recheck 6ea67cf..74e9150 confirmed F1 and identified F2 replay after an intervening reply. Reproduced 409 before the last fix, regression covered at f1b1de3 without a third review. Windows and Docker PostgreSQL suites passed 94 tests each. Edge passed 13. Process loss before commit recovered the original run. Local API restart on a paused R-103 run b335d4eb preserved the first checkpoint and completed three distinct steps. API ready on 127.0.0.1:3720, test database stopped. No real model, dispatch, hosted CI or release. R05 tools and CRM next.

> Все ветви завершаются или ждут, есть ограничение шагов. После остановки восстанавливается прежний run.

From 36cfe3d on work/r04. Execute a versioned LangGraph over R03 evidence under operator scope. Commit one node, its official PostgreSQL checkpoint and event together. Exercise a technical stop after routing, continue in a fresh process, bound steps across resumes and reject stale input. Branch tools are pure simulations. Human approvals remain R08, no real model, dispatch, outbox consumption or remote release. Verify migrations, all paths, rollback, access, retries, expiry, Edge, independent review and a learning package.

### R04 decisions

- D15. Run a server-controlled LangGraph from the immutable R03 snapshot. Allow one run and opaque thread per organization, case and analysis revision. No client-supplied state. The trace and ordered step events belong to that run. Revalidate session, same operator, queue and current snapshot in each transaction. Allow approvers to read runs only on granted queues. Never expose a run to a sender. Old revisions remain readable to authorized staff. A new reply invalidates continuation.
- D16. LangGraph stops after each node. A synchronous PostgresSaver shares the SQLAlchemy transaction's psycopg connection. A node, its checkpoint, progress pointer and events commit together. The next node reopens the graph with the same thread and no new input. The first ten official PostgresSaver migrations under the locked dependency run in a private schema, using ordinary index creation inside the migration on new tables. Thread foreign keys cascade on case deletion, organization reset or 24-hour expiry. The version registry currently has one implementation. Reject mismatches and keep the last checkpoint. Retain the old implementation or migrate its state before upgrading with active runs.
- D17. Waiting is the end of one analysis revision. A technical pause leaves a resumable node. Simulated tools produce typed branch outcomes without CRM access, external delivery or approval rights. A finished graph is not a closed business case. Six node executions per run, including failed tool steps. Two retries with jitter for transient simulated connection errors. Roll back failed checkpoints, retain attempt events, require the failed step number for explicit retry. The run status is separate from case state. No process or transaction waits on a human. Queue ownership, real approval decisions and streaming remain R07–R09 work.

- D18. Start and pause require the displayed analysis revision. Do not silently run analysis on new input. The first attempt of an explicit retry carries a unique organization/run/expected_step receipt. Authorized replay returns the same run with current status, even if a newer reply has made it historical. Replaying a receipt never advances the graph. Every actual advance checks freshness.

## R03 plan · 2026-12-29

Local engineering acceptance verified at fe43c7c. Learning pending. See [R03 evidence](learning/R03/review.md) and [walkthrough](learning/R03/index.md). Static review 9764917..8ee116f raised F1–F4. Eleven failing cases before the first fix. Independent recheck 8ee116f..5815093 confirmed F2 and F4. Residual F1 tax context and F3 alternative dates reproduced with five failing tests, then fixed at fe43c7c. No third independent review per round cap. Windows and Docker PostgreSQL suites each passed 77 tests, Edge passed 9. Two-file HTTP smoke returned Manual with invoice number conflict. Dev-1 matrix 14/16 on rules. Optional ChatOllama dispatch tested with three stubbed responses only. No real inference, model spend, hosted CI or release. Local Compose on 127.0.0.1:3720, test database stopped. R04 graph next.

> Все три демонстрационных входа разобраны. Неизвестный год не придуман. Составная заявка требует оператора.

From 9764917 on work/r03. Preserve R02 intake and the sender boundary. Run classification on explicit operator request, store evidence per immutable source snapshot, and require a new analysis after a reply. Compare deterministic rules with offline LangChain recordings for the three exact fixtures. A separate local-only model adapter is opt-in for synthetic examples. No live inference, cloud, worker, dispatch, or approvals. Prove ambiguous inputs, amount and date validation, quote spans, access, stale snapshots and model failures, then independent review and learning notes.

### R03 decisions

- D11. Synthetic demo only. The operator explicitly requests an analysis. Server scope and existing grants are checked before reading the conversation. The result is a proposal. It never grants access, reassigns the case, consumes the outbox, contacts anyone, executes an action or approves a draft. The sender sees only the established public status. A demo owner can switch profiles in their own session. The simple SSR form remains in scope until R09.
- D12. Each immutable message and all its attachments are created together. The rules revision and ordered message IDs identify the analysis snapshot. Serialize on the existing organization lock and case row. New input invalidates the displayed result. Explicit retries for the same snapshot reuse the stored revision. Migration 0003 adds case_analyses with composite ownership and case references. Quotes, results and usage metadata expire with their organization at 24 hours or reset. No separate cache or backups. Downgrade drops analysis history, tested only on the disposable database.
- D13. Classify up to 64 sources and 64,000 characters, retain up to 64 distinct facts. Escalate above the limits, on uncertain or multiple topics, unreadable sources, conflicting fields and unsupported dates. Spans use Python string indices in original message text or extracted normalized attachment text. Decimal amounts serialize with two fractional places. Require explicit supplier and invoice total evidence. New demo sessions label the R-103 supplier. Older unlabelled examples require review.
- D14. Exact demo fixture text selects a static recording. LangChain sends the prompt to a fake chat model in process with tracing disabled. Validate the full field set, quote, normalized value and route against deterministic evidence. One bounded repair, then operator review. No simulated inference for unrecorded input. The separate opt-in Ollama runner is restricted to three synthetic texts and a loopback endpoint. No cloud integration, paid route, model download or owner data. Local cost unknown. No quality claim from replay. The 16 open dev-1 examples are separate from later evaluation.

## R02 plan · 2026-12-29

Engineering acceptance tests verified at 61de182. Learning pending. [Evidence and limitations](learning/R02/review.md). Review 5e343b0..c8dbb8e and independent fix confirmation c8dbb8e..90fbb26. F4 confirmed. Remaining F3 page-count timeout and F5 reply state during validation reproduced before the change, tested at 61de182. No third review per round cap. No independent sign-off on 90fbb26..61de182. Windows and Docker 33 passed each, Edge 6 passed. Local Compose on 127.0.0.1:3720 only. Next R03, no model calls authorized.

> Повтор одного HTTP-запроса возвращает исходный case_id, изменённый payload даёт 409. Похожее письмо не теряется.

From 5e343b0 on work/r02. Local synthetic demo only. Owner chose a simple Russian form without design gates until R09. Prove an R01 migration, immutable message history, server-issued attempts, file limits, two concurrent submits, rollback and outbox uniqueness, then browser flows and independent review. No classification or worker dispatch in R02.

### R02 decisions

- D7. Server-rendered, same-origin FastAPI form, local Pico stylesheet, no JavaScript required. The initial React file write was denied by the front build hook. No hook changes or simulated design evidence. The owner selected a simple Russian form before R09. React, TypeScript and Vite remain for the operator surface. A private browser demo starts with Anna. The browser has an HttpOnly SameSite cookie and the API uses bearer auth. They have separate sessions. A form URL alone grants no access.
- D8. Each case is its own conversation until threads can span cases. Existing fixtures are backfilled once. Append-only messages, opaque attachment IDs and original bytes in PostgreSQL. Attempts, originals, normalized data and outbox all belong to the same synthetic organization and cascade with its 24-hour lifecycle. Direct updates and deletes of source rows are rejected. Downgrade refuses existing web intake. No separate disk archive.
- D9. POST /api/v1/intake/attempts issues a UUID for a new case or a specific reply target. With Idempotency-Key, POST /api/v1/intake/messages or /api/v1/cases/{id}/messages accepts JSON text or multipart text and repeated files. Compare text before normalization plus ordered filenames, media types and content hashes. Recheck session, actor, target and attempt after parsing. Receipt, case, message, attachments and one unpublished outbox task commit together. GET /api/v1/intake/attempts/{key} returns a scoped receipt. Equal normalized nonempty text by the same sender hints at a duplicate without merging cases.
- D10. Unassigned intake requires an operator triage grant. Existing all-queue operator gets it, Support-only operator does not. No invented category. Ordinary cases await analysis, replies resume processing. Unreadable documents require manual review. Counts are aggregate across PDFs. Known failures retain page counts, a timeout before reporting page count rejects the request. TXT is UTF-8. Web messages are limited to 20,000 characters, extracted PDFs to one million characters per file with six seconds per child process. Linux caps the child address space. This is a local demo for synthetic files, not a public upload service. No OCR.

## R01 plan · 2026-12-29

Personal project. Source [v0.1](SPEC.md) at 1b3ab22. Empty directory at intake, branch work/r01, no remote or release. Local synthetic data only. No external delivery, model, credentials or paid service.

> Два демосеанса изолированы. Сброс одного не меняет другой. Подмена роли на клиенте не даёт прав.

1. Bootstrap locked Python, PostgreSQL migrations, demo-only FastAPI and Compose.
2. Seed a disposable company, three queues, scoped accounts, reference cases, local CRM and a mailbox. Add read and reset paths.
3. Prove the isolation and state contracts against PostgreSQL. Rebuild, exercise the HTTP demo, obtain independent implementation review and package learning evidence.

## Spec-only review · decisions before implementation

- D1. A demo is one synthetic organization for one browser session. Only an opaque bearer selects the session. A deliberate demo-only account selector accepts a fixture ID belonging to this organization. Roles and queue grants come from membership rows at request time. Every account in a demo belongs to the same visitor. This is role simulation, never production authentication.
- D2. Serialize requests per session. A reset retires the old scope and seeds a fresh scope and token in one transaction. Reject expired credentials after 24 hours, purge expired companies on startup and periodically. No other workspace shares a row. Test an untouched second session with a persistent read receipt.
- D3. Separate case, proposal and action lifecycles in [the contract](resolve/states.py). Only a new revision may reopen a rejection, expiry or returned draft. Completed cases are terminal. These tables describe allowed edges and principals. R01 serves fixtures only, without an executor.
- D4 for R02. Deduplicate commands by organization, identity, operation and key. Compare the canonical request body, commit inbox, receipt and outbox atomically. Concurrent identical requests converge, a changed request conflicts.
- D5 for R08. One current proposal. Lock the case for edits, new messages, decisions and claim. Recheck revision, recipient, canonical payload, policy, evidence, deadline and current grants before approval and claim. Invalidate stale proposals and unclaimed actions. Claim is the dispatch boundary. Do not represent an in-flight effect as cancelled.
- D6 for R07. Test the worker using a test-only approved fixture. Persist the durable action ID uniquely with the CRM result and outcome. Test process loss and overlapping leases. Unknown delivery requires explicit reconciliation and evidence of absence before reopening. Never blindly retry.

## Data ownership

All R01 tables are synthetic. The organization owns its session, teams, users, memberships, queue grants, cases, CRM records and mailbox. Reset deletes the organization with cascading children. No export, history, retained cache, application backups or external mailbox. A stopped service cannot purge until restarted. Local database volume deletion and host backups remain under the machine owner's control. Revisit retention before real data.

## R01 checkpoint · 2026-12-29

Engineering verified at 308ce02. Learning pending. See [review and evidence](learning/R01/review.md) and [walkthrough](learning/R01/index.md). Independent review of 1b3ab22..1b1ae13 found F1, a missing revision guard on return, and F2, missing startup cleanup coverage. Fresh review confirmed both in 1b1ae13..308ce02. The case contract checks the expected revision and advances on return, revision, reply, invalidation and reopening after proven absence. Persistence and decision rights remain R08 work.

Initial migration generation emitted StrEnum repr expressions. Persist enum values as strings and keep migration 0001 independent of runtime definitions. An early purge test compared permission error IDs. Compare an authorized second operator's business rows instead. Windows and Docker PostgreSQL suites each passed all 14 cases. Loopback API and walkthrough verified. No hosted CI or release. Next module R02 intake and normalization, retaining D4.
