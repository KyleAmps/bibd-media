# Decisions

Record intentional deviations from `.github/copilot-instructions.md` here.
Later user instructions take precedence; document their effect before or with
the implementation change.

| Date | Decision | Rationale / impact |
|---|---|---|
| 2026-12-19 | Bootstrap in a dedicated `bibd-media` directory, preserving the existing workspace files outside the project. | Avoids accidentally including unrelated existing scripts in the new public repository. |
| 2026-12-19 | Start with a Python-standard-library CLI and validator before selecting a CLI framework. | Keeps the first runnable slice small; no framework dependency is needed for parameter and block validation. |
