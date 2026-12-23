# Trusted Main-Branch Review Design

**Date:** 2026-12-22

## Intent

Give pull requests targeting `main` an independent static-review status produced by code already present on the default branch. The existing PR workflow reviewer is useful, but a pull request can change its own workflow and reviewer implementation; that is not an independent trust boundary.

## Approach

Use a default-branch `workflow_run` workflow instead of a PR-controlled reviewer or privileged `pull_request_target` workflow. It validates canonical GitHub metadata, reviews API-provided changed-file patches and exact Python Git blobs, and posts `jarvis/trusted-static-review` on the exact current PR head SHA.

## Security design

- Pin upstream validation workflow IDs and names from actual GitHub runs.
- Only review current, open, same-repository PRs whose base is `main` and whose head SHA matches the completed run exactly.
- Never check out, download, import, or execute PR code or artifacts in the privileged workflow.
- Fetch Python source from the exact Git tree and blob; require regular file modes `100644` or `100755`, rejecting symlinks.
- Fail closed on stale heads, unexpected workflows, fork PRs, malformed paths, missing patches, truncated trees, malformed source, syntax errors, or excessive file counts.
- Require tests to accompany changes in production source trees.
- Any change to workflow files or trusted review source is blocked for separate human/admin review.

## Constraints

The trusted status is not active until the new workflow is merged to the default branch, and it is not enforced until the existing repository ruleset requires the exact status context from GitHub Actions.

The repository already has an active ruleset named `JARVIS main protection` (ID `30252754`) targeting `refs/heads/main`. Live inspection confirmed that it currently enforces pull requests, deletion protection, and non-fast-forward protection, but requires zero approving reviews and no CI/status checks. After this bootstrap PR is separately reviewed and merged, repository administration must update that existing ruleset rather than create a duplicate.

The initial bootstrap PR therefore needs independent human/admin review because the trusted workflow does not exist on the default branch until merge. The trusted status remains unenforced until the ruleset is updated to require `jarvis/trusted-static-review` from GitHub Actions and the existing required CI checks.

This change does not merge PRs, deploy Workers, sign or install APKs, qualify the Firecracker host, or authorize income actions.

## References

- [GitHub Actions workflow_run event](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)
- [GitHub Actions secure-use guidance](https://docs.github.com/en/actions/reference/security/secure-use)
- [GitHub commit status API](https://docs.github.com/en/rest/commits/statuses)
- [GitHub ruleset status-check rules](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets)
