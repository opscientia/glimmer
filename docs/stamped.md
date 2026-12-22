# How Glimmer relates to STAMPED

[STAMPED](https://github.com/stamped-principles/stamped-principles-schema) defines properties of a reproducible research object: Self-contained, Tracked, Actionable, Modular, Portable, Ephemeral and Distributable. This page maps Glimmer 0.9.1 to version 0.3.0 of its principles.

**Glimmer does not make a project STAMPED-compliant.** It records and checks some of the evidence. The rest depends on how you set up the project, usually with DataLad and containers.

Run `glimmer stamped <rokb>` to see which evidence your own project has and what to do next. Add `--json` for other tools.

### Save the result on a study

```bash
glimmer stamped research-program --program program-ads --write
glimmer stamped research-program --program program-ads --write \
  --judge M.3=met --by persona-lead --note "CC0 data, MIT code"

# Which studies still lack a pinned environment?
glimmer query research-program --type program --field stamped.P2.status=missing
```

Each requirement becomes its own field on the `program` node, from `stamped.S1` to `stamped.D3`. `status` is `found`, `partial`, `missing`, `none` (nothing to check) or `review` (a person must judge). Many checks stop at `partial`, because Glimmer can test the files a run declares but cannot see the ones it does not. What the tool found (`status`) is kept apart from what a person decided (`judgment`). `must-open` lists the required items that are still unsettled. If a graph holds several studies, only nodes linked to the chosen one are checked.

 The Glimmer agent skill uses the same command. The table below describes Glimmer itself.

- **Checked**: Glimmer tests this and reports a failure.
- **Recorded**: Glimmer stores it, but does not test that it is complete.
- **Up to you**: possible in a Glimmer project, but Glimmer does not check it.
- **Gap**: Glimmer has no adequate support yet.

| Code | Level | Requirement, in short | Status | What Glimmer does today |
|---|---|---|---|---|
| S.1 | must | Everything needed is reachable from one top-level object | Up to you | The graph lives in the project folder and can name DataLad subdatasets. Nothing confirms the set is complete. |
| S.2 | must | Licenses are retrievable with the content | Gap, except imports | Archive imports store the stated license as an SPDX identifier, or say it is missing or unrecognized. Other nodes have no license field. |
| T.1 | must | Persistent content identifiers for all components | Checked, for run files | Run-records pin inputs and outputs by hash, and `glimmer rerun` compares them. Files never named in a run are not covered. |
| T.2 | should | One content-addressed version control system | Up to you | Works in Git and DataLad; neither is required. |
| T.3 | must | Provenance of all modifications | Gap | `glimmer run` records changes made by code. Manual edits are only in Git history, if you commit them. |
| T.4 | should | Code-driven provenance is recorded by program | Recorded | `glimmer run` writes the run-record. With DataLad it also makes a `datalad run` commit. |
| T.5 | must | Provenance includes versions of all components | Recorded, in part | Stores hashes for the script, inputs, outputs and container image. Packages on a native host are not recorded. |
| A.1 | must | Enough instructions to reproduce all results | Recorded, per run | Each run-record holds its command. `glimmer doctor` lists results that have no run-record. |
| A.2 | should | Procedures are executable | Checked, when rerun | `glimmer rerun` executes the stored command and compares outputs. |
| M.1 | should | Modular structure | Up to you | `program` nodes and subdatasets support it. |
| M.2 | may | Components included directly or linked | Up to you | Dataset nodes can point to subdatasets. |
| M.3 | should | Each module's license is declared and checked for compatibility | Gap | Not supported. |
| M.4 | should | Different access rules live in separate modules | Up to you | Dataset nodes can carry an access tier. Separation is not checked. |
| P.1 | must | No undocumented dependence on the host | Gap | Native runs are allowed and marked `pinned: false`, but what they used from the host is not listed. |
| P.2 | must | Environments are explicitly specified | Recorded, for container runs | Stores the container name and image hash. |
| P.3 | must | Environment definitions are version controlled | Up to you | DataLad can track the image and its recipe. Glimmer does not look for a recipe. |
| E.1 | should | Results come from ephemeral environments | Up to you | `glimmer worker` runs jobs in isolated containers. `glimmer run` works in your project folder. |
| D.1 | must | Components are persistently retrievable by others | Gap | Can record where data lives. Does not check that others can fetch it, or that it will last. |
| D.2 | should | Environments can be rebuilt | Gap | An image hash identifies an environment but does not say how to build it. |
| D.3 | should | Each module has a license with a resolvable identifier | Gap, except imports | Recognized licenses on imported datasets link to SPDX. |

## What we plan to close first

1. A license identifier on methods, outputs and datasets that were not imported (S.2, D.3).
2. A link from each container image to its recipe (P.3, D.2).
3. A list of the packages a native run relied on (P.1).

Corrections are welcome in [issue #33](https://github.com/opscientia/glimmer/issues/33), especially where a status looks too generous. The short requirement text above is our paraphrase; the STAMPED repository has the exact wording.
