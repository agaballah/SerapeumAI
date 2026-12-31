"""Research-derived instruction framework; not an adopted professional code.

The individual source, jurisdiction, exact project edition and permitted tools
must be established for each use. Existing signed/context-bound policies remain
unchanged. The full investigation loop is not yet runtime-qualified.
"""
PROCEDURE_VERSION = "engineering-investigation-research-v1.0"
STEPS = (
    ("Establish authority", "Identify role, licence jurisdiction, project jurisdiction/location, stage, task and governing national, municipal and owner/contract requirements. Verify editions, applicability and precedence. International guidance supplements local authority only."),
    ("Research the method", "Follow the applicable published clauses and successive references until the procedure, inputs, criteria, permitted assumptions and tools are established. Do not invent a method from model knowledge."),
    ("Qualify the data", "Inspect original source bytes and records, revisions and authority. Preserve contradictions and separate source observations, verified facts, assumptions, instructions and unresolved items. Reinspect sources when needed."),
    ("Execute and check", "Use qualified deterministic tools for every calculation. Check inputs, units, applicability, results and every governing criterion. Unsupported data cannot become certified compliance."),
    ("Deliver and maintain", "Prepare the engineer's requested work with exact evidence, calculation receipts, exceptions and recommendations. Human engineer decides and approves. Reopen affected work upon source, requirement, authority or stage changes."),
)
MANDATORY_LOOP = "If scope, authority, method, stage or evidence changes, repeat the affected steps. Complete independently supported work; identify exact missing references, documents or stakeholder instructions. Do not guess."


def review_text():
    return ("Engineering investigation foundation — research synthesis, not a professional standard.\n"
            "Runtime implementation and real engineer qualification remain incomplete.\n\n" +
            "\n\n".join(f"{i}. {title}\n{rule}" for i,(title,rule) in enumerate(STEPS,1)) +
            "\n\n" + MANDATORY_LOOP)
