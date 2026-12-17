"""Именованные графы, наследование, процедуры и запись проверенных снимков."""

import json
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import TemporaryDirectory

from pyshacl import validate
from rdflib import OWL, RDF, RDFS, SH, XSD, Dataset, Graph, Literal

from inference import Engine, K, fact, short
from network import ancestors, diagnostics, edges, label

DEMO = Path(__file__).parent / "demo"
FILES = ("network", "frames", "shapes", "rules", "scenario", "runs")
AUTHOR = Literal("Специалист")


def identifier(text):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", text):
        raise ValueError("ID начинается с латинской буквы. Далее буквы, цифры или _")
    return K[text]


def decimal(value):
    try:
        n = Decimal(str(value).strip().replace(",", "."))
        if n.is_finite() and len(n.as_tuple().digits) <= 12 and -10 <= n.as_tuple().exponent <= 10:
            return Literal(
                n.quantize(Decimal("0.0")) if n.as_tuple().exponent >= 0 else n, datatype=XSD.decimal
            )
    except InvalidOperation:
        pass
    raise ValueError("Введите конечное десятичное число до 12 значащих цифр")


def delta(before, after):
    return ["− " + x for x in sorted(before - after)] + ["+ " + x for x in sorted(after - before)]


def refresh(kb, s, p):
    removed = []
    for field in kb.frames.subjects(K.depends, p):
        if (s, field) in kb.cache:
            del kb.cache[s, field]
            removed.append(short(field))
    kb.demons.append(
        f"IF-ADDED {short(s)}.{short(p)} → "
        + ("сброс " + ", ".join(removed) + ", " if removed else "")
        + "пересчёт вывода"
    )
    # Несколько записей одной формы требуют единственного пересчёта.
    kb.pending = kb.infer


def expected(kb, s, p):
    values = [kb.base.value(s, k) for k in (K.p, K.amount, K.cost)]
    if None in values:
        return None
    prob, amount, cost = (Decimal(x) for x in values)
    return Literal(prob * amount - cost, datatype=XSD.decimal)


def references(kb, s, p):
    refs = sorted((a, b, s) for a, b in kb.g.subject_predicates(s) if b not in (K.concept,) and a != s)
    refs.extend(t for t in kb.reasons if s in (t[0], t[2]))
    kb.demons.append(f"IF-REMOVED {short(s)} → зависимостей {len(refs)}")
    return refs


PROCEDURES = {
    (K.ifNeeded, "expected"): expected,
    (K.onAdded, "refresh"): refresh,
    (K.onRemoved, "references"): references,
}


class Knowledge:
    def __init__(self, path=None, previous=None):
        self.ds = Dataset(default_union=True)
        for name in FILES:
            graph = self.ds.graph(K[name])
            graph.bind("", K)
            if previous:
                graph += getattr(previous, name)
            elif name != "runs" or (path / "runs.ttl").exists():
                graph.parse(path / (name + ".ttl"), format="turtle")
            setattr(self, name, graph)
        self.g = self.ds
        self.cache = previous.cache.copy() if previous else {}
        self.demons = []
        self.pending = None
        self.highlight = set()
        self.new_edges = set()
        self.change = {}
        if not previous:
            self.rebuild()

    def call(self, p, annotation, s):
        name = self.frames.value(p, annotation)
        if name is None:
            return None
        if (annotation, str(name)) not in PROCEDURES:
            raise ValueError("Процедура не разрешена — " + str(name))
        return PROCEDURES[annotation, str(name)](self, s, p)

    def get(self, s, p):
        if not self.frames.value(p, K.ifNeeded):
            return self.base.value(s, p)
        if (s, p) not in self.cache:
            value = self.call(p, K.ifNeeded, s)
            if value is not None:
                self.cache[s, p] = value
                self.demons.append(f"IF-NEEDED {short(s)}.{short(p)} → {value}")
        return self.cache.get((s, p))

    def chain(self, item):
        cls = (
            item
            if (item, RDF.type, OWL.Class) in self.frames
            else (
                self.frames.value(item, RDF.type)
                or self.scenario.value(item, RDF.type)
                or self.runs.value(item, RDF.type)
            )
        )
        return [cls, *ancestors(self.frames, cls, RDFS.subClassOf)]

    def fields(self, cls):
        return sorted(
            p
            for c in self.chain(cls)
            for p in self.frames.subjects(RDFS.domain, c)
            if self.frames.value(p, K.inheritance)
        )

    def objects(self, cls):
        return sorted(self.base.subjects(RDF.type, cls))

    def inherit(self):
        self.base, self.origins = Graph(), {}
        for graph in (self.frames, self.scenario, self.runs):
            self.base += graph
        for s in self.g.subjects(K.created, None):
            chain = self.chain(s)
            for c in chain:
                if s != chain[0]:
                    self.base.add((s, RDF.type, c))
            for p in self.fields(chain[0]):
                mode = str(self.frames.value(p, K.inheritance))
                sources = [s] if mode == "U" else [s] + chain
                values = [(x, self.g.value(x, p)) for x in sources if self.g.value(x, p) is not None]
                if not values:
                    continue
                owner, v = values[0]
                if mode == "S" and any(w != v for _, w in values):
                    raise ValueError("Общий слот S нельзя переопределять — " + label(self.g, p))
                self.base.add((s, p, v))
                self.origins[s, p] = owner
        for a, rel, b in edges(self.network):
            prop = self.frames.value(None, K.maps, rel)
            if prop:
                for s in self.g.subjects(K.concept, a):
                    for o in self.g.subjects(K.concept, b):
                        self.base.add((s, prop, o))

    def check(self):
        for annotation in (K.ifNeeded, K.onAdded, K.onRemoved):
            for name in self.frames.objects(None, annotation):
                if (annotation, str(name)) not in PROCEDURES:
                    raise ValueError("Процедура не разрешена — " + str(name))
        errors, self.warnings = diagnostics(self.network)
        if errors:
            raise ValueError(" · ".join(errors))
        ok, report, _ = validate(self.base, shacl_graph=self.shapes, inplace=False)
        if not ok:
            messages = []
            for v in report.subjects(RDF.type, SH.ValidationResult):
                item, p = report.value(v, SH.focusNode), report.value(v, SH.resultPath)
                limit = report.value(v, SH.sourceConstraintComponent)
                shape = report.value(v, SH.sourceShape)
                reason = {
                    SH.MinCountConstraintComponent: "обязательный слот",
                    SH.MinInclusiveConstraintComponent: f"минимум {self.shapes.value(shape, SH.minInclusive)}",
                    SH.MaxInclusiveConstraintComponent: f"максимум {self.shapes.value(shape, SH.maxInclusive)}",
                    SH.ClassConstraintComponent: "ссылка на объект неверного класса",
                    SH.DatatypeConstraintComponent: "неверный тип данных",
                }.get(limit, str(report.value(v, SH.resultMessage)))
                messages.append(f"{label(self.g, item)} · {label(self.g, p)} — {reason}")
            raise ValueError("SHACL — " + " / ".join(messages))
        for d in self.objects(K.Debt):
            bases = [
                s
                for s in self.base.subjects(K.debt, d)
                if self.base.value(self.base.value(s, K.strategy), K.baseline)
            ]
            if len(bases) > 1:
                raise ValueError("Для долга нужна единственная база ожидания")
        for s in self.objects(K.Strategy):
            if not self.base.value(self.base.value(s, K.destination), K.recommendation):
                raise ValueError("Выберите сцену рекомендации")

    def rebuild(self, before=None):
        self.inherit()
        self.check()
        self.engine = Engine(self.g)
        if before:
            for s, p, o in sorted(set(before.base) ^ set(self.base)):
                if self.frames.value(p, K.onAdded) and (s, p, o) in self.base:
                    self.call(p, K.onAdded, s)
                elif (s, p, o) in before.base and self.base.value(s, p) is None:
                    for k in self.frames.subjects(K.depends, p):
                        self.cache.pop((s, k), None)
                        self.demons.append(f"Удаление {short(s)}.{short(p)} → сброс {short(k)}")
        # Другие изменения (например, правила или удаление) тоже требуют вывода.
        recalculate = self.pending or self.infer
        self.pending = None
        recalculate()

    def infer(self):
        # Первое обращение к вычисляемым входам при заполнении рабочей памяти.
        for p in self.frames.subjects(K.ifNeeded, None):
            for s in self.objects(self.frames.value(p, RDFS.domain)):
                val = self.get(s, p)
                if val is not None:
                    self.base.add((s, p, val))
        self.memory, self.reasons, self.trace = self.engine.execute(self.base, self.engine.order)
        for d in self.objects(K.Debt):
            winner = self.memory.value(d, K.winner)
            route = self.memory.value(d, K.route)
            if winner and (self.base.value(winner, K.debt) != d or not self.memory.value(d, K.anchor)):
                raise ValueError("Рекомендация должна относиться к своему долгу с базой сравнения")
            if not route or (winner is None) != bool(self.scenario.value(route, K.exception)):
                raise ValueError("У правил нет согласованного решения и ветки для " + label(self.g, d))
        self.derived = self.ds.graph(K.derived)
        self.derived.remove((None, None, None))
        for t in self.memory:
            if t not in self.frames and t not in self.scenario and t not in self.runs:
                self.derived.add(t)

    def unique(self, s):
        if (
            not s
            or any(self.g.triples((s, None, None)))
            or any(self.g.triples((None, s, None)))
            or any(self.g.triples((None, None, s)))
        ):
            raise ValueError("ID уже используется или не указан")

    def concept(self, n, title, group, desc="", rel=None, target=None):
        self.unique(n)
        if not title.strip():
            raise ValueError("Укажите название")
        if (group, RDF.type, K.Group) not in self.network:
            raise ValueError("Неизвестная группа")
        for p, o in [
            (RDF.type, K.Concept),
            (RDFS.label, Literal(title.strip(), lang="ru")),
            (K.group, group),
            (RDFS.comment, Literal(desc.strip(), lang="ru")),
        ]:
            self.network.add((n, p, o))
        if rel:
            self.connect(n, rel, target)

    def connect(self, s, p, o):
        if (p, RDF.type, K.Relation) not in self.network or not all(
            (n, RDF.type, K.Concept) in self.network for n in (s, o)
        ):
            raise ValueError("Связь или вершина вне словаря")
        if (s, p, o) in self.network:
            raise ValueError("Связь уже есть")
        if p in (K.isa, K.individual) and (
            s == o or self.network.value(s, K.individual) or self.network.value(s, K.isa)
        ):
            raise ValueError("Укажите другого родителя для вершины без родителя")
        if p in (K.isa, K.individual) and self.network.value(o, K.individual):
            raise ValueError("Экземпляр не может быть родителем")
        child = self.frames.value(None, K.concept, s)
        if p == K.individual and child and (child, RDF.type, OWL.Class) in self.frames:
            raise ValueError("Класс не может быть экземпляром")
        if child and self.frames.value(None, K.networkRelation, p) and self.network.value(s, p):
            raise ValueError("У варианта уже есть эта связь. Измените соответствующий слот фрейма")
        self.network.add((s, p, o))
        if p == K.isa:
            parent = self.frames.value(None, K.concept, o)
            if child and parent:
                if not all((x, RDF.type, OWL.Class) in self.frames for x in (child, parent)):
                    raise ValueError("Для AKO нужны два класса")
                self.frames.add((child, RDFS.subClassOf, parent))
                self.frames.set((child, K.author, AUTHOR))

    def create(self, s, title, parent, values, prototype=False, node=None, children=()):
        self.unique(s)
        if not prototype and any(c in self.chain(parent) for c in (K.Scene, K.Scenario)):
            raise ValueError(
                "Сцены и определения процедур задаются в scenario.ttl. Запуск создаётся на экране сценариев"
            )
        if (parent, RDF.type, OWL.Class) not in self.frames:
            raise ValueError("Укажите класс")
        ancestor = self.frames.value(parent, K.concept)
        rel = K.isa if prototype else K.individual
        if node:
            if self.network.value(node, K.individual if prototype else K.isa):
                raise ValueError("Вершина уже имеет другой вид связи с родителем")
            if self.g.value(None, K.concept, node) or self.network.value(node, K.group) != self.network.value(
                ancestor, K.group
            ):
                raise ValueError("Вершина занята или относится к другой группе")
            title = label(self.network, node)
        else:
            node = K["n" + short(s)]
            self.concept(node, title, self.network.value(ancestor, K.group))
        if (node, rel, ancestor) not in self.network:
            self.connect(node, rel, ancestor)
        for p, o in [
            (RDF.type, OWL.Class if prototype else parent),
            (K.concept, node),
            (RDFS.label, Literal(title.strip(), lang="ru")),
            (K.created, Literal(date.today())),
        ]:
            self.frames.add((s, p, o))
        if prototype:
            self.frames.add((s, RDFS.subClassOf, parent))
            for c in children:
                if (c, RDFS.subClassOf, parent) not in self.frames:
                    raise ValueError("Можно переподчинить только прямого потомка")
                self.frames.set((c, RDFS.subClassOf, s))
                self.frames.set((c, K.author, AUTHOR))
                self.network.set((self.frames.value(c, K.concept), K.isa, node))
        if not prototype:
            for field in self.fields(s):
                rel = self.frames.value(field, K.networkRelation)
                target = self.network.value(node, rel) if rel else None
                if target and (
                    not values.get(field) or self.frames.value(values[field], K.concept) != target
                ):
                    raise ValueError("Заполните слот «" + label(self.g, field) + "» в соответствии с сетью")
        self.edit(s, values)

    def edit(self, s, values):
        if not self.frames.value(s, K.created):
            raise ValueError("Фрейм не найден")
        self.frames.set((s, K.author, AUTHOR))
        node = self.frames.value(s, K.concept)
        for p, o in values.items():
            if p not in self.fields(s) or self.frames.value(p, K.ifNeeded):
                raise ValueError("Недоступный слот " + short(p))
            if (s, RDF.type, OWL.Class) in self.frames and str(self.frames.value(p, K.inheritance)) in (
                "U",
                "S",
            ):
                raise ValueError("Для этого слота не задаётся новое значение по умолчанию")
            self.frames.remove((s, p, None))
            if o is not None:
                self.frames.add((s, p, o))
            rel = self.frames.value(p, K.networkRelation)
            if rel:
                self.network.remove((node, rel, None))
                if o is not None:
                    self.connect(node, rel, self.frames.value(o, K.concept))
        if (
            (s, RDF.type, OWL.Class) not in self.frames
            and K.Variant in self.chain(s)
            and not self.network.value(node, K.result)
        ):
            self.connect(
                node, K.result, self.frames.value(self.frames.value(K.effect, K.indicator), K.concept)
            )

    def delete(self, s, cascade=False):
        if not self.frames.value(s, K.created):
            raise ValueError("Выберите фрейм из графа фреймов")
        pending, removed = [s], set()
        while pending:
            item = pending.pop()
            if item in removed:
                continue
            removed.add(item)
            refs = self.call(K.concept, K.onRemoved, item)
            node = self.frames.value(item, K.concept)
            links = [(a, p, b) for a, p, b in edges(self.network) if b == node]
            if (refs or links) and not cascade:
                raise ValueError(
                    "IF-REMOVED · есть ссылки. Отмените или выберите каскад. "
                    + ", ".join(map(fact, refs + links))
                )
            for a, p, _ in refs:
                if (a, p, item) in self.runs:
                    self.runs.remove((None, None, None))
                elif (a, p, item) in self.frames:
                    if not self.frames.value(a, K.created):
                        raise ValueError("Класс нужен схеме — " + fact((a, p, item)))
                    pending.append(a)
                elif (a, p, item) in self.scenario or (a, p, item) in self.shapes:
                    raise ValueError("Фрейм нужен сценарию или SHACL")
            self.demons.extend("Снята зависимость " + fact(t) for t in refs + links)
            self.frames.remove((item, None, None))
            self.network.remove((node, None, None))
            self.network.remove((None, None, node))
        self.cache = {pair: v for pair, v in self.cache.items() if pair[0] not in removed}

    def differences(self, old, title, version):
        from scenario import preview

        def facts(kb, names):
            return {f"{name} · {fact(t)}" for name in names for t in getattr(kb, name)}

        def inferred(kb):
            return {fact(t) for t in kb.derived if t not in kb.reasons} | {
                f"{short(s)}.{short(p)} ← {short(o)}" for (s, p), o in kb.origins.items() if o != s
            }

        def results(kb):
            return {fact(t) + " · " + short(r) for t, r in kb.reasons.items()}

        additions = set(self.network) - set(old.network)
        self.highlight = {s for s, p, o in additions}
        self.new_edges = set(edges(self.network)) & additions
        sections = {
            "1 · Проверка": ["Словарь и SHACL пройдены", *self.warnings],
            "2 · Сеть": delta(facts(old, ["network"]), facts(self, ["network"])),
            "3 · Фреймы и наследование": delta(facts(old, ["frames"]), facts(self, ["frames"]))
            + delta(inferred(old), inferred(self)),
            "4 · Демоны": self.demons,
            "5 · Продукции и вывод": delta(facts(old, ["rules"]), facts(self, ["rules"]))
            + delta(results(old), results(self)),
            "6 · Сценарий": delta({preview(old)}, {preview(self)})
            + delta(facts(old, ["runs"]), facts(self, ["runs"])),
            "7 · Сохранение": [f"Снимок и журнал № {version} · {title}"],
        }
        self.change = {
            "когда": datetime.now().isoformat(timespec="seconds"),
            "действие": title,
            "шаги": sections,
            "подсветка": sorted(map(short, self.highlight)),
            "связи": [list(map(short, t)) for t in sorted(self.new_edges)],
        }


def versions(root):
    return sorted(p for p in root.glob("[0-9]*") if (p / "change.json").is_file())


def load(root):
    entries = versions(root)
    kb = Knowledge(entries[-1] if entries else DEMO)
    kb.version = len(entries)
    if entries:
        kb.change = json.loads((entries[-1] / "change.json").read_text())
        kb.highlight = {K[v] for v in kb.change["подсветка"]}
        kb.new_edges = {tuple(K[x] for x in t) for t in kb.change.get("связи", [])}
    return kb


def commit(root, old, title, action=None, restore=False):
    """Проверяем копию. Последняя полностью записанная папка — текущая версия."""
    import scenario

    new = Knowledge(DEMO) if restore else Knowledge(previous=old)
    if not restore:
        new.base, new.memory, new.engine = old.base, old.memory, old.engine
        new.reasons, new.trace = old.reasons, old.trace
        action(new)
        new.rebuild(old)
        scenario.reconcile(new)
    new.version = old.version + 1
    new.differences(old, title, new.version)
    root.mkdir(exist_ok=True, parents=True)
    if len(versions(root)) != old.version:
        raise ValueError("База изменилась в другой вкладке. Обновите страницу")
    with TemporaryDirectory(dir=root) as tmp:
        for name in FILES:
            getattr(new, name).serialize(destination=Path(tmp) / (name + ".ttl"), format="turtle")
        for key, value in [("change", new.change), ("trace", new.trace)]:
            (Path(tmp) / (key + ".json")).write_text(json.dumps(value, ensure_ascii=False, indent=2))
        Path(tmp).rename(root / f"{new.version:06}")
    return new
