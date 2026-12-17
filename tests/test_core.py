import itertools
from decimal import Decimal

import pytest
from rdflib import OWL, RDF, RDFS, Literal

from inference import PREFIX, Engine, K, compile_rule, put_rule
from model import commit, decimal, load, versions
from network import diagnostics, discrepancies, edges, properties, search
from scenario import advance, history, start


@pytest.fixture
def kb(tmp_path):
    return load(tmp_path)


def test_demo(kb):
    n = kb.network
    assert len(set(n.subjects(RDF.type, K.Concept))) >= 40
    assert len(edges(n)) >= 60 and len({p for s, p, o in edges(n)}) >= 8
    assert len(set(n.subjects(RDFS.comment, None))) >= 30
    assert diagnostics(n) == ([], [])
    assert not list(discrepancies(kb.g))
    assert len(set(kb.frames.subjects(RDF.type, OWL.Class))) >= 12
    assert len(kb.objects(K.Scene)) >= 5
    assert len(set(kb.frames.subjects(K.created, None)) - set(kb.frames.subjects(RDF.type, OWL.Class))) >= 15
    assert len(kb.engine.rules) >= 20
    assert all((s, K.source, None) in kb.rules for s in kb.engine.rules)
    assert ("имеет свойство", "Остаток", "Долг") in list(properties(n, K.nD01))
    assert (K.nV1Sms, K.result, K.nEffect) in n
    assert (K.nV1Sms, K.assesses, K.nD01) in n
    assert (K.nV1Sms, K.applies, K.nSms) in n
    assert (K.V1Sms, K.linkresult, K.Effect) in kb.derived
    assert (K.D01, RDF.type, K.Record) in kb.derived
    assert (K.D01, RDF.type, K.Record) not in kb.frames
    assert kb.origins[K.D01, K.currency] == K.Record
    assert kb.origins[K.V1Call, K.days] == K.Variant
    assert kb.origins[K.V1Call, K.p] == K.V1Call
    assert kb.origins[K.Overdue, K.budget] == K.Debt


def test_search_and_queries(kb):
    n = kb.network
    for a, b in [(K.nAgent, K.nGoal), (K.nD01, K.nCost), (K.nReviewer, K.nSms)]:
        results = [search(n, a, b, depth) for depth in (False, True)]
        assert len(results[0][1]) <= len(results[1][1])
        for order, path in results:
            assert len(order) == len(set(order))
            assert order[-1] == path[-1] == b and path[0] == a
            assert all((u, None, v) in n or (v, None, u) in n for u, v in itertools.pairwise(path))
    assert search(n, K.nGoal, K.nAgent, False, False) == ([K.nGoal], [])
    assert (K.nAgent, K.nAdvise) in list(
        n.query(PREFIX + "SELECT ?r ?p WHERE {?r :performs ?p . ?p :creates :nDecision}")
    )
    assert len(list(kb.memory.query(PREFIX + "SELECT ?v WHERE {?v :debt :D01 ; :effect ?e}"))) == 3


@pytest.mark.parametrize(
    "s,p,o,reason",
    [
        (K.V1Call, K.p, "1.2", "максимум 1"),
        (K.V1Call, K.p, "-0.01", "минимум 0"),
        (K.V1Call, K.amount, "50001", "превышает остаток"),
        (K.D01, K.balance, "1", "превышает остаток"),
        (K.V1Call, K.cost, "-1", "минимум"),
        (K.D01, K.budget, "-1", "минимум"),
        (K.V1Call, K.amount, "-1", "минимум"),
        (K.V1Call, K.cost, None, "обязательный слот"),
        (K.V1Call, K.strategy, K.D01, "неверного класса"),
    ],
)
def test_shacl(tmp_path, kb, s, p, o, reason):
    with pytest.raises(ValueError, match=reason):
        commit(tmp_path, kb, "invalid", lambda b: b.edit(s, {p: decimal(o) if type(o) is str else o}))
    assert not versions(tmp_path)
    assert kb.memory.value(K.D01, K.winner) == K.V1Call


def test_network_errors(kb, tmp_path):
    for args, reason in [
        ((K.nRecord, K.isa, K.nDebt), "Цикл"),
        ((K.nDebt, K.performs, K.nCompare), "группы"),
        ((K.nRetail, K.isa, K.nOverdue), "уже есть"),
    ]:
        with pytest.raises(ValueError, match=reason):
            commit(tmp_path, kb, "invalid", lambda x, args=args: x.connect(*args))
    with pytest.raises(ValueError, match="повторное"):
        commit(tmp_path, kb, "invalid", lambda x: x.concept(K.New, "Долг", K.Info))
    k = commit(tmp_path, kb, "isolated", lambda x: x.concept(K.New, "Новый", K.Info))
    assert k.warnings


def test_rules_reject_cycles_and_bad_queries(kb):
    with pytest.raises(ValueError, match="Цикл"):
        put_rule(
            kb.rules, K.R23, "цикл", K.nCap, K.Flow, 12, "?d :winner ?v", "?d :valid true", "?d :review true"
        )
        Engine(kb.g)
    for condition in ["?d :budget ?b . FILTER(?b >> )", "SERVICE <x> { ?d :p ?v }", "?d :budget"]:
        with pytest.raises(ValueError):
            compile_rule("?d :balance ?a", condition, "?d :notice true")


def test_demo_conflict_and_priority(kb, tmp_path):
    assert [Decimal(kb.get(v, K.effect)) for v in (K.V1Wait, K.V1Sms, K.V1Call)] == [1000, 1995, 2800]
    assert kb.memory.value(K.D02, K.winner) == K.V2Wait
    assert kb.reasons[K.D01, K.winner, K.V1Call] == K.R20
    assert "R20" in next(row for row in kb.trace[:-1] if row["правило"] == "R19")["конфликты"][0]
    new = commit(tmp_path, kb, "приоритет", lambda b: b.rules.set((K.R19, K.priority, Literal(11))))
    assert new.reasons[K.D01, K.winner, K.V1Wait] == K.R19
    assert new.memory.value(K.D01, K.route) == K.Observe
    assert not (K.D01, K.winner, K.V1Call) in new.derived


def test_budget_channel_tie_and_id(kb, tmp_path):
    def edit(item, values):
        nonlocal kb
        kb = commit(tmp_path, kb, "значение", lambda x: x.edit(item, values))
        assert kb.memory.value(K.D02, K.winner) == K.V2Wait
        return kb.memory.value(K.D01, K.winner)

    assert edit(K.D01, {K.budget: decimal("5")}) == K.V1Sms
    assert edit(K.V1Sms, {K.available: Literal(False)}) == K.V1Wait
    assert edit(K.V1Sms, {K.available: Literal(True), K.p: decimal("0.1005")}) == K.V1Wait
    assert edit(K.D01, {K.budget: decimal(200)}) == K.V1Call
    assert edit(K.V1Sms, {K.p: decimal("0.2805")}) == K.V1Sms
    assert edit(K.V1Sms, {K.p: decimal("0.30"), K.cost: decimal("200")}) == K.V1Call
    assert edit(K.V1Call, {K.p: decimal("0")}) == K.V1Sms
    assert edit(K.V1Sms, {K.p: decimal("0")}) == K.V1Wait
    assert edit(K.V1Wait, {K.available: Literal(False)}) is None
    assert load(tmp_path).memory.value(K.D01, K.route) == K.Manual


def test_lazy_and_unknown(kb, tmp_path):
    kb.cache.clear()
    kb.demons.clear()
    assert kb.get(K.V1Sms, K.effect) == kb.get(K.V1Sms, K.effect)
    assert len(kb.demons) == 1
    k = commit(tmp_path, kb, "нет p", lambda x: x.edit(K.V1Sms, {K.p: None}))
    assert k.get(K.V1Sms, K.effect) is None
    assert not k.memory.value(K.D01, K.winner)
    assert "IF-NEEDED" not in str([s for s in k.demons if "V1Sms" in s])
    proof, questions = k.engine.backward(k.base, (K.D01, K.winner, K.V1Call))
    assert questions == [(K.V1Sms, K.p)] and proof["результат"] == "Нужны данные"
    proof, questions = k.engine.backward(k.base, (K.D02, K.winner, K.V2Wait))
    assert not questions and proof["результат"] == "Подтверждена"
    assert not any("V1Sms" in t for t in str(proof).split())

    def invalid_handler(x):
        x.frames.set((K.p, K.onAdded, Literal("exec")))
        x.edit(K.V1Sms, {K.p: decimal(".3")})

    with pytest.raises(ValueError, match="не разрешена"):
        commit(tmp_path, k, "процедура", invalid_handler)


@pytest.mark.parametrize("debt,target", [(K.D01, "Voice"), (K.D02, "Observe")])
def test_run(kb, tmp_path, debt, target):
    k = commit(tmp_path, kb, "пуск", lambda x: start(x, K.Flow, debt))
    k = commit(tmp_path, k, "шаги", lambda x: advance(x, True))
    assert history(k)[-1]["ID"] == target
    assert "IF-NEEDED" in str(history(k)[3])
    assert history(load(tmp_path)) == history(k)


def test_new_parent_updates_instances(kb, tmp_path):
    k = commit(
        tmp_path, kb, "новый долг", lambda x: x.create(K.D03, "Д-03", K.Overdue, {K.balance: decimal(10000)})
    )
    assert k.origins[K.D03, K.budget] == K.Debt and Decimal(k.base.value(K.D03, K.budget)) == 500
    k = commit(
        tmp_path,
        k,
        "подкласс",
        lambda x: x.create(K.Tier, "Малый долг", K.Debt, {K.budget: decimal(40)}, True, children=[K.Overdue]),
    )
    assert k.origins[K.D03, K.budget] == K.Tier and Decimal(k.base.value(K.D03, K.budget)) == 40
    assert k.memory.value(K.D03, K.route) == K.Manual
    with pytest.raises(ValueError, match="SHACL"):
        commit(
            tmp_path,
            k,
            "некорректное значение",
            lambda x: x.create(K.Neg, "Ошибочный", K.Debt, {K.budget: decimal(-1)}, True),
        )
    assert load(tmp_path).origins[K.D03, K.budget] == K.Tier


def test_persistence_and_snapshot_guard(kb, tmp_path):
    k = commit(tmp_path, kb, "изменение", lambda x: x.edit(K.D01, {K.budget: decimal(10)}))
    with pytest.raises(ValueError, match="вкладке"):
        commit(tmp_path, kb, "вторая вкладка", lambda x: x.edit(K.D01, {K.budget: decimal(20)}))
    assert set(k.memory) == set(load(tmp_path).memory)
    assert not (k.frames.value(K.V1Sms, K.effect) or k.frames.value(K.D01, K.winner))


def test_proof_is_independent_of_forward_results(kb, monkeypatch):
    def no_forward(*args):
        pytest.fail("Обратный вывод вызвал прямой")

    monkeypatch.setattr(kb.engine, "execute", no_forward)
    for d in kb.objects(K.Debt):
        for v in kb.memory.subjects(K.debt, d):
            proof, questions = kb.engine.backward(kb.base, (d, K.winner, v))
            assert not questions
            assert (proof["результат"] == "Подтверждена") == ((d, K.winner, v) in kb.memory)
            assert all("факт" in t or "пропуск" in t for t in proof["проверка"])
    assert "200.0 <= 20.0" in kb.engine.failure(kb.memory, K.R05, K.V2Call)
    assert "395.000 > 500.000" in kb.engine.failure(kb.memory, K.R14, K.V2Sms)


def test_branch_recheck_after_late_answer(kb, tmp_path):
    k = commit(tmp_path, kb, "пропуск", lambda x: x.edit(K.V1Call, {K.p: None}))
    k = commit(tmp_path, k, "старт", lambda x: start(x, K.Flow, K.D01))
    for _ in range(2):
        k = commit(tmp_path, k, "шаг", advance)
    assert k.runs.value(next(k.runs.subjects(K.procedure, None)), K.current) == K.Manual
    k = commit(tmp_path, k, "ответ", lambda x: x.edit(K.V1Call, {K.p: decimal(".3")}))
    assert k.runs.value(next(k.runs.subjects(K.procedure, None)), K.current) == K.Select
    assert history(k)[-1]["Пересмотр"]
    for _ in range(3):
        k = commit(tmp_path, k, "шаг", advance)
    assert k.runs.value(next(k.runs.subjects(K.procedure, None)), K.current) == K.Voice
    k = commit(tmp_path, k, "уточнение", lambda x: x.edit(K.V1Call, {K.p: decimal(".15")}))
    assert k.runs.value(next(k.runs.subjects(K.procedure, None)), K.current) == K.Message
    assert "995 ₽" in k.runs.value(next(k.runs.subjects(K.procedure, None)), K.Decide)
    k = commit(tmp_path, load(tmp_path), "финиш", advance)
    assert [s["ID"] for s in history(k)] == ["Start", "Verify", "Select", "Calc", "RankStep", "Message"]


def test_bad_links_and_missing_scene_slots(tmp_path, kb):
    with pytest.raises(ValueError, match="соответствующий слот"):
        commit(tmp_path, kb, "вторая стратегия", lambda x: x.connect(K.nV1Sms, K.applies, K.nCall))
    with pytest.raises(ValueError, match="родителем"):
        commit(tmp_path, kb, "класс от экземпляра", lambda x: x.connect(K.nRecord, K.isa, K.nSms))
    with pytest.raises(ValueError, match="SHACL"):
        commit(tmp_path, kb, "нет действия", lambda x: x.scenario.remove((K.Verify, K.activity, None)))
    assert not versions(tmp_path)


def test_network_consistency_and_dictionary(kb):
    kb.network.remove((K.uses, K.inverse, None))
    assert "inverse" in str(diagnostics(kb.network)[0])
    kb.rules.remove((K.R01, K.source, None))
    kb.network.add((K.nV1Call, K.applies, K.nSms))
    problems = list(discrepancies(kb.g))
    assert any("R01" in line for line in problems)
    assert any("применяет" in line for line in problems)


def test_graph_requirements(kb):
    n = kb.network
    relations = {p for s, p, o in edges(n)}
    assert {K.isa, K.individual, K.feature, K.part, K.performs, K.causes, K.before, K.limits} <= relations
    assert {K.Role, K.Info, K.Event, K.Physical, K.Metric, K.Process, K.System, K.Policy} <= set(
        n.objects(None, K.group)
    )
    assert len(kb.chain(K.Retail)) >= 4
    classes = set(kb.frames.subjects(RDF.type, OWL.Class))

    def count(group):
        return sum(n.value(kb.frames.value(c, K.concept), K.group) == group for c in classes)

    assert count(K.Role) >= 2 and count(K.Info) >= 10
    assert {K.Incomplete, K.Complete, K.Over} <= set(kb.objects(K.Situation))
    assert kb.memory.value(K.Incomplete, K.exception)
    for scene in kb.objects(K.Scene):
        assert all(kb.scenario.value(scene, p) for p in (K.requirement, K.activity, K.outcome, K.operation))
        assert kb.scenario.value(scene, K.nextScene) or kb.scenario.value(scene, K.operation) == K.Finish
    assert all(kb.g.value(item, K.author) for item in kb.g.subjects(K.created, None))
