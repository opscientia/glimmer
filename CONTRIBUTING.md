# Contributing to Glimmer

Glimmer is early, and outside experience is what it needs most. Questions, bug reports and "this overlaps with X" are all useful contributions.

## Pick a starting point

| You want to… | Do this |
|---|---|
| Ask something or report a problem | [Open an issue](https://github.com/opscientia/glimmer/issues/new/choose) |
| Point us to a related tool or standard | Open an "Integration or related work" issue; a link and one sentence is enough |
| Try Glimmer on your own study | Follow the quick start in the [README](README.md), then tell us where you got stuck |
| Add fields for your kind of data | Write a [domain profile](glimmer/schema/profiles/). No schema proposal needed |
| Add a node or edge type | Open an issue titled `schema-rfc: …` before writing code. See [extending the schema](docs/extending-the-schema.md) |
| Fix code or docs | Send a pull request. For anything large, open an issue first |

## Set up

You need Python 3.10 or newer. FSL, DataLad and Docker are not required for most changes.

```bash
git clone https://github.com/opscientia/glimmer.git
cd glimmer
python -m venv .venv && . .venv/bin/activate
pip install -e '.[imaging]'

python -m unittest discover -s tests
glimmer doctor examples/retrieval-adapter/rokb --strict
```

## Before you open a pull request

- Run the two checks above.
- Add a test if you change behavior.
- Say what you ran and what you could not run.
- Never commit participant identifiers, private data or keys.
- Keep the graph as plain files. The core does not depend on a database.

AI-assisted contributions are welcome. You are responsible for checking them. Coding agents should read [AGENTS.md](AGENTS.md) first.

By contributing, you agree that your work is released under the [MIT License](LICENSE).
