# mdtrail

`mdtrail` finds dead links between the Markdown files of a project without
using the network. It checks relative file links and `#fragment` links,
ignores links in code, and skips links it cannot check locally.

## What it does

- Walks the files and folders you give it and reads every `.md` file. It skips
  folders whose name starts with a dot and `node_modules`, unless you name
  that folder on the command line.
- Checks relative file links and links starting with one `/`, which are looked
  up from the folder where you started `mdtrail` (the top of the project in
  normal use).
- Turns headings into GitHub-style anchors: lower case, spaces to hyphens,
  punctuation removed. HTML `id="..."` and `name="..."` attributes in the file
  also count as anchors, outside code.
- Checks a `#fragment` against those anchors in Markdown files. For a link to
  any other existing file, the `#` part is ignored.
- Reports each dead link on one line with its file, line number and target.
- Ignores links inside fenced code blocks and inline code.
- Skips and counts `http://`, `https://`, `mailto:`, any other scheme such as
  `tel:` or `vscode:`, and links starting with `//`.
- Exits with `0` when all links work, `1` when a link is dead, and `2` when
  a given path does not exist or a Markdown file is not valid UTF-8. A file
  that is not UTF-8 is named on standard error and the other files are still
  checked.
- Links written as `[text][name]` are not checked yet.

## Example

Given `docs/guide.md`:

```md
# Guide

Read the [intro](intro.md) and the [setup](setup.md#install).
See [the site](https://example.com) for more.
```

Running:

```sh
python3 mdtrail.py docs README.md
```

prints:

```text
docs/guide.md:3: dead link: setup.md#install
Skipped 1 web or mail link(s).
```

and exits with `1`.

## Run it

```sh
python3 mdtrail.py docs README.md
```

Point it at any files or folders. Folders are searched for Markdown files.
Folders named on the command line are searched even if they start with a dot
or are called `node_modules`.

## Run the tests

From this folder:

```sh
python3 -m unittest
```

## Known limit

Two headings with the same text in one file get the same anchor. GitHub
numbers the second one (`#heading-1`), but `mdtrail` does not yet. A link to
the numbered anchor is reported as dead. Fixing this is a good first task.
