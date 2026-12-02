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

Check the catalog on every pull request that touches it, and deploy it when
the change reaches `main`:

```yaml
name: Qluent catalog

on:
  pull_request:
    paths: [query_catalog.yml]
  push:
    branches: [main]
    paths: [query_catalog.yml]

jobs:
  catalog:
    runs-on: ubuntu-latest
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

      - name: Check the catalog
        run: qluent catalog validate

      - name: Deploy the catalog
        if: github.event_name == 'push'
        run: qluent catalog push
```

`QLUENT_API_KEY` is a project API key; keep it in a secret. `QLUENT_USER_EMAIL`
must be an owner of the project. Set `QLUENT_API_URL` as well if your project
is not on the default Qluent API.

Pull requests from forks do not receive secrets, so the check cannot run for
them.
