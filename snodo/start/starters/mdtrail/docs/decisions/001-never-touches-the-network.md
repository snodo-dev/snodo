# 001: Never touches the network

## Decision

`mdtrail` checks only files on the local disk. It never opens a network
connection, even to verify a web link. Web and mail links are counted and
skipped.

## Why

Local checks are fast and give the same result on every machine and in every
CI run. A network check is slow, can fail for reasons unrelated to the
documentation, and needs credentials or rate limits on some hosts. Leaving
web links out keeps the tool predictable and usable offline.
