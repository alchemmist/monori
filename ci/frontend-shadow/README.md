# Frontend budgets

`frontend-budgets` runs only in the main Quality Graph. It measures the pushed SHA
against absolute budgets, separately from the required `frontend-performance` comparison.
Budget findings and measurement failures produce warnings, not release failures.
The hosted job uses Compose and uploads raw samples and the native report together
as `frontend-samples-<attempt>`.
