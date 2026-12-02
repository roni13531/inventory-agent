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
