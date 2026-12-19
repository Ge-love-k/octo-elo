# Пошаговый деплой «OCTO ELO» на GitHub Pages (бесплатно)

Сайт полностью статический — ему **не нужен платный сервер или база данных**. GitHub Pages хостит фронтенд бесплатно и по HTTPS, поэтому он сразу работает и как обычный сайт, и как **Telegram Mini App**.

---

## Шаг 1. Создайте репозиторий на GitHub

1. Зайдите на [github.com/new](https://github.com/new).
2. Назовите репозиторий, например, `octo-elo` (сделайте **Public**, чтобы GitHub Pages был бесплатным).
3. **Не** ставьте галочку на README/gitignore (они уже есть в папке).
4. Нажмите **Create repository**.

---

## Шаг 2. Загрузите файлы проекта

Откройте PowerShell в папке `octo-elo-web` и выполните:

```powershell
git init
git branch -M main
git add .
git commit -m "Initial OCTO ELO release"
git remote add origin https://github.com/<ВАШ_НИК>/octo-elo.git
git push -u origin main
```

---

## Шаг 3. Включите GitHub Pages

1. В репозитории откройте **Settings → Pages**.
2. В блоке **Build and deployment**:
   - **Source:** `Deploy from a branch`
   - **Branch:** `main` / `/ (root)`
3. Нажмите **Save**.
4. Через 1–2 минуты сайт откроется по адресу:
   `https://<ВАШ_НИК>.github.io/octo-elo/`

> Файл `.nojekyll` уже добавлен в корень — GitHub Pages отдаст все папки (`css/`, `js/`, `data/`, `assets/`) без искажений.

---

## Шаг 4. Как обновлять рейтинг после турниров

Есть два удобных способа — выберите любой (или комбинируйте):

### Вариант A — Локально через `git push`
```powershell
python elo_engine.py import-json path/to/tournament.json
# или: python elo_engine.py import-lichess <ID> --kind swiss
# или: python elo_engine.py import-challonge <SLUG>

git add data/history.json data/elo_state.json
git commit -m "Update OCTO ELO after tournament"
git push
```

### Вариант B — Авто-пуш через GitHub API (`GITHUB_TOKEN`)
1. Создайте Personal Access Token (Fine-grained): GitHub → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
2. Выдайте доступ только к репозиторию `octo-elo`, право **Contents: Read and write**.
3. Задайте переменные окружения и запускайте с `--push`:
```powershell
$env:GITHUB_TOKEN="github_pat_..."
$env:GITHUB_REPO="<ВАШ_НИК>/octo-elo"
$env:GITHUB_BRANCH="main"

python elo_engine.py import-json path/to/tournament.json --push
```
> Важно: не публикуйте `GITHUB_TOKEN` в коде или в Git! Храните его только в переменных окружения или локальном `.env`.

### Кнопка полного пересчёта (`recalculate_all`) прямо на GitHub
В репозитории настроен workflow `.github/workflows/recalculate.yml`:
1. Откройте вкладку **Actions → Recalculate OCTO ELO**.
2. Нажмите **Run workflow** (можно указать причину, например, «Бан читера»).
3. GitHub сам пересчитает `data/elo_state.json` из `data/history.json` и закоммитит обновление на сайт.

---

## Шаг 5. Подключение как Telegram Mini App

1. Откройте [@BotFather](https://t.me/BotFather) → `/mybots` → выберите вашего бота `OCTOCHESS`.
2. Перейдите в **Bot Settings → Menu Button → Configure menu button** (либо создайте приложение через `/newapp`).
3. Укажите URL: `https://<ВАШ_НИК>.github.io/octo-elo/`
4. Задайте название кнопки, например: `🏆 Рейтинг ELO`.

Готово! Сайт автоматически адаптируется под мобильный экран Telegram WebApp и поддерживает кнопку «Назад» для закрытия профиля игрока.

---

## Шаг 6. Переход с демо-данных на реальный Сезон #1

Когда захотите очистить демо-турниры и начать вести реальный учёт:
1. В `data/history.json` установите `"is_demo": false`, очистите массив `"tournaments": []` у текущего сезона (и при необходимости удалите архивный `Сезон #0`).
2. Выполните:
   ```powershell
   python elo_engine.py recalculate
   ```
3. Залейте изменения на GitHub (`git push`) — бейдж `DEMO` исчезнет автоматически!

---

## Шаг 7. Как закрыть сезон (раз в 3 месяца)

```powershell
python elo_engine.py close-season `
  --next-name "Сезон #2: Весна 2027" `
  --next-start "2027-03-01T00:00:00+05:00" `
  --next-end "2027-05-31T23:59:59+05:00"
```

Скрипт:
- навсегда зафиксирует ТОП-3 сезона в «Зале Славы» (`seasons_history`) и выдаст вечные медали;
- жёстко сбросит рейтинг **всех** игроков до `1000` и обнулит сезонные счётчики (`season_games`, `W-D-L`, `win_streak`);
- сохранит вечную статистику (`all_time_peak`, `total_games`, `total_wins`, медали и ачивки).
