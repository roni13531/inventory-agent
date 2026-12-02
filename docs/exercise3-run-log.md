# Exercise 3 Run Log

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
2. **Gradio import failed after installation.** Colab reported that `_adapt_possessive` could
   not be imported from `packaging.version`; restarting the runtime and rerunning cells worked.
   The extended notebook now pins `packaging==26.4` with Gradio and places the requested
   Runtime → Restart session guidance immediately after the install cell.

The unit and PostgreSQL integration suite completed with **43 passed, 0 skipped** (9 subtests).

The five manual checks above describe the pre-fix Colab run. The updated notebook requires a
fresh Colab run to verify the two fixes in that environment.
