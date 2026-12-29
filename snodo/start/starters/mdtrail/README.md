# mdtrail

`mdtrail` finds dead links between the Markdown files of a project without
using the network. It checks every relative file link and every `#heading`
link, ignores links in code, and skips web and mail links.

## What it does

- Walks the files and folders you give it and reads every `.md` file.
- Turns headings into GitHub-style anchors: lower case, spaces to hyphens,
  punctuation removed.
- Reports each dead link on one line with its file, line number and target.
- Ignores links inside fenced code blocks and inline code.
- Skips `http://`, `https://` and `mailto:` links and prints how many it saw.
- Exits with `0` when all links work, `1` when a link is dead, and `2` when
  a given path does not exist.

## Example

Given `docs/guide.md`:

```md
# Guide

Read the [intro](intro.md) and the [setup](setup.md#install).
See [the site](https://example.com) for more.
```

Running:

```sh
python mdtrail.py docs README.md
```

prints:

```text
docs/guide.md:3: dead link: setup.md#install
Skipped 1 web or mail link(s).
```

and exits with `1`.

## Run it

```sh
python mdtrail.py docs README.md
```

Point it at any files or folders. Folders are searched for Markdown files.

## Run the tests

From this folder:

```sh
python -m unittest
```

## Known limit

Two headings with the same text in one file get the same anchor. GitHub
numbers the second one (`#heading-1`), but `mdtrail` does not yet. A link to
the numbered anchor is reported as dead. Fixing this is a good first task.
