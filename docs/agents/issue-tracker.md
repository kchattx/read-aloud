# Issue tracker: GitHub

Use `gh` for issues and specs in `kchattx/read-aloud`. Verify the target repo with `gh repo view --json nameWithOwner` before creating issues. Use `gh issue create`, `gh issue view`, and `gh issue list` to publish, read, and query issues. Comment with `gh issue comment` before closing with `gh issue close`.

**PRs as a request surface: no.**

## Wayfinding operations

- Label the map `wayfinder:map` and each decision ticket `wayfinder:<type>`. Use native sub-issues and native blocking. With older `gh`, use `gh api` against `issues/<parent>/sub_issues` with `sub_issue_id` and `issues/<child>/dependencies/blocked_by` with `issue_id`; both take numeric database IDs from the issue API.
- If native relationships are unavailable, use a child task list on the map, `Part of #<map>` on each child, and `Blocked by: #<issue>` for blockers.
- Take the first open, unassigned child in map order whose blockers are all closed. Claim it first with `gh issue edit <issue> --add-assignee @me`.
- Post the resolution as a comment, close the child issue, and append a named link and one-line gist to the map.

The existing map under `.scratch/read-along-v1/` remains local; follow the local ticket files when given that map's path.
