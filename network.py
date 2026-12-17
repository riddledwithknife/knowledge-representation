from collections import deque

from rdflib import OWL, RDF, RDFS, Literal

from inference import K, fact, short


def label(g, s):
    if s is None:
        return "—"
    if isinstance(s, Literal):
        return {"true": "да", "false": "нет"}.get(str(s), str(s))
    return str(g.value(s, RDFS.label) or short(s))


def edges(g):
    return sorted(t for p in g.subjects(RDF.type, K.Relation) for t in g.triples((None, p, None)))


def ancestors(g, item, rel):
    seen = {item}
    while True:
        parents = list(g.objects(item, rel))
        if not parents:
            break
        if len(parents) > 1:
            raise ValueError(f"{label(g, item)} — выберите одного родителя")
        item = parents[0]
        if item in seen:
            raise ValueError("Цикл иерархии у " + label(g, item))
        seen.add(item)
        yield item


def diagnostics(g):
    errors, warnings, linked, labels = [], [], set(), set()
    for relation in sorted(g.subjects(RDF.type, K.Relation)):
        for field in (RDFS.label, K.inverse, K.fromGroup, K.toGroup, K.transitive):
            if g.value(relation, field) is None:
                errors.append(f"В словаре нет {short(field)} для {short(relation)}")
    for s, p, o in edges(g):
        a, b = g.value(s, K.group), g.value(o, K.group)
        if (
            (p, K.fromGroup, a) not in g
            or (p, K.toGroup, b) not in g
            or not a
            or not b
            or (p in (K.isa, K.individual) and a != b)
        ):
            errors.append("Недопустимые группы для связи " + fact((s, p, o)))
        linked.update((s, o))
    for n in sorted(g.subjects(RDF.type, K.Concept)):
        name = " ".join(str(g.value(n, RDFS.label) or "").casefold().split())
        if not g.value(n, K.group) or (g.value(n, K.group), RDF.type, K.Group) not in g:
            errors.append("Неизвестная группа — " + name)
        for p, o in g.predicate_objects(n):
            if (o, RDF.type, K.Concept) in g and (p, RDF.type, K.Relation) not in g:
                errors.append("Связь вне словаря — " + fact((n, p, o)))
        if not name or name in labels:
            errors.append("Пустое или повторное название — " + name)
        labels.add(name)
        if n not in linked:
            warnings.append("Изолированное понятие — " + name)
        try:
            list(ancestors(g, n, K.isa))
        except ValueError as exc:
            errors.append(str(exc))
    return errors, warnings


def properties(g, n):
    base = g.value(n, K.individual) or n
    origins = [n] + ([base] if base != n else []) + list(ancestors(g, base, K.isa))
    for s, p, o in edges(g):
        if s == n or (s in origins and p == K.feature):
            yield label(g, p), label(g, o), label(g, s)
        if o == n:
            yield str(g.value(p, K.inverse)), label(g, s), label(g, n)


def search(g, start, end, depth=False, inverse=True):
    links = {}
    for a, _, b in edges(g):
        links.setdefault(a, set()).add(b)
        if inverse:
            links.setdefault(b, set()).add(a)
    queue = deque([(start, [start])])
    order = []
    while queue:
        v, path = queue.pop() if depth else queue.popleft()
        if v in order:
            continue
        order.append(v)
        if v == end:
            return order, path
        for w in sorted(links.get(v, []), reverse=depth):
            if w not in order:
                queue.append((w, path + [w]))
    return order, []


def discrepancies(g):
    for f in g.subjects(K.created, None):
        n = g.value(f, K.concept)
        if not n or (n, RDF.type, K.Concept) not in g:
            yield "Фрейм без вершины — " + label(g, f)
            continue
        parent = g.value(f, RDFS.subClassOf)
        if parent and (not g.value(parent, K.concept) or (n, K.isa, g.value(parent, K.concept)) not in g):
            yield "Не совпадает AKO — " + label(g, f)
        individual = g.value(n, K.individual)
        if individual and not any((f, RDF.type, c) in g for c in g.subjects(K.concept, individual)):
            yield "Не совпадает класс экземпляра — " + label(g, f)
        for slot, rel in g.subject_objects(K.networkRelation):
            target = g.value(f, slot)
            if target and set(g.objects(n, rel)) != {g.value(target, K.concept)}:
                yield f"Не совпадает связь «{label(g, rel)}» — {label(g, f)}"
    for r in g.subjects(RDF.type, K.Rule):
        if not g.value(r, K.source) or (g.value(r, K.source), K.group, K.Policy) not in g:
            yield "Нет источника — " + short(r)
    for n in sorted(g.subjects(RDF.type, K.Concept)):
        if g.value(n, K.group) == K.Policy:
            if not g.value(None, K.source, n):
                yield "Нет продукции — " + label(g, n)
        elif not g.value(None, K.concept, n):
            yield "Без фрейма — " + label(g, n)
        elif g.value(n, K.isa):
            for f in g.subjects(K.concept, n):
                if (f, RDF.type, OWL.Class) in g and not g.value(f, RDFS.subClassOf):
                    yield "Не задан AKO — " + label(g, f)
