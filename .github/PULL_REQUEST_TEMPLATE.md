## Description

<!-- Provide a description of what your PR introduces or changes. -->

e.g. This PR refactors the X submodule, applying Y's algorithm to improve Z by K percent.

## Related Issues

<!-- Link the GitHub issue this PR resolves. File an issue first if one does not already exist. Search open and closed issues before filing. -->

- Closes #0, a short description of the linked issue.

## Breaking changes

<!--
State whether existing snapshot output changes.
Any change that would require a Syrupy consumer to update committed snapshots is a breaking change, even if it is a bug fix.
If you believe this change is breaking, explain why. Ideally also note it in the commit message.
If the new behavior is opt-in and default snapshots stay the same, say so.
-->

This PR does not change existing snapshot output.

## Checklist

<!-- Please mark items as completed where appropriate. e.g. [x]. -->

- [ ] This PR has sufficient documentation.
- [ ] This PR has tests covering the change, aiming for 100% coverage.
- [ ] I ran `inv test` and `inv lint` locally.
- [ ] This PR title satisfies semantic [convention](https://www.conventionalcommits.org/en/v1.0.0/#summary).
- [ ] I have read and understood this change and can discuss it in review.
- [ ] I will answer maintainer questions myself.
- [ ] This PR does not change existing snapshot output, or the new behavior is opt-in / I explained why it is breaking.

## Additional Comments

<!-- Feel free to add any additional comments related to this PR. -->

No additional comments.
