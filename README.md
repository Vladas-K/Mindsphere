# Mindsphere

Каталог программ мероприятий DI EVENT и рабочий раздел сотрудников на Django.
Посетители видят опубликованные программы; сотрудники после входа могут создавать,
редактировать и удалять мероприятия, просматривать внутренние описания и менять пароль.
Учётные записи создаёт администратор.

**Стек:** Python 3.12, Django 6.1.3, SQLite. Зависимости закреплены в `requirements.txt`.

## Установка и запуск

Команды выполняются из корня проекта на macOS/Linux. Для новой установки:

```bash
python3.12 -m venv venv
venv/bin/python -m pip install -r requirements.txt
venv/bin/python sphere/manage.py migrate
venv/bin/python sphere/manage.py createsuperuser
venv/bin/python sphere/manage.py runserver
```

Если `venv` уже существует, пересоздавать его не нужно.

- Каталог: http://127.0.0.1:8000/
- Вход сотрудников: http://127.0.0.1:8000/auth/login/
- Админка: http://127.0.0.1:8000/admin/

## Данные каталога

Тексты, пользователи и настройки мероприятий хранятся в `sphere/db.sqlite3`,
загруженные изображения — в `sphere/media/`. Они исключены из Git:
для резервного копирования и переноса сайта нужны **база и media вместе**.
Обычные изменения выполняются через сайт или админку.

Для заполнения новой базы исходными 21 программами:

```bash
venv/bin/python sphere/manage.py load_catalog --replace
```

Команда использует `sphere/events/catalog_source.json` и исходные иллюстрации.
**Повторный запуск перезаписывает публичные поля исходных программ**,
а `--replace` снимает остальные программы с публикации. Для обновления
отредактированного сайта эту команду не используют.

## Проверки

```bash
venv/bin/python -m pip check
venv/bin/python sphere/manage.py check
venv/bin/python sphere/manage.py makemigrations --check --dry-run
venv/bin/python -m pytest
venv/bin/python -m ruff check sphere
venv/bin/python -m ruff format --check sphere
```

Ruff проверяет Python-код и форматирование; команды выше не изменяют файлы.
Настройки находятся в `ruff.toml`: Python 3.12, длина строки 88, проверка
PEP 8, ошибок, импортов и сложности функций. Сгенерированные миграции исключены.

Все тесты находятся в `sphere/tests/` и используют pytest с pytest-django.
Общие фикстуры — в `sphere/tests/conftest.py`; проверки сгруппированы по
`events`, `users` и `core`. Тестовая база и загружаемые изображения изолированы
от рабочих данных. Для запуска одной группы: `venv/bin/python -m pytest sphere/tests/events`.

## GitHub Actions

Workflow `.github/workflows/ci-cd.yml` запускает проверки при push в `main`,
при создании или обновлении pull request в `main`, а также вручную через
вкладку **Actions → CI/CD → Run workflow** после добавления workflow в `main`.

В отдельном окружении Ubuntu 24.04 с Python 3.12.12 устанавливаются зависимости
из `requirements.txt`, затем выполняются `pip check`, `ruff check sphere`,
Django `check`, проверка отсутствующих миграций и весь набор pytest.
Форматирование Ruff (`ruff format --check`) в CI пока не включено:
проект проходит линтер, но полное форматирование ещё не согласовано.

Задание `Python checks` использует тестовую базу и временные загружаемые файлы.
Секреты и доступ к Beget ему не нужны. Первый запуск CI на GitHub успешно прошёл.

При ручном запуске **Run workflow** для `main` после успешных проверок выполняется
`Check production connection`: проверяется SSH-доступ через Beget в Docker,
наличие базы, media и каталога Passenger `tmp`, отсутствие изменений отслеживаемых
файлов, зависимости и конфигурация Django production. Код, зависимости, база
и media не обновляются; миграции, сбор статики и перезапуск не выполняются.
При push и pull request это задание пропускается. Размещение пока не подключено.

Для SSH-проверки в GitHub Environment `production` нужны secrets
`BEGET_SSH_PRIVATE_KEY` (отдельный закрытый ключ) и `BEGET_SSH_KNOWN_HOSTS`
(заранее проверенные записи внешнего Beget и `[localhost]:222` из `known_hosts`).
Для окружения разрешена только ветка `main`. Проверка ключей серверов обязательна;
SSH-файлы создаются во временном каталоге runner с доступом только владельцу
и удаляются при завершении шага. Закрытый ключ на Beget не передаётся.

Новые push не отменяют ручные запуски; автоматические проверки устаревших
запусков того же события и ветки отменяются. Результаты и журнал каждого шага
доступны во вкладке **Actions** репозитория.

## Развёртывание

Доставка и обновление продакшна описаны в [DEVELOPMENT.md](DEVELOPMENT.md).
Это локальная инструкция владельца проекта, исключённая из Git.

Автор: Владас Куодис.
