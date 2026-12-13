# M13 · Evaluation Engine

The spine of the platform: everything else produces or consumes its output.

Given an answer, produce a score a human rater would agree with, and prove it by quoting the exact words that earned it. A confidently fabricated "7.5/10" is worse than no score, because it teaches students the wrong things and no placement cell will rely on it.

| | |
|---|---|
| Ports | API 8113 · web 5213 ([PORTS.txt](PORTS.txt)) |
| Spec | [plan_in_depth/M13_Evaluation_Engine.md](plan_in_depth/M13_Evaluation_Engine.md) (Revision 2) |
| Review | [plan_in_depth/M13_REVIEW.md](plan_in_depth/M13_REVIEW.md) |
| Contracts | [CONTRACTS.md](CONTRACTS.md): read this before wiring a sibling module |
| Frontend | [Frontend/README.md](Frontend/README.md) |

## Run

```bat
start_eval.bat
cd Backend && python -m pytest
```

No API key is needed to run the tests or the server. Scoring is the one feature that switches off without a key, and `/v1/deps` says so rather than fabricating a number.

## Built

Milestones M0 to M5 and M9, plus the API surface for M6 and M10. The module is complete with respect to its contracts with other modules.

| Milestone | What landed |
|---|---|
| M0 Contracts | `ai_core` evidence and version types, `concept_bearing`, typed `AppliesWhen`, hint-penalty table, `/health`, `/v1/deps`, live M5 question packages with a fixture bank behind them |
| M1 Rubrics | Typed schema, YAML loader, `dsa_verbal` with behavioural anchors at every level |
| M2 Blind projection | `EvaluatorView` and `PairwiseView`, with the architectural leak test (AC-13.2) |
| M3 One evaluator | Enum-constrained structured output, span verification and repair, artifact checksum, injection neutralisation (AC-13.16) |
| M4 Ensemble | N independent members with decorrelation, median aggregation, `spread_levels`, frontier adjudicator. A homogeneous config is rejected |
| M5 Emit | Key-point coverage, M04 observations, M02 coverage ledger, M19 ledger entries, outbox with retract-on-rescore |
| M9 Calibration | Isotonic fit, QWK, Krippendorff alpha, ECE, length-bias beta, and the display gate |
| M10 UI | Evidence drawer, key-point checklist, dispute dialog on `:5213`, and a screen for every endpoint |

134 tests and 25 release gates pass, ruff and `tsc` are clean, and no test opens a socket.

## Not built

- **Rater workbench.** AC-13.15 (de-identification before a peer rater sees a transcript) isn't built, so the queue returns ids and the screen says why.
- **Fact-check (FR-13.10) and pairwise Bradley-Terry (FR-13.11)** are P1 and deferred.
- **No calibration is fitted**, so `display_numeric` is false everywhere and `composite` is `None`. The module produces evidence-verified judgements but refuses to show them as a number. This waits on the annotation study (ethics clearance, then about 2,400 human ratings).

## Design decisions worth knowing

- **Repair overwrites the quote from the artifact**, so a model's paraphrase never reaches the "What you said" field. `evidence.py`.
- **Injection is neutralised in place, never stripped**, padded to equal length so later offsets stay valid.
- **Blindness is enforced by a graph walk**, not by the prompt. `leaks_identity()` in `projection.py` makes AC-13.2 exact.
- **`raw_score` is an `enum`**, because structured outputs drop `minimum` and `maximum`. `artifact_id` is enumerated too, so a hallucinated id can't be returned.
- **The ensemble needs a decorrelator.** `claude-sonnet-5` and `claude-opus-5` reject `temperature`, `top_p` and `top_k`, so identical calls are one sample twice. `dimension_order_seed` is the lever.

## Conventions

- A rubric that breaks a section 6.1 rule fails to load, with a sentence naming the problem.
- Bands never come from a model. Every regression case records a `band_source`, and a gate checks it.
- `model_confidence` is never rendered. Students see `agreement`, and a single-evaluator run is never "high".
- No test opens a socket. `StubLLM` has a deliberately dishonest mode to test the evidence gate.

## Layout

```
Backend/backend_M13_Evaluation_Engine/
  contracts.py    shapes four other modules read
  rubrics.py      loader; every rule fails at load
  rubrics/*.yaml  the anchors (the highest-leverage authoring work)
  projection.py   EvaluatorView, PairwiseView, the AC-13.2 walk
  evidence.py     freeze, verify, repair, neutralise
  schemas.py      structured-output contract
  evaluator.py    one evaluator with reject-and-retry
  service.py      freeze, project, score, credit, compose
  ensemble.py     N members, median, spread, adjudication
  coverage.py     key-point coverage
  emit.py         what M04, M02 and M19 receive (start here to wire a sibling)
  calibration.py  isotonic, QWK, alpha, ECE, display gate
  store.py        persistence, outbox, supersede-and-retract
  adapters.py     M5 and M12 seam
  llm.py          provider, tiers, cost
  fixtures/       M5 stand-in and regression seed
Frontend/frontend_M13_Evaluation_Engine/src/
  components/Transcript.tsx   offsets become highlights
  components/Judgement.tsx    the only place that decides a number may be shown
  api.ts                      one hook per endpoint
```

## Next

1. File the ethics annexe and open rater recruitment. This gates every displayed number in the product.
2. Decide the concept-bearing dimension per round type before authoring more rubrics, and settle scaffold stratification before annotation starts.
