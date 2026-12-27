@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

cd /d "%~dp0"
set "BOT_DB=..\octochess-bot\octochess.db"

if not exist "%BOT_DB%" (
    echo [ERROR] База бота не найдена: %BOT_DB%
    pause
    exit /b 1
)

echo [1/4] Синхронизация с GitHub (git pull --rebase)...
git pull --rebase origin main
if errorlevel 1 (
    echo [WARN] Не удалось сделать git pull. Проверьте интернет или конфликты.
)

echo [2/4] Импорт турниров и банов из %BOT_DB%...
python elo_engine.py import-bot-db "%BOT_DB%"
if errorlevel 1 (
    echo [ERROR] Ошибка расчёта ELO.
    pause
    exit /b 1
)

echo [3/4] Проверка изменений...
git diff --quiet data/history.json data/elo_state.json
if %errorlevel%==0 (
    echo Изменений нет — сайт уже актуален!
    pause
    exit /b 0
)

echo [4/4] Отправка на GitHub Pages...
git add data/history.json data/elo_state.json
git commit -m "chore: sync OCTO ELO from octochess-bot"
git push origin main
if errorlevel 1 (
    echo [ERROR] Не удалось сделать git push.
    pause
    exit /b 1
)

echo.
echo Готово! Через ~1 минуту сайт обновится:
echo https://ge-love-k.github.io/octo-elo/
pause
