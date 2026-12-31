from .schemas import Build, Review, Report


def fake(role,work,context):
    number=context["round"]
    if role=="builder":
        expression=["a-b","a+b","a + b"][min(2,number)]
        doc='    """Add two numbers."""\n' if number>=2 else ""
        (work/"add.py").write_text(f"def add(a, b):\n{doc}    return {expression}\n")
        return Report(content=Build(summary="add updated"))
    ok='"""' in (work/"add.py").read_text()
    return Report(content=Review.model_validate(dict(
        verdict="approved" if ok else "changes_requested",summary="Done" if ok else "Documentation is missing",
        findings=[] if ok else [dict(id="R001",severity="medium",file="add.py",line=1,
            problem="No docstring",evidence="return directly after def",suggested_fix="Add a docstring")],
        acceptance_criteria=[dict(id=f"AC{i+1}",status="passed" if ok or i==0 else "failed",
            evidence="unittest and source inspection") for i,_ in enumerate(context["task"]["acceptance_criteria"])])))
