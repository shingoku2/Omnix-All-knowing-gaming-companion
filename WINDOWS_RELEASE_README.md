# Windows release checklist

1. Create a fresh Python 3.11.5+ environment and install `.[dev,build]`.
2. Run the full headless test suite and fatal lint/security checks.
3. Build with `Omnix.spec` and verify the executable on Windows.
4. Confirm Ollama connectivity, profile migration backups, credential storage,
   and Accessibility/input permissions where applicable.
5. Publish by pushing a `vX.Y.Z-rcN`, then `vX.Y.Z`, tag: the GitHub release
   workflow builds, smoke tests and attaches the versioned bundles and
   `SHA256SUMS.txt`. See "Cutting a release" in `docs/CI_CD_GUIDE.md`.

The GitHub release workflow performs the cross-platform build matrix. Code
signing and update delivery require a separate production security process.
