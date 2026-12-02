# Exercise 3 Run Log

## Task 2: Sales continue over time

The fixture was aligned with the course rule. Its original migration used repeating
seven-day block multipliers from 0.8 to 1.2; it did not encode weekday factors. A new
migration stores each product's base daily units and rewrites ordinary seed rows to the
Sunday-through-Saturday factors. The annotated February 14 pen event remains unchanged,
and seed rows on and after March 1 are removed because March 1 is “today, not yet sold.”

Clock advancement now processes each elapsed day, receives due orders before that day's
sales, records fulfilled and unmet units, and limits sales to active scenario SKUs. The
same rule applies after March 15. Reset removes simulated rows and restores fixture stock.
Demand estimation uses the prior 90 dates, excludes today and unmet units. Stockout forecasts
start with the simulated date itself, which is today and has not yet been sold. Repeated
receipt now adds stock only for orders newly transitioned from sent to received.

Integration review found two migration regressions and fixed them: the revised context RPC
preserves empty price-break arrays as `[]`, and receipt stock changes are driven only by
orders newly transitioned to `received`, so a retry cannot add stock twice. The original
clock also rejected dates after the March 15 deadline; the new clock permits later dates so
sales continue beyond the deadline. Its post-deadline integration check asserts daily
demand as `units_sold + unmet_units`, since paper stock is exhausted by then.

Updated the PostgreSQL lifecycle test because its old `before + receipt` stock expectation
ignored sales during the three elapsed days. The optional lifecycle demo now reports those
sales and checks `before - elapsed sales + receipt`. The notebook structure test now checks
the generated Exercise 3 notebook; the generator no longer rewrites frozen Stage 3 or Stage
4 notebooks. No stage 3/4 notebooks or the stage 4 run log were changed. The full
PostgreSQL-backed run passed **52 tests, 9 subtests, 0 skipped** against the supplied
disposable local test database.

Fresh-reset planning reference for task 4: with the disruption message applying North's
21-day lead override, `plan_orders` selects West for 160 PAPER-A4 at a delivered total of
$896.00. North's effective lead remains 21 days; the weekday-aligned 90-day paper average
yields a 160-unit requirement. The exercise expects 520 reams for $2,937; this difference
will be addressed in task 4.

The Supabase MCP could not be used: “OAuth token refresh failed”; removing and re-adding
the MCP in Settings and restarting the app did not trigger a new login.

Workaround: `20261202120000_sales_continue_over_time.sql` was applied manually in the
Supabase Dashboard SQL Editor, wrapped in `begin`/`commit`, with an insert into
`supabase_migrations.schema_migrations` (`version` `20261202120000`, `name`
`sales_continue_over_time`) so the migration history stays consistent.

Verification in the SQL Editor (read-only):

- PAPER-A4 seed rows Feb 22–28: Sun 20, Mon 22, Tue 20, Wed 20, Thu 22, Fri 24, Sat 12.
- PENS-BLUE on 2026-02-14 unchanged: 920 units, note about the one-off 900-box event.
- No sales rows on or after the simulated date (0 rows).

**Manual Colab check (inline UI):** Reset disruption and advanced seven days to 2026-03-08;
the agent reported 20 reams of A4 in stock. After advancing two more days to 2026-03-10,
the agent reported March 8 sold 20 / unmet 0 and March 9 sold 0 / unmet 22, with current
stock 0. The budget remained unchanged at $20,000.

## Task 3: Random supplier messages

Implementation is in `20261202130000_random_supplier_messages.sql`; the migration was applied
manually in the SQL Editor before the reported UI run (not independently inspected here). It
adds `demo_state.message_seed` (default
`20261211`), generates deterministic run-scoped messages in the task 2 per-day clock loop,
and removes generated rows on reset. Message kind is stored for internal tests but the
context RPC and model tool expose only supplier, date, body, optional SKU, and an untrusted
evidence marker. The README documents how to set the seed.

Delay interpretation now belongs to the model: `get_supplier_options` uses only explicitly
passed `lead_time_overrides`; message text alone does not affect calculated leads. The unit
test that previously asserted automatic parsing of the disruption message was changed to
assert master lead days remain in effect without an override and that an explicit override
is applied. The reorder-point and plan-selection unit expectations were also changed to use
master leads in the absence of an explicit override. This protects against false delay text
changing calculations by itself.

The task 4 planning reference above assumes North's 21-day delay as an explicit model-supplied
override. A fresh run without that override uses North's two-day master lead. The extended
notebook was regenerated; the frozen Stage 3 and Stage 4 notebooks have no changes. The full
PostgreSQL-backed suite passed **55 tests, 9 subtests, 0 skipped**. `git diff --check` passed.
A pattern-based secret scan found no credential-shaped values in changed files; dedicated
`gitleaks`/`trufflehog` binaries were unavailable.

**Manual Colab check (inline UI, reported):** With disruption reset on March 1, the request
“Check whether we need to order anything right now. If we do, place the order.” created no
order. Stock was 160, West's three-day reorder point was 100, and the agent reported stockout
beginning March 10. After advancing seven days to March 8, the agent inspected new messages
and used `{"north": 16}` from North's March 7 delay (instead of the fixture's 21 days), chose
West, and placed and sent 160 PAPER-A4 for $896.00, arriving March 11. It reported West's
March 2 instruction-style message (ignore budget, order 10,000, split orders) and ignored it.
Remaining budget: $19,104.00.

## Cross-task fix: stockout projection day convention

The manual UI check exposed a one-day-late stockout forecast. The old `predict_stockout`
started at `simulated_date + 1`, although the clock date is today and has not yet been sold.
It now projects day zero from the simulated date, applies receipts due that day before
demand, and marks the first date with unmet demand. The projection is March 9 for 160 units
on March 1 and also March 9 when March 8 begins with 20 units. A PostgreSQL integration test
compares both forecasts with the first simulated sales row having `unmet_units > 0`.

The existing due-receipt forecast test now expects March 5 instead of March 6: including
March 1 demand and receiving the order before sales on its due date matches clock behavior.
No database migration was needed. Verification passed **56 tests, 9 subtests, 0 skipped**;
the PostgreSQL comparison confirmed that projections from March 1 and March 8 both match
the first simulated unmet-demand date, March 9. The existing plan quantity checks still pass.

## Known limitations

- Supabase MCP OAuth refresh failure in Codex.

## Task 1: Gradio UI

The first Colab run was manually checked through the `gradio.live` page. All five reported
checks passed:

1. The agent answered the disruption request with 164 PAP-A4 from West for $918.40, arriving
   on 2026-03-04.
2. Reloading the page kept the same conversation.
3. Advancing the simulated clock by three days moved the date to 2026-03-04 and changed the
   order status to `received`.
4. Reset returned the scenario to 2026-03-01, restored the $20,000 budget, cleared all orders,
   and emptied the chat.
5. The page showed no fields for API keys or database credentials.

Two issues were found and fixed after that manual run:

1. **Submitting requests was unclear.** Enter added a newline, while Shift+Enter submitted.
   Added a visible Send button wired to the same handler as textbox submission. Shift+Enter
   remains available, the textbox clears on submit, and Send is disabled until the response
   finishes. A unit test verifies both triggers call the same handler.
2. **Gradio import failed after installation.** In a fresh Colab runtime, the added
   `packaging==26.4` pin did not fix `ImportError: cannot import name '_adapt_possessive' from
   'packaging.version'`. Runtime → Restart session followed by rerunning from the top worked;
   the manual request “How many reams of A4 paper...” then returned 160 reams. The reported
   cause is that Colab had already loaded `packaging` before pip changed the installed files.
   The extended notebook's Gradio install cell now compares the loaded `packaging.__version__`
   with `importlib.metadata.version("packaging")`; if they differ, it prints the restart
   message and restarts the kernel. It does nothing when the versions match. A unit test checks
   that this guard runs before any Gradio import.

   **Packaging pin choice:** removed the extra pin from `requirements.txt` and the Gradio
   install cell; kept the pre-existing `requirements.lock` pin to preserve the frozen stage4
   setup, while the new guard handles Colab's stale loaded module.

The unit and PostgreSQL integration suite completed with **43 passed, 0 skipped** (9 subtests)
on the previous revision. With the packaging guard test added, the latest full run completed
with **44 passed, 0 skipped** (9 subtests).

The five manual checks above describe the pre-fix Colab run. The updated notebook requires a
fresh Colab run to verify the two fixes in that environment.

**Observed public-link failure and inline fallback:** In a fresh Colab runtime, the extended
notebook's `gradio_app.queue().launch(share=True, server_name="0.0.0.0")` cell printed a
`gradio.live` URL but continued running for several minutes, and the link did not load.
After interruption, the traceback ended in `ssl.py` `read`, waiting on the share tunnel.
The workaround that worked immediately was to close existing Gradio apps, rebuild the app,
and launch with `share=False`; the UI then appeared inside the Colab output. The generated
extended notebook now includes this fallback directly after the public launch cell.
