"""Ограниченные продукции. P и A состоят из троек, FILTER и отрицательной подцели."""

import re
from collections import defaultdict
from functools import lru_cache

from rdflib import OWL, RDF, RDFS, XSD, Graph, Literal, Namespace
from rdflib.plugins.sparql import prepareQuery, prepareUpdate

K = Namespace("urn:strategy:")
PREFIX = f"PREFIX : <{K}>\n"


def short(x):
    return str(x).removeprefix(str(K)).replace(str(RDFS), "rdfs:").replace(str(RDF), "rdf:")


def fact(t):
    return " ".join(map(short, t))


def where(p, a):
    return p + " .\n  " + ("FILTER NOT EXISTS { " + a[2:] + " }" if a.startswith("! ") else a)


def core(p, a, b):
    return PREFIX + "INSERT { " + b + " } WHERE {\n  " + where(p, a) + "\n}"


def parts(g, r):
    return tuple(str(g.value(r, k) or "") for k in (K.precondition, K.premise, K.conclusion))


def put_rule(g, r, title, source, scope, priority, p, a, b):
    if not title.strip() or not all((p, a, b)):
        raise ValueError("Заполните название, P, A и B")
    for slot, val in [
        (RDF.type, K.Rule),
        (RDFS.label, Literal(title.strip(), lang="ru")),
        (K.source, source),
        (K.scope, scope),
        (K.priority, Literal(priority)),
        (K.postAction, Literal("log_event")),
        (K.precondition, Literal(p)),
        (K.premise, Literal(a)),
        (K.conclusion, Literal(b)),
        (K.core, Literal(core(p, a, b))),
    ]:
        g.set((r, slot, val))


def term(s, bindings):
    if s.startswith("?"):
        return bindings[s[1:]]
    if s.startswith(":"):
        return K[s[1:]]
    if s in ("true", "false"):
        return Literal(s == "true")
    return Literal(s, datatype=XSD.decimal if "." in s else XSD.integer)


def ground(pattern, bindings):
    return tuple(term(x, bindings) for x in pattern.split())


@lru_cache(maxsize=256)
def compile_rule(p, a, b):
    # Белый список исключает SERVICE, LOAD, произвольные запросы и функции.
    pos, sep, expr = a.partition("FILTER")
    if sep and not re.fullmatch(r"(?:STR|\?\w+|true|false|[0-9.()=<>!&| +\-])+", expr):
        raise ValueError("Допустимы сравнения переменных, чисел, STR и логические связки")
    neg = a.startswith("! ")
    patterns = [p] + (
        [] if not pos.strip() else pos.removeprefix("! ").removesuffix(" . ").strip().split(" . ")
    )
    for t in patterns + [b]:
        if not re.fullmatch(r"\?\w+ :\w+ (?:[?:]\w+|true|false|-?\d+(?:\.\d+)?)", t):
            raise ValueError("Ожидается тройка «?v :слот ?x». Разделитель — пробел, точка, пробел")
    if neg and (len(patterns) != 2 or sep or patterns[1].split()[0] not in p.split()):
        raise ValueError("После ! нужна одна тройка с субъектом из P")
    bound = set(re.findall(r"\?\w+", p if neg else p + " " + pos))
    if not set(re.findall(r"\?\w+", b + " " + expr)).issubset(bound):
        raise ValueError("В заключении или фильтре есть несвязанная переменная")
    try:
        update = prepareUpdate(core(p, a, b))
        select = prepareQuery(PREFIX + "SELECT * WHERE { " + where(p, a) + " }")
    except Exception as e:
        raise ValueError(f"Синтаксис SPARQL — {e}") from e
    return patterns, select, update


def predicate(pattern):
    return K[pattern.split()[1][1:]]


def substitute(text, env):
    return re.sub(r"\?(\w+)", lambda m: short(env.get(m.group(1), m.group())), text)


@lru_cache(maxsize=256)
def premise_query(pattern):
    return prepareQuery(PREFIX + "SELECT * WHERE { " + pattern + " }")


class Engine:
    def __init__(self, g):
        self.g = g
        self.producers = defaultdict(list)
        self.rules = {}
        for r in sorted(g.subjects(RDF.type, K.Rule)):
            p, a, b = parts(g, r)
            if str(g.value(r, K.core)) != core(p, a, b):
                raise ValueError(f"{short(r)} — ядро не соответствует P, A, B")
            patterns, select, update = compile_rule(p, a, b)
            if (
                not g.value(r, K.source)
                or not g.value(r, K.scope)
                or (g.value(r, K.source), K.group, K.Policy) not in g
                or (g.value(r, K.scope), RDF.type, K.Scenario) not in g
            ):
                raise ValueError(f"{short(r)} — проверьте источник и сферу")
            if str(g.value(r, K.postAction)) != "log_event" or not str(g.value(r, K.priority)).isdigit():
                raise ValueError(f"{short(r)} — нужны приоритет и постусловие log_event")
            for t in patterns + [b]:
                slot = predicate(t)
                if not g.value(slot, RDFS.range) or not any(
                    (slot, RDF.type, kind) in g for kind in (OWL.DatatypeProperty, OWL.ObjectProperty)
                ):
                    raise ValueError("Неизвестный слот " + short(predicate(t)))
                value = t.split()[2]
                if value.startswith(":") and not g.value(K[value[1:]], RDF.type):
                    raise ValueError("Нет объекта " + value)
            out = predicate(b)
            if not g.value(out, K.output):
                raise ValueError("Заключение должно записывать выводимый слот")
            result = b.split()[2]
            if not result.startswith("?"):
                val = term(result, {})
                typ = g.value(out, RDFS.range)
                if (isinstance(val, Literal) and val.datatype != typ) or (
                    not isinstance(val, Literal) and (val, RDF.type, typ) not in g
                ):
                    raise ValueError("Проверьте тип значения в заключении")
            self.rules[r] = (patterns, select, update, b, a.startswith("! "))
            self.producers[out].append(r)
        for group in self.producers.values():
            group.sort(key=lambda r: (-int(g.value(r, K.priority)), str(r)))
        self.order = self.plan()

    def plan(self):
        """Сначала все поставщики подцели, затем потребители, включая отрицания."""
        done, stack, order = set(), set(), []

        def visit(slot):
            if slot in stack:
                raise ValueError("Цикл продукций через " + short(slot))
            if slot in done:
                return
            stack.add(slot)
            for r in self.producers.get(slot, []):
                for pattern in self.rules[r][0]:
                    visit(predicate(pattern))
            stack.remove(slot)
            done.add(slot)
            if slot in self.producers:
                order.append(slot)

        for goal in self.producers:
            visit(goal)
        return order

    def matches(self, memory, rule, subject=None):
        """Общая проверка P и A с конкретными подстановками, включая FILTER."""
        patterns, select, _, b, neg = self.rules[rule]
        bindings = {b.split()[0][1:]: subject} if subject is not None else {}
        evidence = {}
        condition = str(self.g.value(rule, K.premise)).partition("FILTER")[2]
        for row in memory.query(select, initBindings=bindings):
            env = row.asdict() | bindings
            result = ground(b, env)
            facts = []
            for i, pattern in enumerate(patterns):
                if neg and i:
                    facts.append("нет " + substitute(pattern, env))
                else:
                    facts.append(fact(ground(pattern, env)))
            if condition:
                facts.append("FILTER " + substitute(condition, env))
            if result not in evidence or facts < evidence[result]:
                evidence[result] = facts
        return evidence

    def failure(self, memory, rule, subject):
        """Находим первую неудачную предпосылку для конкретного объекта."""
        patterns, _, _, conclusion, neg = self.rules[rule]
        bindings = {conclusion.split()[0][1:]: subject}
        env = bindings
        for i, pattern in enumerate(patterns):
            query = premise_query(" . ".join(patterns[: i + 1]))
            rows = list(memory.query(query, initBindings=bindings))
            if neg and i:
                return "Найден запрещённый факт " + substitute(pattern, env)
            if not rows:
                return "Не найдено " + substitute(pattern, env)
            env = min((row.asdict() | bindings for row in rows), key=lambda d: sorted(d.items()))
        condition = str(self.g.value(rule, K.premise)).partition("FILTER")[2]
        return "Не выполнено сравнение " + substitute(condition, env)

    def execute(self, data, order):
        memory = Graph()
        # Значения по умолчанию уже разнесены по экземплярам.
        # Прототип с бюджетом сам по себе не является долгом.
        defaults = [
            t
            for c in data.subjects(RDF.type, OWL.Class)
            for t in data.triples((c, None, None))
            if self.g.value(t[1], K.inheritance)
        ]
        memory += data
        for t in defaults:
            memory.remove(t)
        reasons, trace = {}, []
        # Ацикличность проверена. После обработки группы её входы уже неизменны.
        for slot in order:
            for r in self.producers[slot]:
                update = self.rules[r][2]
                evidence = self.matches(memory, r)
                cycle = {
                    "цикл": len(trace) + 1,
                    "правило": short(r),
                    "приоритет": int(self.g.value(r, K.priority)),
                    "добавлено": {},
                    "конфликты": [],
                }
                trace.append(cycle)
                if not evidence:
                    cycle["пропуск"] = "Нет подстановок для P и A"
                    continue
                memory.update(update)
                for t in sorted(evidence, key=fact):
                    s, pred, obj = t
                    if t not in memory:
                        raise ValueError("SPARQL Update не добавил " + fact(t))
                    typ = self.g.value(pred, RDFS.range)
                    if (s, RDF.type, self.g.value(pred, K.forClass)) not in memory or (
                        (obj.datatype != typ)
                        if isinstance(obj, Literal)
                        else (obj, RDF.type, typ) not in memory
                    ):
                        raise ValueError("Неверный тип результата " + fact(t))
                    old = next((k for k in reasons if k[:2] == t[:2]), None)
                    if old:
                        if old != t:
                            memory.remove(t)
                        winner = reasons[old]
                        cycle["конфликты"].append(
                            f"{fact(t)} → {fact(old)} по {short(winner)} "
                            f"(приоритет {self.g.value(winner, K.priority)}, затем ID)"
                        )
                    else:
                        reasons[t] = r
                        cycle["добавлено"][fact(t)] = evidence[t]
        for t in defaults:
            memory.add(t)
        trace.append({"итог": "Неподвижная точка", "фактов": len(reasons)})
        return memory, reasons, trace

    def backward(self, data, goal):
        """Ищем значение слота сверху вниз, отдельно от памяти прямого вывода."""
        debt, slot, expected = goal
        memory = Graph()
        for s, p, o in data:
            if (s, RDF.type, OWL.Class) in data and self.g.value(p, K.inheritance):
                continue
            if data.value(s, K.debt) not in (None, debt) or ((s, RDF.type, K.Debt) in data and s != debt):
                continue
            if not self.g.value(p, K.output):
                memory.add((s, p, o))

        log, trace, questions = ["Цель " + fact(goal)], [], set()
        visited = set()

        def resolve(item, field, depth):
            # Циклы запрещены при проверке правил. Повторную подцель решаем один раз.
            if (item, field) in visited:
                return
            visited.add((item, field))
            prefix = "  " * depth
            if field not in self.producers:
                if memory.value(item, field) is None:
                    for inp in sorted(self.g.objects(field, K.depends)) or [field]:
                        if self.g.value(inp, K.inheritance) and memory.value(item, inp) is None:
                            questions.add((item, inp))
                            log.append(
                                f"{prefix}Нужно {short(item)}.{short(inp)} для {short(field)} → {fact(goal)}"
                            )
                return

            for r in self.producers[field]:
                patterns, _, _, b, neg = self.rules[r]
                var = b.split()[0]
                log.append(
                    f"{prefix}{short(r)} · {short(item)}.{short(field)} ← "
                    + " И ".join(
                        ("нет " if neg and i else "")
                        + " ".join(short(item) if x == var else x for x in pattern.split())
                        for i, pattern in enumerate(patterns)
                    )
                )
                for pattern in patterns:
                    sub = predicate(pattern)
                    cls = self.g.value(sub, K.forClass) or self.g.value(sub, RDFS.domain)
                    if cls is None:
                        continue
                    targets = [item] if pattern.split()[0] == var else sorted(memory.subjects(RDF.type, cls))
                    for target in targets:
                        if (target, RDF.type, cls) in memory:
                            resolve(target, sub, depth + 1)
                matches = self.matches(memory, r, item)
                step = {"подцель": f"{short(item)}.{short(field)}", "правило": short(r)}
                trace.append(step)
                if matches:
                    # Как и в прямом выводе, приоритет выше у первого поставщика.
                    t = min(matches, key=fact)
                    memory.add(t)
                    step.update({"факт": fact(t), "основания": matches[t]})
                    return
                step["пропуск"] = self.failure(memory, r, item)

        resolve(debt, slot, 1)
        actual = memory.value(debt, slot)
        state = "Подтверждена" if actual == expected else "Нужны данные" if questions else "Не подтверждена"
        log.append(
            f"Получено {short(debt)}.{short(slot)} = {short(actual) if actual is not None else 'нет значения'}"
        )
        return {"цель": fact(goal), "подцели": log, "проверка": trace, "результат": state}, sorted(questions)
