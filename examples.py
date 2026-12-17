"""Воспроизвести демонстрационные трассы без обращения к рабочим снимкам."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from inference import K, short
from model import commit, decimal, load
from network import search
from scenario import advance, history, start


def collect(root):
    kb = load(root)
    goal = (K.D01, K.winner, K.V1Call)
    result = {"forward": kb.trace, "backward": kb.engine.backward(kb.base, goal)[0]}
    walks = []
    for a, b in [(K.nAgent, K.nGoal), (K.nD01, K.nCost), (K.nReviewer, K.nSms)]:
        for dfs in (False, True):
            order, path = search(kb.network, a, b, depth=dfs)
            walks.append(
                {
                    "от": short(a),
                    "до": short(b),
                    "поиск": "DFS" if dfs else "BFS",
                    "посещено": len(order),
                    "порядок": list(map(short, order)),
                    "путь": list(map(short, path)),
                }
            )
    result["search"] = walks
    kb = commit(root, kb, "Запуск", lambda x: start(x, K.Flow, K.D01))
    for _ in range(4):
        kb = commit(root, kb, "Шаг", advance)
    kb = commit(root, kb, "Вероятность звонка 0,15", lambda x: x.edit(K.V1Call, {K.p: decimal("0.15")}))
    result["change"] = kb.change
    kb = commit(root, kb, "До конца", lambda x: advance(x, True))
    result["scenario"] = history(kb)
    kb = commit(root, kb, "Неизвестная вероятность", lambda x: x.edit(K.V1Call, {K.p: None}))
    result["unknown"] = kb.engine.backward(kb.base, goal)[0]
    return result


if __name__ == "__main__":
    folder = Path(__file__).parent / "traces"
    folder.mkdir(exist_ok=True)
    with TemporaryDirectory() as tmp:
        for name, value in collect(Path(tmp)).items():
            (folder / f"{name}.json").write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
