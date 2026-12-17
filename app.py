"""Локальная учебная база знаний. Запуск — python -m streamlit run app.py."""

import itertools
import json
import os
from pathlib import Path

import streamlit as st
from rdflib import OWL, RDF, RDFS, SH, XSD, Literal

import network
import scenario as sc
from inference import PREFIX, Engine, K, core, fact, parts, predicate, put_rule, short
from model import Knowledge, commit, decimal, identifier, load, versions

st.set_page_config(page_title="Выбор стратегии · База знаний", layout="wide")
ROOT = Path(os.environ.get("KB_DATA", Path(__file__).parent / "data"))
PAGES = ["Семантическая сеть", "Фреймы", "Сценарии", "Правила и вывод"]
state = st.session_state
if "kb" not in state:
    state.kb = load(ROOT)
kb = state.kb
g, net, m = kb.g, kb.network, kb.memory
classes = sorted(kb.frames.subjects(RDF.type, OWL.Class))
debts = kb.objects(K.Debt)


def title(s):
    return network.label(g, s)


def display(s):
    if isinstance(s, Literal):
        return title(s)
    return f"{title(s)} · {short(s)}" if s is not None else "—"


def options(c):
    return sorted(g.subjects(RDF.type, c), key=title)


def pick(text, choices, default=None, key=None, blank=False):
    items = ([None] if blank else []) + list(choices)
    pos = items.index(default) if default in items and not (key and key in state) else 0
    return st.selectbox(text, items, index=pos, format_func=display, key=key)


def go(page, **focus):
    state.jump = page
    state.focus = focus
    st.rerun()


def change(description, action=None, restore=False, page=None, recheck=None, **focus):
    try:
        state.kb = commit(ROOT, kb, description, action, restore)
    except (ValueError, OSError) as exc:
        state.failure = str(exc)
        st.error("Не сохранено · " + str(exc))
        return
    state.pop("failure", None)
    state.pop("proof", None)
    if recheck:
        state.proof = state.kb.engine.backward(state.kb.base, recheck)
    if page is not None:
        go(page, **focus)
    st.rerun()


def dump(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


def table(rows):
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    else:
        st.caption("Нет записей")


def graph(nodes, edges, focus=None, colors=None, path=(), order=(), progress=(), future=None, vertical=False):
    def q(x):
        return json.dumps(str(x), ensure_ascii=False)

    if not nodes:
        st.info("Нет вершин с указанными фильтрами")
        return
    lines = [
        "digraph G {",
        'graph [bgcolor="transparent", pad=0.15, nodesep=0.24, ranksep=0.45]',
        'node [shape=box, style="rounded,filled", fontname="Arial", fontsize=12, margin="0.14,0.10", fontcolor="#15364b"]',
        'edge [color="#88a0b0", fontcolor="#46637a", fontname="Arial", fontsize=10, arrowsize=0.65]',
    ]
    if not vertical:
        lines.append("rankdir=LR")
    route = list(itertools.pairwise(path))
    added = {(a, title(rel), b) for a, rel, b in kb.new_edges}
    for n in sorted(nodes):
        txt = title(n)
        color = (colors or {}).get(n, "#edf3f7")
        stroke, width = "#b7cbd4", 1
        style = "rounded,filled"
        if n in order:
            txt = f"{order.index(n) + 1}. {txt}"
            color = "#fae7bb"
        if n in path or n in progress:
            color = "#bbefda"
        if n == focus:
            stroke, width = "#006c65", 3
        if n in kb.highlight or g.value(n, K.concept) in kb.highlight or n == future:
            stroke, width = "#df8306", 3
        if vertical and n not in progress and n not in (focus, future):
            style += ",dashed"
        lines.append(
            f'{q(n)} [label={q(txt)}, fillcolor="{color}", color="{stroke}", penwidth={width}, style="{style}"]'
        )
    for s, p, o in edges:
        if s not in nodes or o not in nodes:
            continue
        extra = ""
        if (s, o) in route or (o, s) in route or (s == focus and o == future):
            extra = ', color="#008678", penwidth=3'
        elif vertical and (s, o) not in list(zip(progress, list(progress[1:]) + [focus])):
            extra = ", style=dashed"
        elif (s, p, o) in added:
            extra = ', color="#df8306", penwidth=2'
        lines.append(f"{q(s)} -> {q(o)} [label={q(p)}{extra}]")
    if len(nodes) > 5:
        zoom = st.select_slider(
            "Масштаб графа",
            [100, 150, 200, 300, 400, 600, 800],
            format_func=lambda z: f"{z} %",
            key="zoom_" + state.page,
        )
        if zoom > 100:
            st.html(f"""<style>
            .stGraphVizChart {{ overflow: auto; max-height: 65vh; }}
            .stGraphVizChart > svg {{ width: {zoom}% !important; height: auto !important; max-width: none !important; }}
            </style>""")
    st.graphviz_chart("\n".join(lines + ["}"]), width="stretch")


def query(graph_data, pattern, bindings):
    st.code(PREFIX + pattern, language="sparql")
    rows = graph_data.query(PREFIX + pattern, initBindings=bindings)
    table([{k: title(v) for k, v in row.asdict().items()} for row in rows])


def network_screen():
    nodes, groups, rels = options(K.Concept), options(K.Group), options(K.Relation)
    edges = network.edges(net)
    a, b = st.columns([3, 2])
    with a:
        n = pick("Понятие", nodes, K.nVariant, "node")
    with b:
        mode = st.selectbox("Вид сети", ["Соседи", "Вся сеть", "Поиск пути", "Фильтр"], key="view")
    palette = dict(
        zip(groups, ["#e6deff", "#fae9be", "#cce7fc", "#ffdcdc", "#c9f0e2", "#dcf3c7", "#f7dfec", "#daedf3"])
    )
    order, path = [], []
    visible = set(nodes)
    if mode == "Соседи":
        visible = {n} | {x for s, p, o in edges if n in (s, o) for x in (s, o)}
    if mode == "Фильтр":
        gs = st.multiselect("Группы", groups, format_func=title)
        rs = st.multiselect("Отношения", rels, format_func=title)
        visible = {x for x in nodes if not gs or net.value(x, K.group) in gs}
        edges = [t for t in edges if not rs or t[1] in rs]
        if rs:
            visible &= {x for s, p, o in edges for x in (s, o)}
    if mode == "Поиск пути":
        end = pick("Конечное понятие", nodes, K.nGoal)
        method = st.radio("Обход", ["BFS · в ширину", "DFS · в глубину"], horizontal=True)
        order, path = network.search(
            net, n, end, method.startswith("DFS"), st.checkbox("Учитывать обратные связи", True)
        )
        st.write("**Путь**  " + (" → ".join(map(title, path)) or "не найден"))
        st.caption(f"Посещено {len(order)} · " + " → ".join(map(title, order)))
        with st.expander("Порядок посещения и путь"):
            table(
                [
                    {
                        "Шаг": i,
                        "Понятие": title(v),
                        "Позиция в пути": str(path.index(v) + 1) if v in path else "—",
                    }
                    for i, v in enumerate(order, 1)
                ]
            )
        visible = set(order)
    graph(
        visible,
        [(s, title(p), o) for s, p, o in edges],
        n,
        {v: palette.get(net.value(v, K.group), "#eef2f5") for v in visible},
        path,
        order,
    )
    st.caption(
        f"{len(visible)} из {len(nodes)} понятий · {sum(s in visible and o in visible for s, p, o in edges)} связей"
    )
    if order:
        st.caption("Цифры показывают порядок обхода. Зелёным отмечен найденный путь.")
    elif kb.highlight:
        st.caption("Оранжевым отмечены изменённые вершины и новые связи.")
    st.markdown(
        "　".join(f'<span style="color:{color}">⬤</span> {title(gr)}' for gr, color in palette.items()),
        unsafe_allow_html=True,
    )
    st.subheader(title(n))
    st.write(str(net.value(n, RDFS.comment) or title(net.value(n, K.group))))
    linked = sorted(g.subjects(K.concept, n))
    if linked:
        f = pick("Связанный фрейм", linked)
        if st.button("Открыть фрейм"):
            go(1, frame=f, cls=kb.chain(f)[0], proposal=None)
    elif net.value(n, K.group) == K.Policy:
        linked_rules = sorted(g.subjects(K.source, n))
        st.write("Продукции · " + ", ".join(map(short, linked_rules)))
        if linked_rules and st.button("Открыть правило"):
            go(3, rule=linked_rules[0], editor_new=False)
        if st.button("Создать правило для вершины"):
            go(3, editor_new=True, srcadd=n)
    elif any(
        kb.frames.value(c, K.concept)
        and net.value(kb.frames.value(c, K.concept), K.group) == net.value(n, K.group)
        for c in classes
    ) and st.button("Создать фрейм для вершины", type="primary"):
        ancestor = net.value(n, K.isa) or net.value(n, K.individual)
        parent = kb.frames.value(None, K.concept, ancestor) if ancestor else None
        go(1, proposal=n, **({"cls": parent} if parent else {}))
    table([{"Отношение": p, "Понятие": o, "Источник": s} for p, o, s in network.properties(net, n)])
    with st.expander("Добавить вершину"), st.form(f"new_node_{kb.version}"):
        code = st.text_input("ID вершины")
        name = st.text_input("Название вершины")
        desc = st.text_input("Определение")
        group = pick("Группа", groups, net.value(n, K.group))
        rel = pick("Первая связь", rels, K.isa)
        target = pick("К понятию", nodes, n)
        if st.form_submit_button("Добавить вершину"):
            change(
                "Вершина " + code,
                lambda x: x.concept(identifier(code), name, group, desc, rel, target),
                page=0,
                node=K[code],
                view="Соседи",
            )
    with st.expander("Добавить связь"), st.form("edge"):
        st.write("От " + title(n))
        rel = pick("Тип связи", rels, K.uses)
        target = pick("Цель связи", nodes)
        if st.form_submit_button("Добавить связь"):
            change("Связь " + title(rel), lambda x: x.connect(n, rel, target), page=0, view="Соседи")
    with st.expander("Запрос по образцу · SPARQL"):
        obj = pick("Кто выполняет процессы, создающие объект", nodes, K.nDecision)
        query(
            net,
            "SELECT ?роль ?процесс WHERE { ?роль :performs ?процесс . ?процесс :creates ?объект }",
            {"объект": obj},
        )
    with st.expander("Словарь, глоссарий и проверка сети"):
        table(
            [
                {
                    "Отношение": title(p),
                    "Обратное": str(net.value(p, K.inverse)),
                    "Откуда": ", ".join(sorted(map(title, net.objects(p, K.fromGroup)))),
                    "Куда": ", ".join(sorted(map(title, net.objects(p, K.toGroup)))),
                    "Транзитивно": title(net.value(p, K.transitive)),
                }
                for p in rels
            ]
        )
        table(
            [
                {
                    "Понятие": title(v),
                    "Группа": title(net.value(v, K.group)),
                    "Определение": str(net.value(v, RDFS.comment) or ""),
                }
                for v in nodes
            ]
        )
        errors, notes = network.diagnostics(net)
        st.write(errors + notes or "Циклов, дубликатов, изолированных вершин и ошибок групп нет")


def input_fields(cls, prefix, item=None, prototype=False):
    raw = {}
    for p in kb.fields(cls):
        mode = str(g.value(p, K.inheritance))
        if g.value(p, K.ifNeeded) or (prototype and mode in ("U", "S")):
            continue
        shape = kb.shapes.value(None, SH.path, p)
        typ = kb.shapes.value(shape, SH.datatype) or kb.shapes.value(shape, SH["class"])
        current = kb.frames.value(item, p) if item else None
        default = kb.base.value(cls, p)
        if mode == "S" and default is not None:
            st.caption(title(p) + " · общее значение " + title(default))
            continue
        required = kb.shapes.value(shape, SH.minCount) and default is None and not prototype
        text = title(p) + (" *" if required else "")
        hint = (
            "При пустом поле наследуется " + title(default)
            if default is not None
            else "Пусто — значение неизвестно"
        )
        key = f"{prefix}_{short(item or cls)}_{short(p)}_{kb.version}"
        if typ == XSD.boolean:
            raw[p] = pick(text, [Literal(True), Literal(False)], current, key, True)
        elif typ in classes:
            choices = kb.objects(typ)
            if p == K.destination:
                choices = [x for x in choices if g.value(x, K.recommendation)]
            raw[p] = pick(text, choices, current, key, True)
        else:
            raw[p] = st.text_input(text, "" if current is None else str(current), key=key, help=hint)
    return raw


def convert(raw):
    result = {}
    for p, v in raw.items():
        if type(v) is str:
            result[p] = (
                (decimal(v) if g.value(p, RDFS.range) == XSD.decimal else Literal(v)) if v.strip() else None
            )
        else:
            result[p] = v
    return result


def create_form(cls, proposal, proto):
    text = "Создать класс" if proto else "Создать экземпляр"
    with st.expander(text, expanded=bool(proposal and proto)), st.form(f"new_{proto}_{cls}_{kb.version}"):
        st.write("Родитель · " + title(cls))
        code = st.text_input("ID класса" if proto else "ID экземпляра")
        name = (
            title(proposal) if proposal else st.text_input("Название класса" if proto else "Имя экземпляра")
        )
        children = []
        if proto:
            children = st.multiselect(
                "Переподчинить прямых потомков",
                sorted(kb.frames.subjects(RDFS.subClassOf, cls)),
                format_func=display,
            )
            st.caption("Можно задать новые значения по умолчанию")
        raw = input_fields(cls, "class" if proto else "new", prototype=proto)
        if st.form_submit_button(text):

            def create(x):
                x.create(identifier(code), name, cls, convert(raw), proto, proposal, children)

            change(
                text + " · " + code,
                create,
                page=1,
                cls=K[code] if proto else cls,
                frame=K[code],
                proposal=None,
            )


def frame_screen():
    cls = pick("Класс", sorted(classes, key=title), K.Variant, "cls")
    objects = kb.objects(cls)
    # У разных классов и после удаления разные наборы вариантов. Браузер
    # не должен оставлять название от предыдущего списка в поле выбора.
    selector = f"frame_{short(cls)}_{len(objects)}"
    focus = state.pop("frame", None)
    if focus in [cls] + objects:
        state[selector] = focus
    f = pick("Фрейм · класс или экземпляр", [cls] + objects, objects[0] if objects else cls, selector)
    with st.expander("Дерево AKO и экземпляры"):

        def tree(parent=None, depth=0):
            for c in sorted(classes, key=title):
                if kb.frames.value(c, RDFS.subClassOf) == parent:
                    yield "    " * depth + ("└ " if depth else "") + title(c)
                    yield from tree(c, depth + 1)

        st.code("\n".join(tree()), language=None)
        st.write(", ".join(map(title, objects)) or "Пока нет экземпляров")
    st.subheader(title(f))
    st.caption(
        f"Создан {g.value(f, K.created)} · изменил {g.value(f, K.author)} · "
        + " ← ".join(map(title, kb.chain(f)))
    )
    node = g.value(f, K.concept)
    if st.button("Показать в сети"):
        go(0, node=node, view="Соседи")
    parent = kb.frames.value(f, RDFS.subClassOf) if f in classes else kb.chain(f)[0]
    rows = [
        {
            "Слот": "AKO" if f in classes else "Экземпляр класса",
            "Значение": title(parent),
            "Тип": "фрейм",
            "Насл.": "U",
            "Источник": "при создании",
            "Демон": "—",
        }
    ]
    for p in kb.fields(kb.chain(f)[0]):
        origin = kb.origins.get((f, p))
        rows.append(
            {
                "Слот": title(p),
                "Значение": title(m.value(f, p)),
                "Тип": short(g.value(p, RDFS.range)).split("#")[-1],
                "Насл.": str(g.value(p, K.inheritance)),
                "Источник": title(origin) if origin else str(g.value(p, K.ifNeeded) or "—"),
                "Демон": ", ".join(
                    k
                    for a, k in [
                        (K.onAdded, "IF-ADDED"),
                        (K.onRemoved, "IF-REMOVED"),
                        (K.ifNeeded, "IF-NEEDED"),
                    ]
                    if g.value(p, a)
                ),
            }
        )
    for p in (
        K.firstScene,
        K.requirement,
        K.activity,
        K.outcome,
        K.nextScene,
        K.branchSlot,
        K.procedure,
        K.case,
        K.current,
    ):
        values = sorted(m.objects(f, p))
        if values or (p == K.nextScene and (f, RDF.type, K.Scene) in m):
            rows.append(
                {
                    "Слот": title(p),
                    "Значение": ", ".join(map(title, values)) or "Завершение",
                    "Тип": short(g.value(p, RDFS.range)).split("#")[-1],
                    "Насл.": "U",
                    "Источник": title(f),
                    "Демон": "—",
                }
            )
    table(rows)
    if rows:
        st.caption("U — своё значение · S — общее · R — диапазон SHACL · O — можно переопределить")
    with st.expander("Все свойства и выводы"):
        table(
            [
                {"Слот": title(p), "Значение": title(o), "Правило": short(kb.reasons.get((f, p, o), "—"))}
                for p, o in sorted(m.predicate_objects(f))
            ]
        )
    if kb.frames.value(f, K.created) and any(
        not g.value(p, K.ifNeeded) and (f not in classes or str(g.value(p, K.inheritance)) in ("O", "R"))
        for p in kb.fields(f)
    ):
        with (
            st.expander("Изменить слоты", expanded=f not in classes and bool(rows)),
            st.form("edit_" + short(f)),
        ):
            raw = input_fields(kb.chain(f)[0], "edit", f, f in classes)
            if st.form_submit_button("Сохранить слоты", disabled=not raw, type="primary"):
                change("Слоты " + title(f), lambda x: x.edit(f, convert(raw)))
    proposal = state.get("proposal")
    if proposal and (proposal, RDF.type, K.Concept) in net and not g.value(None, K.concept, proposal):
        st.info("Связать новый фрейм с понятием «" + title(proposal) + "»")
        if st.button("Отменить привязку"):
            del state.proposal
            st.rerun()
    else:
        proposal = None
    create_form(cls, proposal, False)
    create_form(cls, proposal, True)
    with st.expander("Граф фреймов", expanded=True):
        all_nodes = set(g.subjects(K.created, None))
        arcs = [
            (s, "AKO" if p == RDFS.subClassOf else "тип" if p == RDF.type else title(p), o)
            for s, p, o in m
            if s in all_nodes
            and o in all_nodes
            and (
                p == RDFS.subClassOf
                or (p == RDF.type and o == kb.chain(s)[0])
                or (p, RDF.type, OWL.ObjectProperty) in g
            )
        ]
        if not st.checkbox("Все фреймы"):
            all_nodes = {f} | {x for s, p, o in arcs if f in (s, o) for x in (s, o)} | set(kb.chain(f))
        graph(all_nodes, arcs, f, {c: "#d4efe8" for c in classes})
    with st.expander("SPARQL · варианты долга"):
        d = pick("Карточка долга", debts)
        if d:
            query(
                m,
                "SELECT ?вариант ?стратегия ?эффект WHERE { ?вариант :debt ?долг . ?вариант :strategy ?стратегия . OPTIONAL { ?вариант :effect ?эффект } }",
                {"долг": d},
            )
    if kb.frames.value(f, K.created):
        with st.expander("Удалить фрейм"):
            st.warning(f"Удаление «{title(f)}» ({short(f)}). Каскад затронет зависимые фреймы и их связи.")
            cascade = st.checkbox("Каскадное удаление", key="del" + short(f))
            if st.button("Удалить фрейм"):
                change(
                    "Удаление " + title(f),
                    lambda x: x.delete(f, cascade),
                    page=1,
                    cls=cls if f != cls else None,
                )


def results(d):
    st.success(sc.advice(kb, d))
    st.caption(
        f"Остаток {sc.number(m.value(d, K.balance))} ₽ · бюджет {sc.number(m.value(d, K.budget))} ₽ · E = p × R − C"
    )
    table(
        [
            {
                "Вариант": title(v),
                "p": sc.number(m.value(v, K.p)),
                "R, ₽": sc.number(m.value(v, K.amount)),
                "C, ₽": sc.number(m.value(v, K.cost)),
                "E, ₽": sc.number(m.value(v, K.effect)),
                "Допуск": "да" if m.value(v, K.allowed) else "нет",
            }
            for v in sorted(m.subjects(K.debt, d))
        ]
    )


def scenario_screen():
    flow = pick("Сценарий", sorted(kb.scenario.subjects(RDF.type, K.Scenario)), key="flow")
    run = sc.active(kb)
    current = kb.runs.value(run, K.current) if run else None
    finished = run and kb.runs.value(run, K.finished)
    d = kb.runs.value(run, K.case) if run else pick("Какой долг обработать?", debts, key="case")
    if run:
        st.caption(f"{title(run)} · {title(d)}")
    a, b, c, e = st.columns(4)
    if a.button("Запустить", disabled=bool(run or not d), type="primary"):
        change("Запуск " + title(d), lambda x: sc.start(x, flow, d))
    if b.button("Шаг", disabled=bool(not run or finished)):
        change("Шаг · " + title(current), sc.advance)
    if c.button("До конца", disabled=bool(not run or finished)):
        change("До конца", lambda x: sc.advance(x, True))
    if e.button("Сброс", disabled=not run):
        change("Сброс запуска", sc.reset)
    if run:
        st.info("Текущая сцена · " + sc.preview(kb))
        st.write(
            "**Предусловие**　"
            + str(g.value(current, K.requirement))
            + "　 **Действие**　"
            + str(g.value(current, K.activity))
        )
        st.caption("Результат · " + str(g.value(current, K.outcome)))
        if not finished and m.value(d, K.review):
            for v in sorted(m.subjects(K.debt, d)):
                if m.value(v, K.p) is None:
                    val = st.text_input("Уточните вероятность для " + title(v), key="ask" + short(v))
                    if st.button("Ответить", key="answer" + short(v)):
                        change("Ответ " + title(v), lambda x, v=v, val=val: x.edit(v, {K.p: decimal(val)}))
    steps = sc.history(kb)
    graph(
        set(options(K.Scene)),
        [(s, "", o) for s, o in kb.scenario.subject_objects(K.nextScene)],
        current,
        progress=[K[row["ID"]] for row in steps],
        future=sc.transition(kb)[0],
        vertical=True,
    )
    st.caption("Зелёный фон — пройдено · тёмный контур — текущая сцена · оранжевый — следующий шаг")
    if run:
        if finished:
            st.success(str(kb.runs.value(run, K.Finish)))
        st.subheader("Журнал шагов")
        for row in steps:
            st.write(f"**{row['Сцена']}**　{row['Результат']}")
            transition = row["Основание"] + (" → " + row["Переход"] if row["Переход"] != "—" else "")
            st.caption(" · ".join([transition, *row["Демоны"]]))
            for note in row.get("Пересмотр", []):
                st.caption("Переход пересмотрен · " + note)
        with st.expander("Слоты запуска"):
            table(
                [
                    {"Слот": title(p), "Значение": title(o)}
                    for p, o in sorted(kb.runs.predicate_objects(run))
                    if p != K.history
                ]
            )
        st.download_button("Скачать журнал", dump(steps), "scenario.json", "application/json")


def rule_editor(d):
    rules = sorted(kb.rules.subjects(RDF.type, K.Rule))
    table(
        [
            {
                "i": short(r),
                "Имя": title(r),
                "Q": title(g.value(r, K.scope)),
                "Приоритет": int(g.value(r, K.priority)),
                "Источник": title(g.value(r, K.source)),
            }
            for r in rules
        ]
    )
    r = pick("Карточка правила", rules, key="rule")
    if d:
        with st.expander("Почему правило сработало или нет?"):
            out = predicate(parts(g, r)[2])
            cls = g.value(out, K.forClass)
            subjects = [d] if (d, RDF.type, cls) in m else sorted(m.subjects(K.debt, d))
            for subject in subjects:
                matches = kb.engine.matches(m, r, subject)
                if not matches:
                    st.write(f"{title(subject)} · {kb.engine.failure(m, r, subject)}")
                for t, facts in matches.items():
                    winner = kb.reasons.get((subject, out, m.value(subject, out)))
                    result = "добавлено" if winner == r and t in m else "уступило " + short(winner)
                    st.write(f"{title(subject)} · {fact(t)} · {result}")
                    st.caption(" · ".join(facts))
    add = st.checkbox("Новое правило", key="editor_new")
    key = "add" if add else short(r) + str(kb.version)
    code = (
        st.text_input(
            "ID правила", next(f"R{i:02}" for i in range(1, len(rules) + 2) if K[f"R{i:02}"] not in rules)
        )
        if add
        else short(r)
    )
    p, a, b = (
        ("?d :balance ?b", "?d :budget ?c . FILTER(?c < 100)", "?d :notice true") if add else parts(g, r)
    )
    name = st.text_input("Название правила", "Малый бюджет" if add else title(r), key="name" + key)
    scope = pick(
        "Q · сфера",
        sorted(kb.scenario.subjects(RDF.type, K.Scenario)),
        g.value(r, K.scope),
        key="scope" + key,
    )
    source = pick(
        "Источник в сети",
        sorted(net.subjects(K.group, K.Policy)),
        K.nCap if add else g.value(r, K.source),
        key="src" + key,
    )
    p = st.text_input("P · применимость", p, key="p" + key).strip()
    a = st.text_area("A · условия", a, key="a" + key).strip()
    b = st.text_input("B · заключение", b, key="b" + key).strip()
    priority = st.number_input(
        "Приоритет", 0, 10000, 5 if add else int(g.value(r, K.priority)), key="pri" + key
    )
    if st.button("Показать источник в сети"):
        go(0, node=source, view="Соседи")
    st.caption("N · log_event — записать применение правила в трассу")
    st.code(core(p, a, b), language="sparql")
    with st.expander("Шаблон и доступные слоты"):
        st.write(
            "P — одна тройка. В A разделяйте тройки через « . », в конце допустим FILTER. Для отрицания используйте «! ?v :known true». В B — одна тройка с выводимым слотом."
        )
        table(
            [
                {"Слот": short(s), "Название": title(s), "В B": "да" if g.value(s, K.output) else "—"}
                for s in sorted(g.subjects(RDFS.range, None))
            ]
        )

    def modify(x):
        rid = identifier(code)
        if add:
            x.unique(rid)
        put_rule(x.rules, rid, name, source, scope, priority, p, a, b)

    try:
        draft = Knowledge(previous=kb)
        modify(draft)
        engine = Engine(draft.g)
        conflicts = [v for v in engine.producers[predicate(b)] if v != K[code]]
        if conflicts:
            st.warning(
                "Возможен конфликт по "
                + short(predicate(b))
                + " с "
                + ", ".join(f"{short(v)} ({g.value(v, K.priority)})" for v in conflicts)
                + ". Выше приоритет, затем меньше ID."
            )
        st.caption("Синтаксис SPARQL и ссылки проверены")
        if st.button("Сохранить правило", type="primary"):
            change("Правило " + code, modify, page=3, rule=K[code], editor_new=False)
    except ValueError as exc:
        st.error(str(exc))


def rules_screen():
    d = pick("Долг для вывода", debts, key="debt")
    if d:
        results(d)
        if st.button("Прямой вывод"):
            change("Прямой вывод", lambda x: None)
        with st.expander("Как получено?"):
            by_fact = {
                t: (row["правило"], inputs) for row in kb.trace[:-1] for t, inputs in row["добавлено"].items()
            }
            for v in m.subjects(K.debt, d):
                if m.value(v, K.effect) is not None:
                    by_fact[fact((v, K.effect, m.value(v, K.effect)))] = (
                        "IF-NEEDED · p × R − C",
                        [
                            fact((v, slot, m.value(v, slot)))
                            for slot in sorted(g.objects(K.effect, K.depends))
                        ],
                    )
            seen = set()

            def explain(key, depth=0):
                if key in seen:
                    return
                seen.add(key)
                if key.startswith(("нет ", "FILTER ")):
                    yield "  " * depth + key
                    return
                rule, inputs = by_fact.get(key, ("данные", []))
                yield "  " * depth + key + " ← " + rule
                for item in inputs:
                    yield from explain(item, depth + 1)

            subjects = {d, *m.subjects(K.debt, d)}
            conclusions = sorted((t for t in kb.reasons if t[0] in subjects), key=fact)
            route = (d, K.route, m.value(d, K.route))
            selected = st.selectbox(
                "Объяснить заключение",
                conclusions,
                index=conclusions.index(route),
                format_func=lambda t: (
                    f"{title(t[0])} · {title(t[1])} = {title(t[2])} ({short(kb.reasons[t])})"
                ),
            )
            key = fact(selected)
            st.code("\n".join(explain(key)), language=None)
            for cycle in kb.trace[:-1]:
                for item in cycle["конфликты"]:
                    if item.split()[0] in {short(s) for s in subjects}:
                        st.info(cycle["правило"] + " · " + item)
            st.json(kb.trace, expanded=False)
        st.download_button("Выгрузить трассу", dump(kb.trace), "forward.json", "application/json")
        with st.expander("Обратный вывод"):
            target = pick(
                "Гипотеза · рекомендовать вариант", sorted(m.subjects(K.debt, d)), key=f"hypothesis_{d}"
            )
            goal = (d, K.winner, target)
            if st.button("Проверить гипотезу", disabled=not target):
                state.proof = kb.engine.backward(kb.base, goal)
            if "proof" in state and state.proof[0]["цель"] == fact(goal):
                proof, questions = state.proof
                st.info(proof["результат"])
                for v, p in questions:
                    name = title(v) + " · " + title(p)
                    key = "back" + short(v) + short(p)
                    if g.value(p, RDFS.range) == XSD.boolean:
                        val = pick(name, [Literal(True), Literal(False)], key=key, blank=True)
                    else:
                        val = st.text_input(name, key=key)
                    st.caption(
                        f"Зачем? Чтобы проверить выбор «{title(target)}», нужно знать «{title(p)}» для «{title(v)}»."
                    )
                    if st.button("Записать ответ", key="answer" + short(v) + short(p), disabled=val is None):
                        change(
                            "Ответ на подцель",
                            lambda x, v=v, p=p, val=val: x.edit(v, convert({p: val})),
                            recheck=goal,
                        )
                st.code("\n".join(proof["подцели"]), language=None)
                st.json(proof["проверка"], expanded=False)
                st.download_button("Скачать доказательство", dump(proof), "backward.json", "application/json")
    st.subheader("Продукции")
    with st.expander("Зависимости правил"):
        arcs = [
            (r, short(predicate(t)), consumer)
            for consumer, info in kb.engine.rules.items()
            for t in info[0]
            for r in kb.engine.producers.get(predicate(t), [])
        ]
        graph(set(kb.engine.rules), arcs)
    rule_editor(d)


def panel():
    st.subheader("Что изменилось")
    if state.get("failure"):
        st.error("Отказ · " + state.failure)
        st.caption("Шаги 2–7 не выполнены. Ниже последнее сохранение.")
    if kb.change:
        st.caption(f"№ {kb.version} · {kb.change['действие']}")
        for name, rows in kb.change["шаги"].items():
            st.markdown("**" + name + "**")
            if rows:
                with st.container(height=154 if len(rows) > 4 or sum(map(len, rows)) > 420 else "content"):
                    for row in rows:
                        st.text(row)
            else:
                st.caption("Нет изменений")
    else:
        st.caption("Открыт учебный набор. Измените данные, чтобы увидеть семь шагов перестроения.")
        st.write(f"**{len(options(K.Concept))}** понятий　 **{len(network.edges(net))}** связей")
        st.write(f"**{len(classes)}** классов　 **{len(kb.engine.rules)}** правила")
        st.success("Словарь и SHACL пройдены")
    with st.expander("Расхождения моделей"):
        st.write(list(network.discrepancies(g)) or "Не обнаружены")
    with st.expander("История изменений"):
        entries = versions(ROOT)
        if entries:
            path = st.selectbox("Версия", entries[::-1], format_func=lambda x: x.name)
            st.json(json.loads((path / "change.json").read_text()), expanded=False)
        else:
            st.caption("Сохранений пока нет")
    with st.expander("Восстановить демо"):
        confirm = st.checkbox("Заменить текущие данные учебным набором")
        if st.button("Восстановить", disabled=not confirm):
            change("Восстановление демо", restore=True, page=0, node=K.nVariant, proposal=None)


if "jump" in state:
    state.page = PAGES[state.pop("jump")]
    for k, v in state.pop("focus").items():
        if v is None:
            state.pop(k, None)
        else:
            state[k] = v
st.html("""<style>
@media(min-width: 800px) {
  [data-testid="stMainBlockContainer"] {padding-top: 4.3rem}
  [data-testid="stColumn"]:has(.st-key-changes) {position: sticky; top: 4rem; align-self: flex-start; max-height: calc(100vh - 5rem); overflow-y: auto}
}
</style>""")
st.title("Выбор стратегии взыскания")
st.caption(
    "БАЗА ЗНАНИЙ　 /　 30 ДНЕЙ　 /　 Учебный черновик для самостоятельной проверки"
)
page = st.radio("Раздел", PAGES, horizontal=True, key="page", label_visibility="collapsed")
main, side = st.columns([2.6, 1], gap="large")
with main:
    [network_screen, frame_screen, scenario_screen, rules_screen][PAGES.index(page)]()
with side, st.container(border=True, key="changes"):
    panel()
