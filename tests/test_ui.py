from pathlib import Path

import pytest
from rdflib import RDF, RDFS, Literal
from streamlit.testing.v1 import AppTest

import scenario as sc
from inference import K
from model import load

APP = Path(__file__).parents[1] / "app.py"


@pytest.fixture
def ui(tmp_path, monkeypatch):
    monkeypatch.setenv("KB_DATA", str(tmp_path))
    return check(AppTest.from_file(str(APP), default_timeout=30).run())


def check(at):
    assert not at.exception, [e.message for e in at.exception]
    return at


def page(at, i):
    return check(at.radio(key="page").set_value(at.radio(key="page").options[i]).run())


def find(items, name):
    return next(w for w in items if w.label == name)


def click(at, name, error=False):
    check(find(at.button, name).click().run())
    if not error:
        assert not at.error, [e.value for e in at.error]
    else:
        assert at.error
    return at.session_state.kb


def fill(at, name, val):
    find(at.text_input, name).set_value(val)


def test_running_edit(ui, tmp_path):
    page(ui, 2)
    click(ui, "Запустить")
    for _ in range(4):
        k = click(ui, "Шаг")
    assert sc.transition(k)[0] == K.Voice
    page(ui, 1)
    find(ui.selectbox, "Фрейм · класс или экземпляр").select(K.V1Call).run()
    fill(ui, "Вероятность p", "0,15")
    k = click(ui, "Сохранить слоты")
    assert sc.transition(k)[0] == K.Message
    assert "995 ₽" in sc.advice(k, K.D01)
    assert len(k.change["шаги"]) == 7
    assert "− D01 winner V1Call" in str(k.change)
    assert "6в. Звонок" in str(k.change) and "6б. SMS" in str(k.change)
    fill(ui, "Вероятность p", "1.2")
    click(ui, "Сохранить слоты", True)
    assert "максимум 1" in str(ui.error[0].value)
    reloaded = load(tmp_path)
    assert sc.transition(reloaded)[0] == K.Message
    assert reloaded.version == k.version
    page(ui, 2)
    k = click(ui, "До конца")
    assert len(sc.history(k)) == 6
    assert sc.history(k)[-1]["ID"] == "Message"
    assert not sc.active(click(ui, "Сброс"))


def test_new_entity_and_cascade(ui, tmp_path):
    ui.selectbox(key="node").select(K.nActive).run()
    fill(ui, "ID вершины", "LetterConcept")
    fill(ui, "Название вершины", "Почтовое письмо")
    k = click(ui, "Добавить вершину")
    assert (K.LetterConcept, K.isa, K.nActive) in k.network
    find(ui.selectbox, "Тип связи").select(K.uses)
    find(ui.selectbox, "Цель связи").select(K.nWorkstation)
    click(ui, "Добавить связь")
    click(ui, "Создать фрейм для вершины")
    fill(ui, "ID класса", "Letter")
    k = click(ui, "Создать класс")
    assert (K.Letter, RDFS.subClassOf, K.Active) in k.frames
    fill(ui, "ID экземпляра", "Post")
    fill(ui, "Имя экземпляра", "Письмо А")
    click(ui, "Создать экземпляр", True)
    assert "обязательный слот" in ui.error[0].value
    find(ui.selectbox, "Ветка рекомендации *").select(K.Other)
    k = click(ui, "Создать экземпляр")
    assert (K.Post, RDF.type, K.Strategy) in k.derived
    assert (K.Letter, K.linkuses, K.Workstation) in k.derived
    click(ui, "Показать в сети")
    assert ui.selectbox(key="node").value == K.nPost
    click(ui, "Открыть фрейм")
    ui.selectbox(key="cls").select(K.Variant).run()
    fill(ui, "ID экземпляра", "Offer")
    fill(ui, "Имя экземпляра", "Д-01 · Письмо")
    ver = ui.session_state.kb.version
    for p, v in [("debt", K.D01), ("strategy", K.Post), ("available", Literal(True))]:
        ui.selectbox(key=f"new_Variant_{p}_{ver}").select(v)
    for p, v in [("p", "0.7"), ("cost", "50"), ("amount", "10000")]:
        ui.text_input(key=f"new_Variant_{p}_{ver}").set_value(v)
    k = click(ui, "Создать экземпляр")
    assert k.memory.value(K.D01, K.winner) == K.Offer
    ui.selectbox(key="cls").select(K.Letter).run()
    find(ui.selectbox, "Фрейм · класс или экземпляр").select(K.Post).run()
    click(ui, "Удалить фрейм", True)
    assert "Offer" in ui.error[0].value
    find(ui.checkbox, "Каскадное удаление").check()
    k = click(ui, "Удалить фрейм")
    assert k.memory.value(K.D01, K.winner) == K.V1Call
    assert not load(tmp_path).frames.value(K.Offer, K.created)


def test_insert_class_and_rule(ui, tmp_path):
    page(ui, 1)
    ui.selectbox(key="cls").select(K.Debt).run()
    fill(ui, "ID класса", "Secured")
    fill(ui, "Название класса", "Обеспеченный долг")
    ui.multiselect[0].set_value([K.Overdue])
    ui.text_input(key="class_Debt_budget_0").set_value("320")
    k = click(ui, "Создать класс")
    assert (K.Overdue, RDFS.subClassOf, K.Secured) in k.frames
    assert (K.nOverdue, K.isa, K.nSecured) in k.network
    assert k.origins[K.Overdue, K.budget] == K.Secured
    assert (K.D01, RDF.type, K.Secured) in k.derived
    page(ui, 3)
    ui.checkbox(key="editor_new").check().run()
    ui.text_area[0].set_value("?d :unknown ?c").run()
    assert "Неизвестный слот" in ui.error[0].value
    ui.text_area[0].set_value("?d :budget ?c . FILTER(?c < 100)").run()
    k = click(ui, "Сохранить правило")
    assert k.reasons[K.D02, K.notice, Literal(True)] == K.R23
    assert not k.memory.value(K.D01, K.notice)
    assert ui.selectbox(key="rule").value == K.R23
    ui.text_area[0].set_value("?d :budget ?c . FILTER(?c > 100)").run()
    k = click(ui, "Сохранить правило")
    assert k.memory.value(K.D01, K.notice) and not k.memory.value(K.D02, K.notice)
    assert load(tmp_path).memory.value(K.D01, K.notice)
    find(ui.checkbox, "Заменить текущие данные учебным набором").check().run()
    k = click(ui, "Восстановить")
    assert K.R23 not in k.engine.rules and not k.frames.value(K.Secured, K.created)


def test_unknown_and_proof(ui):
    page(ui, 1)
    fill(ui, "Вероятность p", "")
    k = click(ui, "Сохранить слоты")
    assert k.memory.value(K.D01, K.route) == K.Manual
    page(ui, 2)
    click(ui, "Запустить")
    k = click(ui, "До конца")
    assert sc.history(k)[-1]["ID"] == "Manual"
    page(ui, 3)
    click(ui, "Проверить гипотезу")
    assert ui.session_state.proof[1] == [(K.V1Call, K.p)]
    ui.text_input(key="backV1Callp").set_value("0.3")
    k = click(ui, "Записать ответ")
    assert k.memory.value(K.D01, K.winner) == K.V1Call
    click(ui, "Проверить гипотезу")
    assert ui.session_state.proof[0]["результат"] == "Подтверждена"
    click(ui, "Прямой вывод")


def test_network_views(ui):
    find(ui.selectbox, "Вид сети").select("Поиск пути").run()
    assert any("Посещено" in item.value for item in ui.caption)
    find(ui.radio, "Обход").set_value("DFS · в глубину").run()
    assert any("Посещено" in item.value for item in ui.caption)
    find(ui.selectbox, "Вид сети").select("Фильтр").run()
    find(ui.multiselect, "Группы").set_value([K.Process])
    find(ui.multiselect, "Отношения").set_value([K.before])
    check(ui.run())
    assert any("5 связей" in item.value for item in ui.caption)
    find(ui.selectbox, "Вид сети").select("Вся сеть").run()
    assert any("148 связей" in item.value for item in ui.caption)
    page(ui, 1)
    find(ui.checkbox, "Все фреймы").check().run()
    check(ui)


def test_dialog_and_conflict(ui):
    page(ui, 1)
    fill(ui, "Вероятность p", "")
    click(ui, "Сохранить слоты")
    page(ui, 2)
    click(ui, "Запустить")
    ui.text_input(key="askV1Call").set_value("0.3")
    k = click(ui, "Ответить")
    assert k.memory.value(K.D01, K.winner) == K.V1Call
    page(ui, 3)
    ui.selectbox(key="rule").select(K.R19).run()
    assert any("R20" in x.value for x in ui.warning)
    find(ui.number_input, "Приоритет").set_value(12)
    k = click(ui, "Сохранить правило")
    assert k.memory.value(K.D01, K.route) == K.Observe


def test_selector_and_rule_explanation(ui):
    page(ui, 1)
    for cls in (K.Debt, K.Active, K.Variant, K.Scene):
        check(ui.selectbox(key="cls").select(cls).run())
        item = find(ui.selectbox, "Фрейм · класс или экземпляр").value
        assert item in ui.session_state.kb.objects(cls)
        assert any(w.value == str(ui.session_state.kb.g.value(item, RDFS.label)) for w in ui.subheader)
    page(ui, 3)
    ui.selectbox(key="debt").select(K.D02).run()
    check(ui.selectbox(key="rule").select(K.R05).run())
    assert any("200.0 <= 20.0" in x.value for x in ui.markdown)
    assert find(ui.selectbox, "Объяснить заключение").value == (K.D02, K.route, K.Observe)
    assert not any("D01 winner" in x.value for x in ui.info)
