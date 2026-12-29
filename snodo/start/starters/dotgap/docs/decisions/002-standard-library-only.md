---
adr: 002
status: Accepted
---

## 002: Standard library only

- **Status**: Accepted
- **Context**: `dotgap` is a small starter project. A new contributor should
  be able to read it in a few minutes and copy it into any repository
  without setting up a package manager or a virtual environment.
- **Decision**: `dotgap.py` and its tests use only the Python standard
  library. There is no dependency file and no install step.
- **Consequences**: The folder can be dropped into any project and run with
  Python directly. Features that would need a third-party parser are left
  out on purpose.
- **Alternatives considered**: Use `python-dotenv` — rejected because it adds
  an install step and hides the parsing rules a newcomer is meant to learn.
  Package it with a build backend — rejected because packaging is separate
  work and not needed to run the tool.
- **Evidence**: `dotgap.py` imports only `argparse`, `sys` and `pathlib`;
  `test_dotgap.py` adds `subprocess`, `tempfile`, `unittest` and `pathlib`.
