# 002: Standard library only

## Decision

`mdtrail` uses only the Python standard library. It has no dependencies to
install.

## Why

A tool with no dependencies can be copied into any project and run with the
Python already there. There is nothing to pin, upgrade or audit, and the
whole tool stays small enough to read in a few minutes.
