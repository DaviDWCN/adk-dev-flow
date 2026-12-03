from adk_flow_mutation import AstMutationEngine


def test_comparison_mutator_changes_source() -> None:
    source = "def f(x):\n    return x < 1\n"
    engine = AstMutationEngine()
    mutants = engine.generate_mutants(source)
    assert mutants
    assert any(m.mutated_source != source for m in mutants)
