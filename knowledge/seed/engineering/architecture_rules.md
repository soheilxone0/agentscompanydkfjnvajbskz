# Architecture Rules

1. **One interface per external dependency.** Models (Ollama / vLLM / hosted APIs), vector
   stores and transports must be swappable behind an interface, with metering attached.
2. **Budgets live in the engine, not in prompts.** Turn, time and token limits are enforced
   in code before every model call; a prompt cannot be trusted to stop a loop.
3. **Event-sourced truth.** Every action is an event with project, agent, intent and cost.
   Projections (dashboards, reports) are derived and rebuildable.
4. **Least privilege for agents.** Sensitive actions (publish / spend / delete / legal) require a
   recorded founder approval checked at the API boundary.
5. **Observability first.** If a behaviour cannot be reconstructed from the event log, it is not
   shippable.
6. **Fail loudly, degrade safely.** A missing API key must produce an offline deterministic mode,
   not a crash.
