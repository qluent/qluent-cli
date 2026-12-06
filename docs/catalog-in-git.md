# Keeping the catalog in a repository

A project's query catalog can be edited in the app, or kept as a file in a
repository and deployed from there. The second way gives you what a repository
gives any other definition: changes are proposed in pull requests, reviewed,
and traceable to a commit.

Three commands do the work. All of them need the configured user
(`QLUENT_USER_EMAIL`) to be an **owner** of the project.

```bash
qluent catalog pull                 # write the live catalog to query_catalog.yml
qluent catalog status               # is the file the live catalog?
qluent catalog gaps                 # what is the file missing or has wrong?
qluent catalog validate             # check the file; exits 1 when it has problems
qluent catalog push                 # make the file the live catalog
```

Each takes a file path if yours is not `query_catalog.yml`
(`pull` takes it as `-o <file>`).

## Getting started

A catalog deployed from a repository should be changed only there, or the next
deploy undoes what was saved in the app. So a project owner hands it over,
and the app stops saving it. `pull` and `validate` work before that, so set
the repository up first. (To change the catalog from a file without a
repository, see [catalog-without-a-repository.md](catalog-without-a-repository.md).)

1. Put the catalog in the repository:

   ```bash
   cd your-repo
   qluent catalog pull
   git add query_catalog.yml
   git commit -m "Add the Qluent query catalog"
   ```

2. Hand the catalog over. In the app, a project owner adds this to the
   project's build configuration:

   ```yaml
   project_parameters:
     catalog_source: repository
   ```

   From then on the app shows the catalog without saving it: it can still be
   explored and drafted against there, and a draft is copied into the
   repository rather than saved. To give the catalog back to the app, remove
   the setting.

3. Change the file in a branch, open a pull request, and let CI check and
   deploy it.

If anything was saved in the app between steps 1 and 2, run `qluent catalog
pull` again and commit the difference before the first push.

## Is the file what is live?

```bash
qluent catalog status
```

It answers whether the file and the live catalog are the same catalog, and
names the live version. Run it before changing the file: if they differ and
you have changed nothing, the live catalog was changed somewhere else, and
pushing your file would undo that.

Do not answer this by pulling a copy and comparing the two files. The order of
a catalog's items, its comments and its layout are not stored, so a pulled
copy can read differently from your file while being the same catalog. The
two files match as text only when yours happens to be written exactly as the
backend writes it. `status` compares what the catalog says.

## What is the file missing?

```bash
qluent catalog gaps
```

It lists what the catalog assistant in the app would work through: broken
items, enabled tables no base reads, measures the project's validated queries
use that no metric defines, saved metrics with no catalog metric, dated bases
with no time breakdowns, and metrics another base could offer too.

It reads the file and changes nothing. With `--json-output` each gap carries a
`brief` saying what to change; make the change in the file, check it with
`qluent catalog validate`, and run `gaps` again to see it gone. A gap marked
`blocked` cannot be closed in the catalog as things stand, and says why.

To have the catalog assistant write the change for one gap:

```bash
qluent catalog propose <gap id>
```

It prints the items it would add or change and leaves the file alone. It
works from what the project knows that the file does not say (validated
queries, the values columns hold, saved metrics), and runs a new metric
against its saved definition on real rows. It is one model call per gap, so
ask for the gaps you mean to close rather than all of them.

A proposal can be argued with:

```bash
qluent catalog propose <gap id> --feedback "This cannot be broken down by seller; build it on order lines."
```

The assistant proposes again, knowing what it proposed last time for that gap
(the CLI keeps the last proposal per gap under `~/.qluent/proposals/`). What a
proposal must pass, including the check on real rows, stays the same, so
feedback changes how a gap is closed and not whether the result is right.
Gaps closed by rule (the week start, duplicate metrics, metrics offered on
another base) have no model to tell, and the command says so.

## What a push does

A push saves the file as a new version in the catalog's history, exactly like a
save from the app. The version's summary is the commit it was pushed from
(`git 3ee8369: Count delivered orders`), so the history in the app points back
at the repository. Use `--summary` to write your own.

- **A catalog with problems is refused.** `validate` runs the same checks, so a
  pull request that passes will deploy. `--allow-invalid` pushes it anyway.
- **Pushing the live catalog does nothing.** No version is made, and the
  command says so.
- **A push replaces what is live.** Once the catalog is handed over the app no
  longer saves it, so the live version is always the last push, and a push is
  based on whatever version is live at that moment. To have a push refused
  unless the live version is the one you expect, pass it:
  `qluent catalog push --base-version 23`.
- **Before the handover a push names the version the file was edited from**,
  and is refused when the catalog was saved in the app since. The version is
  the one `pull` or `status` last found in the file on that machine. Where
  neither has run, such as a fresh clone or a CI runner, the push is refused
  until you run `qluent catalog status` on a file that is the live catalog,
  or name the version with `--base-version`. See
  [catalog-without-a-repository.md](catalog-without-a-repository.md).

## GitHub Actions

The API key can replace the project's catalog, so the workflows are set up to
keep it away from code that has not been reviewed. Two rules do that:

- **The check runs on `pull_request_target`, not `pull_request`.** A
  `pull_request` job runs the workflow file from the pull request itself, so
  anyone who can open one could rewrite the job to print the key.
  `pull_request_target` runs the workflow file from your default branch, which
  a pull request cannot change. It reads `query_catalog.yml` from the pull
  request as a file and runs nothing else from it.
- **The deploy takes the key from a protected environment.** Create an
  environment (below it is called `qluent`), restrict it to your default
  branch, and store `QLUENT_API_KEY` there as an environment secret rather
  than a repository secret.

The check uses the same environment. A `pull_request_target` job runs on the
base branch's ref, so the rule that limits the environment to your default
branch admits it for pull requests into that branch, and nothing else.

If you would rather no pull request job held the key at all, leave the check
out. A deploy is still safe without it: `qluent catalog push` refuses a catalog
with problems, and the catalog that was live stays live.

`.github/workflows/qluent-catalog-check.yml`:

```yaml
name: Qluent catalog check

on:
  pull_request_target:
    paths: [query_catalog.yml]

permissions:
  contents: read

jobs:
  validate:
    # Pull requests from forks are not checked: they would spend your API
    # quota on anyone's request.
    if: github.event.pull_request.head.repo.full_name == github.repository
    runs-on: ubuntu-latest
    environment: qluent
    env:
      QLUENT_API_KEY: ${{ secrets.QLUENT_API_KEY }}
      QLUENT_PROJECT_UUID: ${{ vars.QLUENT_PROJECT_UUID }}
      QLUENT_USER_EMAIL: ${{ vars.QLUENT_USER_EMAIL }}
    steps:
      - uses: actions/checkout@v7
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          persist-credentials: false
      - uses: actions/setup-node@v7
        with:
          node-version: 22
      - run: npm install -g @qluent/cli --allow-scripts=@qluent/cli
      # The only thing taken from the pull request is this file, as data.
      # Do not add steps here that run scripts from the checkout.
      - run: qluent catalog validate
```

`.github/workflows/qluent-catalog-deploy.yml`:

```yaml
name: Qluent catalog deploy

on:
  push:
    branches: [main]
    paths: [query_catalog.yml]

permissions:
  contents: read

jobs:
  deploy:
    runs-on: ubuntu-latest
    environment: qluent
    env:
      QLUENT_API_KEY: ${{ secrets.QLUENT_API_KEY }}
      QLUENT_PROJECT_UUID: ${{ vars.QLUENT_PROJECT_UUID }}
      QLUENT_USER_EMAIL: ${{ vars.QLUENT_USER_EMAIL }}
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-node@v7
        with:
          node-version: 22
      - run: npm install -g @qluent/cli --allow-scripts=@qluent/cli
      - run: qluent catalog push
```

`QLUENT_USER_EMAIL` must be an owner of the project. Set `QLUENT_API_URL` as
well if your project is not on the default Qluent API.

Whoever can change workflow files on your default branch can still use the
key, as with any deploy secret. Protect that branch, and require review for
changes under `.github/workflows/`.
