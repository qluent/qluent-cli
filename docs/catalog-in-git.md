# Keeping the catalog in a repository

A project's query catalog can be edited in the app, or kept as a file in a
repository and deployed from there. The second way gives you what a repository
gives any other definition: changes are proposed in pull requests, reviewed,
and traceable to a commit.

Three commands do the work. All of them need the configured user
(`QLUENT_USER_EMAIL`) to be an **owner** of the project.

```bash
qluent catalog pull                 # write the live catalog to query_catalog.yml
qluent catalog validate             # check the file; exits 1 when it has problems
qluent catalog push                 # make the file the live catalog
```

Each takes a file path if yours is not `query_catalog.yml`
(`pull` takes it as `-o <file>`).

## Getting started

```bash
cd your-repo
qluent catalog pull
git add query_catalog.yml
git commit -m "Add the Qluent query catalog"
```

From here, change the file in a branch, open a pull request, and let CI check
and deploy it.

## What a push does

A push saves the file as a new version in the catalog's history, exactly like a
save from the app. The version's summary is the commit it was pushed from
(`git 3ee8369: Count delivered orders`), so the history in the app points back
at the repository. Use `--summary` to write your own.

- **A catalog with problems is refused.** `validate` runs the same checks, so a
  pull request that passes will deploy. `--allow-invalid` pushes it anyway.
- **Pushing the live catalog does nothing.** No version is made, and the
  command says so.
- **A push replaces what is live.** By default it is based on whatever version
  is live at that moment, so a change someone made in the app after your last
  `pull` is overwritten. If the repository is where the catalog is kept, that
  is what you want; make changes there, not in the app. To have the push
  refused instead, pass the version your file came from:
  `qluent catalog push --base-version 23`.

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
      - run: npm install -g @qluent/cli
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
      - run: npm install -g @qluent/cli
      - run: qluent catalog push
```

`QLUENT_USER_EMAIL` must be an owner of the project. Set `QLUENT_API_URL` as
well if your project is not on the default Qluent API.

Whoever can change workflow files on your default branch can still use the
key, as with any deploy secret. Protect that branch, and require review for
changes under `.github/workflows/`.
