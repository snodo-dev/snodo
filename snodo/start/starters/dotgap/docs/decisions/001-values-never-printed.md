---
adr: 001
status: Accepted
---

## 001: Values are never printed

- **Status**: Accepted
- **Context**: `dotgap` reads two files that often hold real secrets: `.env`
  and `.env.example`. People paste real credentials into example files too,
  and terminal output can end up in logs, issues or screenshots.
- **Decision**: The tool prints only variable names, file names and line
  numbers. It never prints a value from `.env` or from `.env.example`, not
  even when reporting an empty or missing variable.
- **Consequences**: Reports are safe to share and paste into a ticket or CI
  log. A user cannot see the value that is present, only where it is.
- **Alternatives considered**: Print values for context — rejected because a
  single pasted report could leak a secret. Print truncated values — rejected
  because a prefix is still a leak and is not needed to find a gap.
- **Evidence**: Tests in `test_dotgap.py` put distinct secret strings in both
  files and assert that neither appears in the output.
