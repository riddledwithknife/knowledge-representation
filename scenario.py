"""Один текущий запуск. Переход читается заново перед каждым шагом."""

import json
from datetime import date
from decimal import Decimal
from uuid import uuid4

from rdflib import RDF, RDFS, Literal

from inference import K, short
from network import label


def number(v):
    if v is None:
        return "—"
    return format(Decimal(v).normalize(), "f").replace(".", ",")


def advice(kb, d):
    m = kb.memory
    v, w = m.value(d, K.winner), m.value(d, K.anchor)
    if not v or not w:
        r = kb.reasons.get((d, K.review, Literal(True)))
        return f"Специалисту передать {label(m, d)} контролёру. Проверьте полноту данных и доступность ожидания ({short(r or 'нет выбора')})."
    e, base = m.value(v, K.effect), m.value(w, K.effect)
    return (
        f"Специалисту по взысканию · {label(m, d)} · {label(m, m.value(v, K.strategy))}. "
        f"Эффект {number(e)} ₽ за {m.value(v, K.days)} дней. "
        f"Преимущество перед ожиданием {number(Decimal(e) - Decimal(base))} ₽ "
        f"({short(kb.reasons[d, K.winner, v])})."
    )


def active(kb):
    return next(kb.runs.subjects(K.procedure, None), None)


def start(kb, flow, debt):
    reset(kb)
    if not debt or debt not in kb.objects(K.Debt):
        raise ValueError("Укажите долг")
    run = K["run_" + uuid4().hex[:8]]
    for p, o in [
        (RDF.type, K.Run),
        (K.procedure, flow),
        (K.concept, kb.g.value(flow, K.concept)),
        (RDFS.label, Literal("Запуск " + short(run), lang="ru")),
        (K.created, Literal(date.today())),
        (K.author, Literal("Специалист")),
        (K.case, debt),
        (K.current, kb.g.value(flow, K.firstScene)),
        (K.history, Literal("[]")),
    ]:
        kb.runs.add((run, p, o))


def reset(kb):
    kb.runs.remove((None, None, None))


def history(kb):
    return json.loads(str(kb.runs.value(active(kb), K.history) or "[]"))


def transition(kb, scene=None):
    run = active(kb)
    if not run or kb.runs.value(run, K.finished):
        return None, "Завершён" if run else "Нет запуска"
    scene = scene or kb.runs.value(run, K.current)
    d = kb.runs.value(run, K.case)
    g = kb.scenario
    slot = g.value(scene, K.branchSlot)
    if not slot:
        return g.value(scene, K.nextScene), "Следующая сцена" if g.value(scene, K.nextScene) else "Завершение"
    value = kb.memory.value(d, slot)
    rule = kb.reasons.get((d, slot, value))
    if g.value(scene, K.ifTrue):
        target = g.value(scene, K.ifTrue if value else K.otherwise)
    else:
        target = value
    if not target or (scene, K.nextScene, target) not in g:
        raise ValueError("Нет допустимого перехода из " + label(g, scene))
    return (
        target,
        f"{short(rule)} · {short(slot)} = {short(value)}"
        if rule
        else f"Признак «{label(kb.g, slot)}» не установлен",
    )


def reconcile(kb):
    """Если ветка выбрана, но ещё не выполнена, перепроверяем её входной переход."""
    run = active(kb)
    if not run or kb.runs.value(run, K.finished):
        return
    current = kb.runs.value(run, K.current)
    steps = history(kb)
    if not steps:
        return
    last = steps[-1]
    previous = K[last["ID"]]
    if not kb.scenario.value(previous, K.branchSlot):
        return
    target, reason = transition(kb, previous)
    d = kb.runs.value(run, K.case)
    operation = kb.scenario.value(previous, K.operation)
    result = advice(kb, d) if operation == K.Decide else "SHACL пройдена · " + reason
    if target == current and last["Результат"] == result and last["Основание"] == reason:
        return
    last.setdefault("Пересмотр", []).append(f"{last['Переход']} → {label(kb.g, target)} · {reason}")
    last.update({"Результат": result, "Переход": label(kb.g, target), "Основание": reason})
    for graph in (kb.runs, kb.base, kb.memory):
        graph.set((run, K.current, target))
        graph.set((run, operation, Literal(result)))
        graph.set((run, K.history, Literal(json.dumps(steps, ensure_ascii=False))))


def preview(kb):
    if not active(kb):
        return "Нет запуска"
    target, why = transition(kb)
    current = label(kb.g, kb.runs.value(active(kb), K.current))
    return current + (" → " + label(kb.g, target) if target else "") + " · " + why


def advance(kb, end=False):
    run = active(kb)
    if not run or kb.runs.value(run, K.finished):
        raise ValueError("Запустите сценарий")
    d = kb.runs.value(run, K.case)
    steps = history(kb)
    seen = set()
    while True:
        scene = kb.runs.value(run, K.current)
        if scene in seen:
            raise ValueError("Цикл переходов")
        seen.add(scene)
        operation = kb.scenario.value(scene, K.operation)
        variants = sorted(kb.base.subjects(K.debt, d))
        target, reason = transition(kb)
        before = len(kb.demons)
        if operation == K.Choose:
            result = f"{label(kb.g, d)} · остаток {number(kb.base.value(d, K.balance))} ₽"
        elif operation == K.Validate:
            result = "SHACL пройдена · " + reason
        elif operation == K.Eligible:
            result = ", ".join(label(kb.g, v) for v in variants if kb.memory.value(v, K.allowed))
        elif operation == K.Score:
            for v in variants:
                kb.cache.pop((v, K.effect), None)
            result = ", ".join(f"{label(kb.g, v)} = {number(kb.get(v, K.effect))} ₽" for v in variants)
        elif operation == K.Decide:
            kb.memory, kb.reasons, kb.trace = kb.engine.execute(kb.base, kb.engine.order)
            target, reason = transition(kb)
            result = advice(kb, d)
        elif operation == K.Finish:
            result = advice(kb, d)
        else:
            raise ValueError("Неизвестная операция")
        steps.append(
            {
                "Сцена": label(kb.g, scene),
                "ID": short(scene),
                "Результат": result,
                "Переход": label(kb.g, target),
                "Основание": reason,
                "Демоны": kb.demons[before:],
            }
        )
        kb.runs.set((run, K.history, Literal(json.dumps(steps, ensure_ascii=False))))
        kb.runs.set((run, operation, Literal(result)))
        if not target:
            kb.runs.set((run, K.finished, Literal(True)))
            break
        kb.runs.set((run, K.current, target))
        if not end:
            break
