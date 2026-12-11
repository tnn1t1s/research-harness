---
name: research-graph
description: Read and write the local git and shared hosted research graph to prevent duplicate experiments, trace upstream/downstream lineage, commit pre-run predictions, close out findings and open questions, and pass mechanical graph audits. Use BEFORE proposing any hypothesis or experiment, BEFORE starting a run, and IMMEDIATELY AFTER every run finishes.
---

# Research Graph: Anti-Duplication, Lineage & Close-Out Discipline

Researchers and agents across sessions and machines do not share chat history; the typed research graph is the shared memory. Reading it before planning prevents repeating refuted or in-flight work. Writing to it at fixed moments ensures every result, negative branch, scope boundary, and open question is discoverable by the next session.

Node IDs match their filenames under `research/nodes/`: `Q-` (question), `E-` (experiment), `F-` (finding), `A-` (artifact). Cross-study edges declared under `[links]` in `study.toml` use `<study>/<node-id>`.

## 1. Read the Graph First (Before Proposing Any Work)

Never propose an experiment, baseline, or repair from memory. Start every session or round by querying existing work:

```sh
# 1. Inspect open/in-flight runs, refuted/dead-end branches, current findings, and open questions
research graph status studies/<study>/research

# 2. If connected to a shared hosted workspace, pull peer records across machines
research graph pull --prefix <repo-or-study>

# 3. Search local, cross-linked, and remote records for overlapping ideas or failure modes
research graph search studies/<study>/research "<topic keywords>"
# (add --include-remote when RESEARCH_GRAPH_ENDPOINT and RESEARCH_GRAPH_TOKEN are set)

# 4. Trace full upstream ancestors and downstream descendants of the node you plan to build on
research graph lineage studies/<study>/research <node-id>

# Show the graph to a person: writes preview/<study>-graph.html (no network access) and opens it
research graph view studies/<study>/research --open
```

### Anti-Duplication Rules
- **Never duplicate an `open` experiment:** An `open` `E-` node (local or remote) means that exact test is already planned or running. Coordinate or pick a distinct branch.
- **Never repeat a `refuted` or `dead-end` branch blindly:** Only revisit a closed branch if you cite its ID in `builds_on:` or `motivated_by:` and state the specific new mechanism, dataset fix, or hardware regime that changes why it failed.
- **Respect finding `scope:`:** An observation measured on one dataset split, resolution, or hardware class is not a universal fact outside its stated `scope:`; transferring it to a new regime is a `question` (`Q-`) or `hypothesis` (`F-` with `kind: hypothesis`) to test.

## 2. Write Before a Run (Prediction & Lineage Anchor)

Before submitting a run to `research bench`, commit `nodes/E-<slug>.md` with `status: open`, an explicit quantitative `prediction:`, and at least one lineage anchor (`builds_on:` or `motivated_by:`):

```markdown
---
id: E-<slug>
type: experiment
title: <what is run, on what dataset and hardware>
date: <YYYY-MM-DD>
status: open
question: <hypothesis tested and what each outcome decides>
runs: [<run-id>]
result: not yet run
prediction: <expected metric range with units and refutation threshold>
builds_on: [<prior E- or F- nodes this starts from>]
motivated_by: [<Q- node this answers>]
---
```

- `status: open` is the only valid status before grading (`planned` and `running` are invalid).
- **Never edit the `prediction:` line after committing it.** Changing `prediction:` later moves its git commit timestamp past `measurements/<E-id>.tsv` and fails `research graph check`.
- If collaborating on a shared hosted workspace, run `research graph sync` right after committing the `open` node so peers immediately see the run is in flight.

## 3. Write After a Run (Grade, Measurements & Five Close-Out Questions)

In a single close-out commit after a run completes:

1. **Grade `<E-id>.md`:** Set `status` to `supported`, `refuted`, `inconclusive`, or `dead-end`. Replace `result:` with one self-contained sentence naming the run ID and measured numbers with units (never write `"see E-..."`). Fill in body sections `## Results`, `## Conclusion`, and `## Learnings`. Keep refuted and negative runs permanently in the graph.
2. **Write `measurements/<E-id>.tsv`:** 8 tab-separated columns (`suite`, `dataset`, `tier`, `metric`, `value`, `unit`, `condition`, `run`), where `run` appears in the experiment's `runs:` list.
3. **Answer all five close-out questions in the graph** (enforced by `research graph audit`):

| Close-out check | If yes | If no |
|---|---|---|
| Does the run establish a reusable claim (`observation`, `invariant`, `heuristic`, `default`)? | Create `nodes/F-<slug>.md` with `kind:` and `scope:`, write the claim + numbers in `result:`, and add `supports: [F-<slug>]` on `<E-id>` | Add `# closeout: no new finding - <reason>` inside `<E-id>.md` front matter |
| Does it contradict an existing finding? | Add `refutes: [F-<old>]` on `<E-id>` and set `F-<old>` to `status: rejected` | Nothing |
| Did it surface an unresolved uncertainty worth testing later? | Create `nodes/Q-<slug>.md` with `status: open` and `decision:`, and add `raises: [Q-<slug>]` on `<E-id>` | Add `# closeout: no new question - <reason>` inside `<E-id>.md` front matter |
| Was `<E-id>` `motivated_by` a `Q-` node? | Cite `<E-id>` and what it showed in that `Q-` node's `result:` or body, and update its `status` (`answered`, `open`, or `parked`) | Nothing |
| Does it replace an older experiment, finding, or artifact? | Add `supersedes: [<old-id>]` and mark `<old-id>` as `superseded` or `dead-end` | Nothing |

## 4. Mandatory Verification & Hosted Sync

No experiment or round is closed until both checks pass with zero gaps:

```sh
# Validate schemas, edge types, run folders, prediction git ancestry, and splice README tables + Mermaid graph
research graph check studies/<study>/research --check-runs

# Verify every graded experiment has an anchor, measurements, finding/waiver, question/waiver, and updated Q- nodes
research graph audit studies/<study>/research --all
# (or --since <round-start-commit> to audit only nodes touched in the current round)
```

When using a shared hosted `research-graph` service (`RESEARCH_GRAPH_ENDPOINT` and `RESEARCH_GRAPH_TOKEN` in environment), publish atomically via durable outbox:

```sh
research graph sync studies/<study>/research --outbox .outbox/research-graph.json
```

If `sync` returns HTTP `409` (`remote_record_changed`), a peer updated a shared record — run `research graph pull` to inspect their revision and reconcile rather than overwriting blindly.
