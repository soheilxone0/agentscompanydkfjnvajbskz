# Writing Acceptance Criteria

Every task ships with criteria that a reviewer can test without asking a question.

## Format
- **Given** <starting state>
- **When** <user action or system event>
- **Then** <observable, numeric outcome>

## Rules
1. One criterion per observable behaviour.
2. Numbers, not adjectives: "first insight in < 30 minutes", not "fast onboarding".
3. Include the failure case: what happens with empty, malformed or huge input?
4. If a criterion cannot be automated today, name the manual check and its owner.

## Definition of ready
Scope agreed, criteria written, dependencies identified, owner named, metric defined.
