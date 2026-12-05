# CI evidence

Workflow: `.github/workflows/ci.yml`. The `test` job runs pytest on the runner. The `image` job builds the Docker image, reruns pytest inside it, and on push to `main` (or a `v*` tag) publishes to GHCR using only `GITHUB_TOKEN`.

- First passing run (commit `bba7952`): https://github.com/Ahmed-Ijaz-A/nvda-23i-0644/actions/runs/47498269368. Jobs `test`: success; `image`: success; step "Publish versioned image": success.
- Image: `ghcr.io/ahmed-ijaz-a/nvda-23i-0644:main` and `:sha-<12-char commit>`.
- The two earlier failed runs (`0e4e5e3`, `bd7c271`) came from the previous workflow version and were superseded by this one.

Note: GHCR packages are private by default. Make the package public (or grant the instructor access) under GitHub → Packages → nvda-23i-0644 → Package settings.
