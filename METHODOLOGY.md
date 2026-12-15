# Reproduction Methodology (`METHODOLOGY.md`)

Standing methodology for reproducing published papers before building on them. Every rule below separates what was **actually verified** from what was **assumed, sampled, or deferred**.

---

## 1. Do Not Confuse Reproducing Research With Doing Research

- **Scope of a reproduction:** Recover only the datasets, splits, models, and metrics the original paper reports. Any deviation from the paper's stated procedure or any unrequested follow-on analysis counts as a scope failure, not an extension.
- **Pause to write the paper:** Once the reproducible scope is complete, stop launching experiments and write the reproduction report.
- **Open Questions hold follow-on ideas:** New controls, domain-transfer tests, ablations, or architectural improvements belong strictly in the paper's *Limitations and Open Questions* section (and as open `Q-` nodes in the research graph) until explicitly chosen as separate research.

## 2. Separate Checkpoint Audits From Training Reproductions

- **Checkpoint audit:** Evaluating an author's released weights verifies inference code, preprocessing, and scoring. It does **not** verify that training from scratch on the released dataset reproduces the published model.
- **Training reproduction:** Re-running the authors' training procedure from the stated initialization (e.g., random weights or pinned pretrained backbone) on the released training split under the exact shipped optimizer, schedule, and augmentations.
- Never present a checkpoint audit as a full training reproduction, and do not draft the final reproduction paper before the intended reproduction runs are complete.

## 3. Never Substitute or Patch Together Missing Data

- If primary inputs are unavailable (e.g., *"Data will be made available on request"*, missing occurrence lists, or gated external credentials such as Google Earth Engine), **request the data from the authors, document the exact boundary, and park the study cleanly** in the research graph (`status: parked`).
- Do not silently substitute a fresh scrape or patch together partial splits to mimic the full benchmark.

## 4. Never Call a Sampled or Partial Run a Full Benchmark

- If you run a fast sample (e.g., 2,000 images per split) or a single-region / single-seed check, label it explicitly as a **sampled check** or **single-seed slice** — never as the full published split.
- Always record exact sample sizes, random seeds, and live link-rot / unavailable-file counts alongside every reported metric.

## 5. Read the Shipped Code, Not Just the Paper Text

- Papers routinely omit or misstate consequential implementation details (weight decay values, RandAugment policies, NMS IoU thresholds, resize/channel-order edits, cached anchor grids, or hidden top-level imports).
- Audit the pinned upstream code commit before writing a training or evaluation script, and record every text-vs-code discrepancy in the research graph and Setup section.

## 6. Distinguish Technical Smoke Tests From Researcher Handoffs

- When onboarding a collaborator or field scientist (e.g., AMC), verifying that an engineer can submit a job proves only a **technical smoke test**.
- A **researcher handoff** is complete only when the researcher runs the workflow from their own account, without shared credentials or admin privileges, and can reopen the saved result after compute shuts down.

## 7. Record Every Step in the Research Graph

- Use the research graph (`Q-`, `E-`, `F-`, `A-` nodes + `measurements/*.tsv`) at every stage: audit existing nodes first, commit preregistrations (`prediction:`) before running, record negative/parked states honestly, and sync to the hosted `research-graph` instance.

## 8. Write Abstracts for Humans Who Were Not in the Room

- An abstract is one plain-English paragraph (~120–200 words) covering five moves: (1) what was done, (2) why it matters, (3) how it was tested conceptually, (4) the dataset/sample/design, and (5) the main finding with its scope and main limitation.
- **Keep lab-notebook clutter out of the abstract:** Commit hashes, CSV/checkpoint filenames, internal run IDs, and code transform strings belong in Setup, never in the abstract.

## 9. Audit Data First and Never Conflate Clumsy Retrieval With Permanent Loss

- **Audit the dataset before exploring modeling techniques:** Verify label bijection, split isolation, class balance, validation coverage, native image resolution/crop fidelity, and per-host retrieval errors before running model ablations.
- **Treat permanent loss as an unestablished hypothesis:** A failed HTTP fetch (`429`, `403`, `410`, `404`, `URLError`) proves only that one retriever failed at one point in time. Before accepting any missing observation as unrecoverable, dig into the host and status code: apply polite per-domain rate limiting (`<= 2 req/s`, `Retry-After` backoff), check authoritative upstream registries (e.g., GBIF `coreid`, iDigBio `mediarecords`), test deterministic host/CDN migrations (even when the upstream registry still lists the stale URL), and check web archives (Wayback Machine).
- **Never extrapolate from small probes and never conflate image identity:** Preserve the original retrieval ledger unchanged, commit predictions by failure category before running recovery, measure on the full missing population, and explicitly separate: (1) original URL recovered, (2) original image verified via alternative URL (matching filename/path + native dimensions), (3) a different image on the same observation, (4) same observation with uncertain image identity, and (5) unresolved.
