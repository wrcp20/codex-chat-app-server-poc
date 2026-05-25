# ccg_wcv2 — Design Spec

**Date:** 2026-05-24  
**Status:** Approved  
**Skill name:** `ccg_wcv2`  
**Invocation:** `/ccg_wcv2 "task"` or `/oh-my-claudecode:ccg_wcv2 "task"`

---

## 1. Purpose

`ccg_wcv2` is an orchestration skill where Claude (Opus-4.7) acts exclusively as planner, reviewer, and completer, while Codex and Gemini CLI workers execute code tasks in parallel waves. After execution, Claude reviews, validates, and completes each task before the next wave starts.

A built-in benchmark mode evaluates all available models per task type so future runs route each task to the optimal model automatically.

---

## 2. Invocation Modes

```
/ccg_wcv2 "task description"          # normal: uses stored benchmark scores for routing
/ccg_wcv2 --bench "task"              # benchmark a specific task on all models
/ccg_wcv2 --bench-all "task"          # benchmark every task in the plan
/ccg_wcv2 --benchmark-models          # run full benchmark suite (35 evaluations)
```

---

## 3. Architecture

### 3.1 Roles

| Role | Model | Responsibilities |
|------|-------|-----------------|
| Planner + Reviewer | `claude-opus-4-7` | Creates plan, reviews output, validates tests, completes gaps |
| Codex worker | configurable (default: best scored) | Executes backend/algorithm/refactor tasks |
| Gemini worker | configurable (default: best scored) | Executes frontend/docs/large-context tasks |

### 3.2 Available Models

**Codex CLI:**
| Model | Description |
|-------|-------------|
| `gpt-5.5` | Frontier model — complex coding, research, real-world work |
| `gpt-5.4` | Strong model — everyday coding |
| `gpt-5.4-mini` | Small, fast, cost-efficient — simpler tasks |
| `gpt-5.3-codex` | Coding-optimized |
| `gpt-5.2` | Optimized for professional work and long-running agents |

**Gemini CLI:**
| Model | Description |
|-------|-------------|
| `gemini-3.1-pro` | Most capable Gemini model |
| `gemini-3-flash` | Fast, efficient Gemini model |

---

## 4. Execution Flow

### Phase 1 — PLAN (Claude Opus-4.7)

1. Analyze the full task
2. Decompose into subtasks, each scoped to one file or module
3. Identify dependencies between subtasks
4. Classify each subtask by type: `backend_crud`, `refactor`, `algorithm`, `frontend_component`, `documentation`
5. Assign each task to the optimal model using scores from `.omc/ccg_wcv2/benchmarks/model_scores.json` (or default routing if no scores exist)
6. Group into waves: tasks with no dependencies form wave 1, tasks blocked by wave 1 form wave 2, etc.

### Phase 2 — ASSIGN (Interactive)

Claude presents the plan to the user:

```
╔══════════════════════════════════════════════════════╗
║  ccg_wcv2 — Plan de ejecución                        ║
╠══════════════════════════════════════════════════════╣
║  Task: "<user task>"                                 ║
╠══════════════════════════════════════════════════════╣
║  Wave 1 (paralelo)                                   ║
║  ├─ [1] Codex/gpt-5.5       → <task description>    ║
║  └─ [2] Gemini/gemini-3.1   → <task description>    ║
║                                                      ║
║  Wave 2 (requiere wave 1)                            ║
║  ├─ [3] Codex/gpt-5.3-codex → <task description>    ║
║  └─ [4] Gemini/gemini-3.1   → <task description>    ║
╠══════════════════════════════════════════════════════╣
║  [ENTER] Confirmar  [E] Editar  [B] Activar bench   ║
╚══════════════════════════════════════════════════════╝
```

User options:
- **ENTER** — execute as shown
- **E** — reassign any task to a different model
- **B** — flag a task for benchmark mode (sends same task to all 7 models: 5 Codex + 2 Gemini)

### Phase 3 — EXECUTE WAVE (Codex + Gemini in parallel)

For each wave:
1. Claude writes a `task_N_<provider>_prompt.md` with full context for each worker
2. All workers in the wave launch simultaneously as tmux CLI workers (1 Codex + 1 Gemini per wave by default; a wave can have only 1 worker if only one task is ready)
3. Each worker delivers:
   - Code changes in the working directory
   - `task_N_<provider>_report.md` summarizing what was done, decisions made, and known gaps
4. Claude waits for all workers in the wave to complete before proceeding to review

### Phase 4 — REVIEW (Claude Opus-4.7)

For each completed task in the wave, Claude:

1. Reads `task_N_report.md` + all modified files
2. Runs tests/build if they exist (`npm test`, `pytest`, `cargo test`, etc.)
3. Patches missing pieces: edge cases, error handling, types, accessibility
4. Writes `review_wave_N.md` with:
   - Status per task (COMPLETED / COMPLETED with adjustments / FAILED)
   - Test results
   - What Claude added or fixed
   - Internal score per task (0–10)
5. Shows checkpoint to user — user can pause or continue to next wave

### Phase 5 — BENCHMARK (only when --bench flag active)

Same task sent to ALL 7 models (all 5 Codex models + both Gemini models) simultaneously.
Claude scores each output on 5 dimensions and updates `model_scores.json` with a rolling average.

---

## 5. Benchmark System

### 5.1 Benchmark Suite (`--benchmark-models`)

Runs 5 standard tasks across all 7 models = 35 evaluations.

**Standard task types:**
| Type | What it tests |
|------|--------------|
| `backend_crud` | Full CRUD with validation, error handling |
| `refactor` | Refactor legacy code preserving behavior |
| `algorithm` | Logic/algorithm problem with edge cases |
| `frontend_component` | UI component with state and accessibility |
| `documentation` | Generate docs from existing code |

### 5.2 Scoring Dimensions (each 0–10)

| Dimension | Definition |
|-----------|-----------|
| `correctness` | Code compiles and functions as required |
| `completeness` | All requirements addressed |
| `code_quality` | Clean, idiomatic, maintainable |
| `test_pass` | Tests pass if available (0 or 10) |
| `efficiency` | Concise and optimal solution |

**Composite score** = average of all 5 dimensions.

### 5.3 Score Storage

`.omc/ccg_wcv2/benchmarks/model_scores.json`:

```json
{
  "codex": {
    "gpt-5.5":       { "backend_crud": 0, "refactor": 0, "algorithm": 0, "frontend_component": 0, "documentation": 0 },
    "gpt-5.4":       { "backend_crud": 0, "refactor": 0, "algorithm": 0, "frontend_component": 0, "documentation": 0 },
    "gpt-5.4-mini":  { "backend_crud": 0, "refactor": 0, "algorithm": 0, "frontend_component": 0, "documentation": 0 },
    "gpt-5.3-codex": { "backend_crud": 0, "refactor": 0, "algorithm": 0, "frontend_component": 0, "documentation": 0 },
    "gpt-5.2":       { "backend_crud": 0, "refactor": 0, "algorithm": 0, "frontend_component": 0, "documentation": 0 }
  },
  "gemini": {
    "gemini-3.1-pro": { "backend_crud": 0, "refactor": 0, "algorithm": 0, "frontend_component": 0, "documentation": 0 },
    "gemini-3-flash": { "backend_crud": 0, "refactor": 0, "algorithm": 0, "frontend_component": 0, "documentation": 0 }
  },
  "last_benchmarked": null,
  "runs_count": 0
}
```

Scores accumulate across runs (rolling average, not overwrite).

### 5.4 Routing Logic (post-benchmark)

```
task_type = classify(task)
best_codex  = max(codex_models, key=scores[task_type])
best_gemini = max(gemini_models, key=scores[task_type])

if task_type in [backend_crud, refactor, algorithm]:
    primary = best_codex
else:
    primary = best_gemini
```

If no scores exist yet, default routing:
- Codex: `gpt-5.5` for complex, `gpt-5.3-codex` for refactor, `gpt-5.4-mini` for simple
- Gemini: `gemini-3.1-pro` for all tasks until benchmarked

---

## 6. Output File Structure

```
.omc/
  ccg_wcv2/
    runs/
      run_2026-05-24_001/
        plan.md
        wave_1/
          task_1_codex_prompt.md
          task_1_codex_report.md
          task_2_gemini_prompt.md
          task_2_gemini_report.md
          review_wave_1.md
        wave_2/
          task_3_codex_report.md
          task_4_gemini_report.md
          review_wave_2.md
        final_summary.md
    benchmarks/
      model_scores.json
      benchmark_report.md
```

### `review_wave_N.md` format

```markdown
## Wave N Review — <timestamp>

### Task #N (<provider>/<model> → <description>)
- Status: COMPLETADO | COMPLETADO con ajustes | FALLIDO
- Tests: ✅ X/Y pasando | ❌ <error>
- Completado por Claude: <description of additions>
- Score interno: X.X/10

### Checkpoint
Wave N ✅ — Continuar con Wave N+1? [ENTER / N para pausar]
```

### `final_summary.md` format

```markdown
## ccg_wcv2 Run Summary — <timestamp>

### Task: <original task>
### Waves completed: N
### Tasks total: X completed, Y with adjustments, Z failed

### Per-task breakdown
| Task | Worker | Model | Score | Tests | Claude additions |
|------|--------|-------|-------|-------|-----------------|
| #1   | Codex  | gpt-5.5 | 9.2 | ✅ 12/12 | error handling |

### Model performance this run
| Model | Tasks | Avg score |
|-------|-------|-----------|
| gpt-5.5 | 2 | 8.9 |
| gemini-3.1-pro | 2 | 9.0 |
```

---

## 7. Worker Prompt Template

Each worker receives a structured prompt file:

```markdown
## Task #N — <task type>

### Context
<relevant files, architecture summary>

### Your task
<specific implementation requirements>

### Constraints
- Work only in: <file scope>
- Do not modify: <files outside scope>
- Language/framework: <detected stack>

### Deliverable
1. Implement the changes
2. Write task_N_<provider>_report.md with:
   - What you implemented
   - Decisions made and why
   - Known gaps or edge cases you did not cover
   - Files modified
```

---

## 8. Error Handling

| Scenario | Action |
|----------|--------|
| Worker fails or times out | Claude marks task as FAILED in review, attempts completion itself, logs in final_summary.md |
| Tests fail after review | Claude iterates up to 2 more times before marking FAILED |
| Both workers fail same task | Claude implements the task entirely, notes it in final_summary.md |
| Benchmark model unavailable | Skip that model, note in benchmark_report.md |
| No scores file exists | Use default routing, recommend running `--benchmark-models` first |

---

## 9. Configuration (`.omc-config.json`)

```json
{
  "ccg_wcv2": {
    "default_codex_model": "gpt-5.5",
    "default_gemini_model": "gemini-3.1-pro",
    "max_review_iterations": 2,
    "worker_timeout_ms": 300000,
    "checkpoint_between_waves": true,
    "benchmark_task_timeout_ms": 120000
  }
}
```

---

## 10. Skill File Location

`~/.claude/skills/ccg_wcv2/SKILL.md`
