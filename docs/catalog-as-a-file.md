# Changing the catalog from a file

A project owner can change the query catalog from a file on their own machine:
pull it, edit it (by hand or with a coding agent), check it, and push it. The
app's editor keeps working beside it.

```bash
qluent catalog pull                 # write the live catalog to query_catalog.yml
# ... change the file ...
qluent catalog validate             # check it; exits 1 when it has problems
qluent catalog push --summary "Add average order value"
```

The configured user (`QLUENT_USER_EMAIL`) must be an **owner** of the project,
and the backend must be recent enough to accept a push from a file. An older
one answers `CATALOG_NOT_MANAGED_FROM_REPOSITORY`.

## What keeps the app and the file from undoing each other

Every push names the catalog version the file was edited from. When someone
saved the catalog in the app after that version, the push is refused with
`CATALOG_CONFLICT` and nothing changes.

You do not pass the version yourself. `pull` notes the version it wrote,
`status` notes it when the file turns out to be the live catalog, and a
successful `push` notes the new one. The note is kept beside the CLI's config
(`~/.qluent/catalog-base/`), per project and per file. `--base-version` names
it by hand.

A push of a file with no note is refused: nothing says what it was edited
from, so it could undo a change it never saw. That includes a push from a
machine that never pulled, such as a CI runner: there, pass `--base-version`.

The one exception is a project with no catalog yet. Its first push needs no
version, because there is nothing to undo.

## After a conflict

```bash
qluent catalog pull --output live.yml   # what is live now, and its version
# bring your change into live.yml
qluent catalog push live.yml --summary "Add average order value"
```

Pull into another file. `pull` overwrites the file it writes, your change
included.

## Undoing a push

A push is a new version in the catalog's history, the same as a save from the
editor. An owner restores an earlier version in the app.

## Always pass `--summary`

The summary is what the history in the app shows for the version (54
characters). Without `--summary` and outside a git repository every version
is labelled "Push from qluent CLI".
