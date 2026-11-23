# Contributing

Contributions are welcome. Please keep changes focused, testable, and compatible
with Windows 10/11.

## Before submitting

1. Fork the repository and create a descriptive branch.
2. Install dependencies with `install.bat`.
3. Run the test suite:
   ```powershell
   .venv\Scripts\python -m unittest discover tests
   ```
4. Document user-facing or safety-related behavior changes.
5. Open a pull request explaining the problem, solution, and test coverage.

## Safety

Do not submit unverified device writes or changes that can bypass the existing
backup, verification, and rollback safeguards.
