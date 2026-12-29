# dotgap

`dotgap` tells you what is missing in your `.env` file compared with your
`.env.example`. It reports variables that are missing, that are empty, and
that appear only in `.env`, by name and line number. It never prints a value.

## Example

`.env.example`:

```dotenv
API_URL=https://api.example.com
DATABASE_URL=postgres://user:secret@localhost/app
LOG_LEVEL=info
```

`.env`:

```dotenv
API_URL=https://api.example.com
DATABASE_URL=
DEBUG=1
```

Run it:

```sh
python3 dotgap.py
```

Output:

```text
missing: LOG_LEVEL (.env.example:3)
empty: DATABASE_URL (.env:2)
only in .env: DEBUG (.env:3)
```

The command exits with `0` when there are no gaps, `1` when there is a gap,
and `2` when a file cannot be read.

A quoted value may run over several lines until its closing quote, and the
lines inside it are never read as variables. A line with `=` whose name does
not look like a variable name is reported by line number only with the words
"not a variable name", and a quoted value that never closes is reported with
its name and starting line without reading anything after that line.

## Usage

```sh
python3 dotgap.py
python3 dotgap.py --env local.env --example sample.env
```

`dotgap.py` uses only the Python standard library and needs Python 3.10 or
newer.

## Tests

```sh
python3 -m unittest
```

## Decisions

- [Values are never printed](docs/decisions/001-values-never-printed.md)
- [Standard library only](docs/decisions/002-standard-library-only.md)

## First task idea

A variable that appears twice in one file is not handled specially yet. This
is left open on purpose for a first contribution.
