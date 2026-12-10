"""Основание правки в настоящем DOM и API на маленькой самостоятельной SQLite-базе."""

import json
import os
import shutil
import subprocess
from contextlib import closing
from pathlib import Path

import pytest

from db import api, edit, store

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def editor_db(tmp_path, monkeypatch):
    """Схема проекта и одна игра; рабочая БД и сохранённые копии не нужны."""
    path = tmp_path / "editor.db"
    with closing(store.connect(path)) as connection:
        connection.executescript((ROOT / "db/schema.sql").read_text(encoding="utf-8"))
        connection.execute("insert into disciplines(id,slug,name) values (1,'soccer','Футбол')")
        connection.execute("insert into tournaments(id,discipline_id,season,kind,name) "
                           "values (1,1,'2024','league','Тестовый турнир')")
        connection.execute("insert into stages(id,tournament_id,name,order_index) values (1,1,'Группа',0)")
        connection.execute("insert into matches(id,tournament_id,stage_id,row_set,source,source_ref) "
                           "values (1,1,1,'catalog','test','editor-1')")
        for index, name, score in ((0, "Игрок А", 3), (1, "Игрок Б", 1)):
            number = index + 1
            connection.execute("insert into players(id,slug,nick) values (?,?,?)",
                               (number, f"editor-{number}", name))
            connection.execute("insert into match_sides(id,match_id,side_index,label,score,outcome) "
                               "values (?,1,?,?,?,?)", (number, index, name, score, "win" if index == 0 else "loss"))
            connection.execute("insert into side_players(id,side_id,player_id) values (?,?,?)",
                               (number, number, number))
        connection.commit()

    def snapshot(target):
        with closing(edit.connect(target)) as connection:
            rows = [api.match_row(connection, mid) for (mid,) in connection.execute("select id from matches")]
        return {"view": {"matches": rows}, "history": {}}

    monkeypatch.setattr(api, "snapshot", snapshot)
    return path


def run_editor(scenario, path, tmp_path):
    """Node guard действует и в обычном ROOT, и в штатной --clean-tree копии."""
    node = shutil.which("node")
    if not node:
        pytest.skip("для проверки редактора нужен Node.js")
    environment = {**os.environ, "NST_TEST_NODE_ROOT": str(ROOT)}
    command = [node, "--no-global-search-paths", "--require", str(ROOT / "tests/node_runtime_guard.cjs"),
               str(ROOT / "tests/editor_expect.cjs"), scenario]
    trace, result = [], None
    with (tmp_path / "node-stderr.log").open("w+", encoding="utf-8") as errors:
        process = subprocess.Popen(command, cwd=ROOT, env=environment, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=errors, text=True, encoding="utf-8")
        try:
            for line in process.stdout:
                message = json.loads(line)
                kind = message["kind"]
                status = 200
                if kind == "fetch":
                    body = message["body"]
                    try:
                        if message["path"] == "/api/state":
                            answer = {"ok": True, "revision": api.revision(path), "matches": 1,
                                      "corrections_live": 0, "manual": 0, "queue": 0}
                        elif message["path"] == "/api/publish":
                            answer = {"ok": True, "requests": []}
                        elif message["path"] == "/api/locate":
                            with closing(edit.connect(path)) as connection:
                                answer = {"ok": True, "candidates": [api.match_row(connection, 1)]}
                        elif message["path"] == "/api/log":
                            answer = {"ok": True, "entries": api.journal_entries(db_path=path)}
                        elif message["path"] == "/api/edit":
                            answer = api.mutate(body["operation"], body["args"], "тестовый редактор",
                                                persist=body["persist"], expect=body.get("expect"), db_path=path)
                        else:
                            raise AssertionError(f"Неожиданный путь: {message['path']}")
                    except edit.EditError as error:
                        answer, status = {"ok": False, "error": str(error)}, 409
                    trace.append({"request": message, "answer": answer, "status": status})
                elif kind == "concurrent":
                    answer = api.mutate("set-score", {"match_id": 1, "s1": 9, "s2": 4}, "другой редактор",
                                        persist=True, expect=api.revision(path), db_path=path)
                    trace.append({"concurrent": answer})
                elif kind == "done":
                    result, answer = message, {"ok": True}
                else:
                    raise AssertionError(f"Неожиданное сообщение: {kind}")
                process.stdin.write(json.dumps({"status": status, "answer": answer}) + "\n")
                process.stdin.flush()
            code = process.wait(timeout=10)
            errors.seek(0)
            assert code == 0, errors.read()
            assert result is not None, "Node не вернул результат DOM-пробы"
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            process.stdin.close()
            process.stdout.close()
    (tmp_path / "api-trace.json").write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
    return result, trace


@pytest.mark.parametrize("scenario", ["stable", "concurrent", "without-preview", "changed-form",
                                    "changed-back", "changed-without-event", "different-operation", "reopened-panel"])
def test_preview_binds_operation_form_and_revision(scenario, editor_db, tmp_path):
    result, trace = run_editor(scenario, editor_db, tmp_path)
    edits = [entry for entry in trace if entry.get("request", {}).get("path") == "/api/edit"]
    previews = [entry for entry in edits if not entry["request"]["body"]["persist"]]
    writes = [entry for entry in edits if entry["request"]["body"]["persist"]]
    points = {point["label"]: point for point in result["checkpoints"]}
    if scenario == "stable":
        assert len(writes) == 1
        assert writes[0]["status"] == 200
        assert points["повтор успешной записи"]["writes"] == 1
    elif scenario == "concurrent":
        assert len(writes) == 2
        assert writes[0]["status"] == 409
        assert "изменилась с момента" in writes[0]["answer"]["error"]
        assert points["повтор после отказа"]["writes"] == 1
        assert writes[1]["status"] == 200
        assert writes[0]["request"]["body"]["expect"] != writes[1]["request"]["body"]["expect"]
    elif scenario == "changed-form":
        assert points["первая запись"]["writes"] == 0
        assert len(writes) == 1 and writes[0]["status"] == 200
        assert writes[0]["request"]["body"]["args"]["s1"] == 8
    else:
        assert not writes, "Недействительный предпросмотр не разрешает отправить persist"
        assert "предпросмотр" in points["первая запись"]["status"]
    for write, preview in zip(writes, previews, strict=scenario in ("stable", "concurrent")):
        if scenario != "changed-form":
            assert write["request"]["body"]["expect"] == preview["answer"]["revision"]
    with closing(edit.connect(editor_db)) as connection:
        row = api.match_row(connection, 1)
        expected = [8, 2] if scenario == "changed-form" else [7, 2] if writes else [3, 1]
        assert [side["score"] for side in row["sides"]] == expected


@pytest.mark.parametrize("scenario", ["direct-video", "direct-video-conflict", "direct-drop",
                                    "direct-undo", "direct-undo-conflict"])
def test_actions_without_preview_buttons_use_read_revision(scenario, editor_db, tmp_path):
    result, trace = run_editor(scenario, editor_db, tmp_path)
    edits = [entry for entry in trace if entry.get("request", {}).get("path") == "/api/edit"]
    writes = [entry for entry in edits if entry["request"]["body"]["persist"]]
    for entry in writes:
        assert entry["request"]["body"]["expect"], "Запись без основания запрещена"
    with closing(edit.connect(editor_db)) as connection:
        row = api.match_row(connection, 1)
    if scenario == "direct-video":
        assert len(writes) == 2 and all(entry["status"] == 200 for entry in writes)
        assert len(row["links"]) == 2
        assert writes[1]["request"]["body"]["expect"] == writes[0]["answer"]["revision_after"]
    elif scenario.endswith("conflict"):
        attempt = writes[-1]
        assert attempt["status"] == 409
        concurrent = next(entry["concurrent"] for entry in trace if "concurrent" in entry)
        assert attempt["request"]["body"]["expect"] != concurrent["revision_after"]
        assert result["checkpoints"][0]["writes"] == result["checkpoints"][1]["writes"]
        assert [side["score"] for side in row["sides"]] == [9, 4]
        if scenario == "direct-video-conflict":
            assert not row["links"]
    elif scenario == "direct-drop":
        assert len(writes) == 1 and writes[0]["status"] == 200
        assert row is None
    else:
        assert len(writes) == 2 and all(entry["status"] == 200 for entry in writes)
        assert writes[1]["request"]["body"]["operation"] == "undo"
        assert [side["score"] for side in row["sides"]] == [3, 1]
