# Сборка и выкладка Альманаха на VPS

Публичный сайт — [almanac.nekketsu.site](https://almanac.nekketsu.site/). С 29 ноября 2026 года его обслуживает VPS. Push в Git сохраняет изменения в репозитории. Выкладка на VPS запускается отдельно.

| Компонент | Где находится |
|---|---|
| Исходники и сборки | `/opt/nst-almanac/releases/<коммит>/` |
| Python 3.12 и зависимости | `/opt/nst-almanac/venv/bin/python` |
| Публичная статика | `deploy/` внутри активного релиза |
| HTTPS и маршрутизация `/api/*` | Caddy, `/etc/caddy/Caddyfile` |
| API редактора | `nst-almanac-api.service`, слушает `127.0.0.1:8090` |
| Строка PostgreSQL и токен редактора | `/etc/nst-almanac/api.env`, права `0600`, владелец root |

Для сборки статических страниц нужен согласованный SQLite-срез. Публичный редактор хранит правки в PostgreSQL; hosted API не требует SQLite при запуске. Статические страницы отражают срез на момент последней сборки.

## Уточнение для нового сборщика от 11 декабря 2026 года

После фиксации реализации `PLAN.md` верхнеуровневая сборка работает на отдельной
копии исходников и согласованном SQLite-снимке. Генераторы меняют только эту копию;
корневые HTML и исходная база больше не обновляются как побочный эффект сборки.
Проверять результат следует в подготовленном каталоге, указанном командой.

Подготовка без переключения `deploy/`:

```powershell
python -B build_all.py --from-store --offline --prepare-only --db "<проверенный SQLite-срез>" --output "<каталог релиза>/deploy"
```

Команда сохраняет соседний `.deploy-ready-*` с `.nst-release-manifest.json`:
идентификатором кода, смысловыми отпечатками данных и SHA-256 каждого публичного
файла. Открывайте этот каталог через локальный HTTP и проверяйте его целиком.
`--offline` отключает сеть и чтение секретов генераторами; отдельный `sync pull`
из PostgreSQL выполняется до этой команды по существующей процедуре ниже.

Продвижение уже проверенного комплекта и откат локального каталога:

```powershell
python -B build_all.py --output "<каталог релиза>/deploy" --promote "<соседний .deploy-ready-каталог>"
python -B build_all.py --output "<каталог релиза>/deploy" --rollback "<соседний .deploy-previous-каталог>"
```

При первом переходе со старого `deploy/` без манифеста продвижение требует явного
`--allow-legacy-deploy`; предыдущий комплект сохраняется полностью. На VPS
переключение Caddy/systemd остаётся отдельной операцией по инструкции ниже.

Hosted API больше не читает SQLite при импорте аналитики. PostgreSQL-preview
получает единый снимок через серверное соединение и не требует предварительного
`sync pull`. Локальный SQLite всё ещё нужен для построения статических страниц.

Проверки на свежих тестовых носителях не подтверждают состояние production:
подготовленный из такой fixture кандидат предназначен для приёмки кода.
Публикационный комплект требует согласованного среза реальных редакторских данных.
При откате кода ACME учитывайте новые записи журнала `roster_links`: старый
`db/edit.py` не умеет их восстанавливать, поэтому код и журнал должны быть совместимы.

## Локальная сборка

Из корня проекта в Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe build_all.py
.\.venv\Scripts\python.exe -m http.server 8000 --directory deploy
```

Результат открывается на [localhost:8000](http://localhost:8000/). Для просмотра готовых страниц этого достаточно. Если в `data/nst.db` есть локальные правки или ручной импорт, сделайте резервную копию и используйте `build_all.py --from-store`. Обычная сборка обновляет базу из исходников. `build.bat` запускает обычную сборку.

Node нужен при изменении исходников WYSIWYG-админки. Тогда сначала выполните `npm ci`, `npm test` и `npm run build` в `wiki/admin`, затем запустите общую сборку. В остальных случаях сборка использует готовые файлы админки из Git.

## Подготовка релиза на VPS

Выполняйте через SSH или VNC под root. Укажите полный хеш коммита, который уже доступен в исходном репозитории. Пока источником релизов служит GitHub.

```bash
set -e
umask 022
base=/opt/nst-almanac
py="$base/venv/bin/python"
repo=https://github.com/Aeris908/NST_almanac.git
commit='<полный SHA коммита>'
release="$base/releases/$commit"

test ! -e "$release"
git clone --no-checkout "$repo" "$release"
cd "$release"
git checkout --detach "$commit"
test "$(git rev-parse HEAD)" = "$commit"
"$py" -m pip check

"$py" db/build_db.py
"$py" db/import_stores.py
```

Если менялись зависимости, создайте и проверьте новое виртуальное окружение отдельно. Общее окружение использует работающий API, поэтому обновлять его на месте во время выкладки не следует. Для релиза с новым окружением укажите его Python и в `ExecStart` службы.

Для публикации правок, сделанных на сайте, загрузите PostgreSQL в SQLite **нового** релиза. `pull` читает PostgreSQL в транзакции только для чтения и заменяет данные в SQLite. Резервная копия ниже относится к новой SQLite, а API продолжает работать с текущим релизом.

```bash
cp -p data/nst.db data/nst.before-pull.db
systemd-run --wait --pipe --collect \
  --property=EnvironmentFile=/etc/nst-almanac/api.env \
  --working-directory="$release" "$py" db/sync.py pull
"$py" db/validate.py
"$py" db/import_acme_basketball.py
"$py" db/validate.py
# После согласованной миграции ACME на той же базе, что использует API:
systemd-run --wait --pipe --collect \
  --property=EnvironmentFile=/etc/nst-almanac/api.env \
  --working-directory="$release" /usr/bin/env -u VERCEL NST_EDITOR_API=. \
  "$py" build_all.py --from-store --with-acme-edits
```

При ошибке `pull` остановите выкладку и разберите расхождение. `db/sync.py push` полностью заменяет таблицы PostgreSQL данными из SQLite, поэтому для обычной сборки его не запускают. Если релиз включает локальные изменения данных, которых ещё нет в PostgreSQL, сначала определите, как перенести эти изменения без потери серверных правок.

ACME-носитель хранится в Git в `data/acme_basketball.json` и пока не синхронизируется с PostgreSQL. Поэтому после `pull` новый релиз отдельно и идемпотентно запускает `db/import_acme_basketball.py`, затем повторно проверяет базу и собирает статику. Этот шаг меняет только SQLite нового релиза: серверные правки редактора в PostgreSQL не перезаписываются.

Перед первой выкладкой с ACME отдельно согласуйте резервную копию и миграцию по [инструкции редактора](acme-editor.md). Проверьте совпадение целевой базы API и сборки (`NST_DB_PATH` имеет приоритет над `NST_POSTGRES_URL`), наличие отдельного токена и права чтения истории и каталога. Не используйте `push` для публикации. Проверьте `/acme-editor.html` и `/api/acme/items?kind=match`: без токена и с общим токеном API отвечает `401`, с отдельным токеном — `200`. Просмотрите журнал сборки на пропущенные устаревшие правки, проверьте опубликованные протоколы и сетки до переключения.

Перед переключением проверьте, что в новом `deploy/` открываются главная, летопись, очередь и вики. Его можно посмотреть локально через `python -m http.server`. Проверьте опубликованные статьи: сборка создаёт их из опубликованных ревизий в выбранном срезе базы.

## Переключение публичного сайта

Запишите текущий каталог API и сохраните копию конфигурации Caddy. Следующий фрагмент продолжает shell-сессию из предыдущего раздела.

```bash
old_release=$(systemctl show -p WorkingDirectory --value nst-almanac-api)
test -n "$old_release"
backup="/etc/caddy/Caddyfile.before-$(date -u +%Y%m%dT%H%M%SZ)"
cp -p /etc/caddy/Caddyfile "$backup"
printf 'Previous release: %s\nCaddy backup: %s\n' "$old_release" "$backup"

candidate=$(mktemp)
sed "s|$old_release/deploy|$release/deploy|g" "$backup" > "$candidate"
grep -F "$release/deploy" "$candidate"
caddy validate --adapter caddyfile --config "$candidate"

install -d /etc/systemd/system/nst-almanac-api.service.d
override=/etc/systemd/system/nst-almanac-api.service.d/90-release.conf
printf '[Service]\nWorkingDirectory=%s\n' "$release" > "$override"
systemctl daemon-reload
systemctl restart nst-almanac-api
systemctl is-active nst-almanac-api
```

Дождитесь, пока прямой GET к `http://127.0.0.1:8090/api/state` начнёт возвращать `401`. С токеном редактора тот же запрос должен вернуть `200` и JSON. Только после проверки переключите раздачу статики.

```bash
install -m 0644 "$candidate" /etc/caddy/Caddyfile
systemctl reload caddy
curl -fsSI https://almanac.nekketsu.site/
curl -fsSI https://almanac.nekketsu.site/soccer.html
curl -fsSI https://almanac.nekketsu.site/queue.html
curl -fsSI https://almanac.nekketsu.site/wiki/
curl -fsSI https://almanac.nekketsu.site/wiki/admin/
curl -sS -o /dev/null -w '%{http_code}\n' https://almanac.nekketsu.site/api/state
```

Последняя команда должна показать `401`. В браузере проверьте вход в редактор, чтение данных и предпросмотр правки. Для проверки записи можно создать отдельный черновик вики, перечитать его через API и переместить в корзину. Публичную публикацию черновика пропустите. Токен вводите в интерфейс редактора или считывайте из защищённого файла на VPS.

29 ноября 2026 года на публичном HTTPS проверены создание черновика, чтение его содержимого и перемещение в корзину. Все операции вернули HTTP 200. Тестовый черновик #750 остался в корзине.

## Откат

Если проверка не прошла, верните предыдущую статику и каталог приложения. Подставьте значения `backup` и `old_release`, записанные перед выкладкой.

```bash
override=/etc/systemd/system/nst-almanac-api.service.d/90-release.conf
install -m 0644 "$backup" /etc/caddy/Caddyfile
systemctl reload caddy
printf '[Service]\nWorkingDirectory=%s\n' "$old_release" > "$override"
systemctl daemon-reload
systemctl restart nst-almanac-api
```

Повторите проверки HTTPS и API. Откат кода сохраняет правки, уже записанные в PostgreSQL. Если в ходе выкладки менялась схема базы, совместимость предыдущего кода с новой схемой нужно подтвердить заранее.
