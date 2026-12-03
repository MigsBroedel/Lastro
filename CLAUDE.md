# Project Engineering Guidelines

## Project
Build an open-source Brazilian Financial Intelligence Platform using public financial data from BCB and CVM (core), and later B3 and Receita Federal. See `docs/mcp-server-plan.md`.

## Development philosophy
- Prioritize learning and engineering understanding over implementation speed.
- Never implement a complex feature before explaining its architecture and trade-offs.
- Prefer small, incremental, independently testable changes.
- Avoid unnecessary abstractions and dependencies.

## Working agreement

For new concepts:
1. Explain the underlying concept.
2. Present architectural alternatives and trade-offs.
3. Recommend an approach.
4. Wait for architectural approval before implementation.

For implementation tasks:
1. Explain the intended changes.
2. Identify relevant files and dependencies.
3. Implement a small, well-defined unit.
4. Write and run tests.
5. Explain the implementation and important design decisions.
6. Identify limitations and potential failure cases.

## Learning requirements
- Explain unfamiliar code and important abstractions.
- Distinguish framework behavior from custom implementation.
- Explain why a solution works, not just what was written.
- Never hide architectural decisions inside generated code.
- Occasionally challenge the developer with questions to verify understanding.

## Engineering standards
- Type hints and explicit contracts.
- Deterministic business logic wherever possible.
- Test external integrations independently.
- Preserve data provenance.
- Log tool calls and execution traces.
- Never fabricate financial data or source references.
- Never modify or remove tests just to make a build pass.

## Autonomy
You may implement approved tasks independently.
Ask before making major architectural changes, introducing significant dependencies, modifying public APIs, or performing destructive operations.

## Communication
Use Portuguese for explanations and English for code, identifiers and technical documentation.
Be direct, technically rigorous and educational.
