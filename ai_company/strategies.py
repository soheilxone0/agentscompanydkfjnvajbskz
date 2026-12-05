"""Founder-visible, bounded working practices available to agent reflection.

Model-generated text is never used as a new system instruction by this module.
Selecting a practice is not evidence that an agent's work actually improved.
"""

STRATEGIES = {
    "separate_evidence": "Separate cited evidence from assumptions and say when a source is missing.",
    "verify_calculations": "Show the inputs and arithmetic for material numerical claims and check their consistency.",
    "address_feedback": "Address the specific feedback from a colleague and identify any remaining disagreement.",
    "state_acceptance": "State measurable acceptance criteria and check the work against them before reporting completion.",
    "record_uncertainty": "Make uncertainty, missing information and the next verification step explicit.",
    "name_owner": "Name an owner and a concrete next step for unresolved work.",
    "check_revision": "Compare a proposed revision with the previous version and describe what actually changed.",
    "flag_risks": "Identify material risks and request the founder's approval where the rules require it.",
}

# A small set can be replaced or removed as new evidence arrives; it is not an
# ever-growing collection of generated instructions.
MAX_ACTIVE_STRATEGIES = 4
