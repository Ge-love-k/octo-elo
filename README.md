# OCTO ELO — Рейтинг клуба OCTOCHESS

Бесплатный статический сайт рейтинга (GitHub Pages + Telegram Mini App) и автономный Python-движок расчёта `elo_engine.py` без внешних зависимостей.

## Быстрый старт локально

```powershell
# 1. Запустить локальный веб-сервер (для проверки сайта)
python -m http.server 8080
# Открыть http://localhost:8080

# 2. Запустить тесты движка
python -m pytest -v

# 3. Пересчитать рейтинг с нуля из data/history.json
python elo_engine.py recalculate
```

## Основные команды `elo_engine.py`

```powershell
# Синхронизация реальных турниров из базы octochess-bot
python elo_engine.py import-bot-db ..\octochess-bot\octochess.db --replace-season

# Импорт турнира из JSON / CSV
python elo_engine.py import-json examples/sample_tournament.json
python elo_engine.py import-csv examples/sample_tournament.csv

# Импорт из Lichess API (swiss или arena)
python elo_engine.py import-lichess <TOURNAMENT_ID> --kind swiss --name "OCTO Weekend #3"

# Импорт из Challonge API v1
$env:CHALLONGE_API_KEY="ваш_ключ"
python elo_engine.py import-challonge <TOURNAMENT_SLUG>

# Бан читера + автоматический полный пересчёт с нуля
python elo_engine.py ban <NICKNAME>

# Закрытие сезона (ТОП-3 -> Зал Славы, жёсткий сброс всех ELO до 1000)
python elo_engine.py close-season --next-name "Сезон #2: Весна 2027" --next-end "2027-05-31T23:59:59+05:00"

# Авто-пуш обновлённого data/elo_state.json на GitHub через API
$env:GITHUB_TOKEN="ghp_..."
$env:GITHUB_REPO="username/octo-elo"
python elo_engine.py recalculate --push
```

Подробная инструкция публикации на GitHub Pages и подключения как Telegram Mini App — в [DEPLOY.md](DEPLOY.md).
