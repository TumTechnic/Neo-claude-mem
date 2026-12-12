# Neo claude-mem

> **What does "Neo" mean?**  
> **Neo** means **full native Antigravity support** — built specifically for Antigravity's plugin manifest (`plugin.json`), camelCase lifecycle hooks (`hooks.json`), skills (`skills/`), rules (`rules/AGENTS.md`), and `PLUGIN_DATA` storage without fragile wrappers or external daemons.

Persistent cross-session memory for **Antigravity**, powered by **Python 3 + built-in SQLite FTS5** with zero external dependencies.

Based on the memory architecture and progressive-disclosure concepts of [`thedotmack/claude-mem`](https://github.com/thedotmack/claude-mem) (Apache-2.0).

---

## English

### Why Neo claude-mem? (Improvements over the Claude Code Version)

| Capability | Upstream `claude-mem` (Claude Code) | **Neo claude-mem (Antigravity Native)** |
| :--- | :--- | :--- |
| **Runtime & Dependencies** | Node.js + Bun + `uv` + Chroma + background HTTP worker | **Zero external dependencies** — pure Python 3 stdlib + built-in SQLite FTS5 |
| **Startup Latency** | Depends on worker daemon startup & health checks | **Instant startup (<50 ms)**, direct SQLite WAL access |
| **Stability** | Background daemon port conflicts / crashes possible | **No daemon to crash**; fail-safe hooks always return valid JSON |
| **Cross-Platform** | Requires launcher on `PATH` and platform-specific setup | **Native Windows, macOS, and Linux** with full UTF-8 stdin/stdout handling |
| **Antigravity Hooks** | Adapter layer required | **Native camelCase `hooks.json`** (`SessionStart`, `PostToolUse`, `Stop`) |
| **Privacy & Local-First** | Optional cloud sync & analytics by default | **100% local & offline**, zero telemetry, `<private>` stripping + secret redaction |

### Key Features

1. **Automatic Context Injection (`SessionStart`)**: Queries the workspace's SQLite FTS5 store on session start and injects a compact, token-efficient Markdown index of pinned architectural decisions, recent session summaries, and notable activity via `injectSteps`.
2. **Automatic Activity Capture (`PostToolUse`)**: Captures concise, structured observations for `edit_file`, `write_file`, and `run_command` calls (files changed, commands run, errors encountered) while filtering noisy read-only commands and redacting secrets / `<private>...</private>` blocks.
3. **Automatic Session Summarization (`Stop`)**: Reads `transcriptPath` (when available) together with captured observations to upsert a single compact session summary per conversation and prune duplicate low-importance noise.
4. **Progressive Disclosure CLI (`scripts/mem_cli.py`)**: Follows the token-efficient 3-step recall workflow (`search` -> `timeline` -> `get`) plus `save`, `recent`, `delete`, `stats`, `export`, `import`, and `prune`.
5. **Native Skill & Rule**:
   - `skills/neo-mem/SKILL.md`: Guides Antigravity on searching, inspecting timelines, and saving high-value memories.
   - `rules/AGENTS.md`: Concise always-on rule encouraging the agent to leverage injected context and document key decisions.

### Installation

1. Copy or clone this directory into your Antigravity plugins folder:
   - **Global (all workspaces)**: `~/.gemini/config/plugins/neo-claude-mem`
   - **Workspace-only**: `<your-workspace>/.agents/plugins/neo-claude-mem`
2. Ensure `python` (Python 3.9+) is available on your `PATH`.
3. Enable **Neo claude-mem** in the Antigravity **Customizations -> Plugins** UI (it ships with `"disabled": true` by default so you opt in explicitly), or via CLI:
   ```bash
   agy plugin enable neo-claude-mem
   ```

### Storage Location

Memories are stored locally in SQLite (WAL mode + FTS5):
1. `$NEO_MEM_DB` (if set)
2. `$PLUGIN_DATA/memory.db` (automatically provided by Antigravity for installed plugins)
3. Fallback: `~/.gemini/config/plugin-data/neo-claude-mem/memory.db`

### CLI Quick Reference

```bash
# 1. Search (compact FTS5 index)
python scripts/mem_cli.py search "authentication bug" --workspace /path/to/repo

# 2. Chronological timeline around an observation ID or query
python scripts/mem_cli.py timeline --anchor 42 --before 3 --after 3

# 3. Fetch full details only for selected IDs
python scripts/mem_cli.py get 42 45

# Explicitly save an architectural decision
python scripts/mem_cli.py save \
  --workspace /path/to/repo \
  --tag architecture \
  --importance 8 \
  --title "Use SQLite WAL mode" \
  --content "Prevents database lock contention across concurrent hook invocations."

# Recent memories, stats, backup, prune, delete
python scripts/mem_cli.py recent --workspace /path/to/repo --limit 15
python scripts/mem_cli.py stats
python scripts/mem_cli.py export --output backup.json
python scripts/mem_cli.py import backup.json
python scripts/mem_cli.py prune --days 30 --max-importance 3
python scripts/mem_cli.py delete 12 13
```

### Running Tests

```bash
python -m unittest discover -s tests -v
```

### Credits & License

- **Upstream inspiration**: [`thedotmack/claude-mem`](https://github.com/thedotmack/claude-mem) by Alex Newman, licensed under **Apache-2.0**.
- **License**: Apache License 2.0 (see [LICENSE](LICENSE) and [NOTICE](NOTICE)).

---

## Русский

> **Что означает «Neo»?**  
> **`Neo` означает полную нативную поддержку Antigravity** — плагин создан специально под нативные механизмы Antigravity: манифест `plugin.json`, camelCase-хуки `hooks.json`, скиллы (`skills/`), правила (`rules/AGENTS.md`) и постоянное хранилище `PLUGIN_DATA` без внешних демонов и лишних прослоек.

Постоянная межсессионная память для **Antigravity** на базе **Python 3 и встроенного SQLite FTS5** без каких-либо внешних зависимостей.

Основан на концепциях памяти и поэтапного раскрытия контекста проекта [`thedotmack/claude-mem`](https://github.com/thedotmack/claude-mem) (Apache-2.0).

### Преимущества по сравнению с версией для Claude Code

- **Ноль внешних зависимостей**: не требуются Node.js, Bun, `uv`, Chroma или фоновый HTTP-воркер — только стандартная библиотека Python 3 + встроенный SQLite FTS5.
- **Мгновенный запуск (<50 мс) и максимальная надёжность**: нет фонового сервера, который может упасть или занять порт; все хуки перехватывают ошибки и всегда возвращают валидный JSON `{}` при сбоях, никогда не ломая цикл агента.
- **Полная кроссплатформенность (Windows / macOS / Linux)**: корректная работа с UTF-8 в `stdin`/`stdout` и нормализация путей Windows и POSIX.
- **Нативный контракт Antigravity**: `SessionStart`, `PostToolUse` и `Stop` используют точный camelCase JSON-протокол Antigravity (`injectSteps`, `toolCall`, `workspacePaths`, `transcriptPath`).
- **100% локально и приватно**: никакой телеметрии и обязательного облака; при автоматическом захвате вырезаются блоки `<private>...</private>` и маскируются токены/ключи.

### Основные возможности

1. **Умная инъекция контекста (`SessionStart`)**: при старте новой сессии автоматически загружает компактный индекс ключевых решений, последних сводок сессий и активности по текущему воркспейсу через `injectSteps`.
2. **Автоматический захват действий (`PostToolUse`)**: фиксирует редактирования (`edit_file`), создания файлов (`write_file`) и значимые команды/ошибки (`run_command`), отсеивая шум вроде `ls`/`pwd` и вызовы самого CLI.
3. **Автоматическая сводка сессии (`Stop`)**: читает `transcriptPath` (если доступен), объединяет его с собранными наблюдениями и обновляет компактную итоговую запись сессии в SQLite FTS5, попутно удаляя дубликаты.
4. **Удобный CLI (`scripts/mem_cli.py`)**: поддерживает трёхшаговый экономичный поиск (`search` -> `timeline` -> `get`), а также `save`, `recent`, `delete`, `stats`, `export`, `import` и `prune`.
5. **Скилл и правило**: `skills/neo-mem/SKILL.md` и `rules/AGENTS.md` обучают агента эффективно искать прошлый контекст и сохранять важные архитектурные решения.

### Установка

1. Скопируйте или клонируйте каталог плагина в папку плагинов Antigravity:
   - **Глобально**: `~/.gemini/config/plugins/neo-claude-mem`
   - **Для одного проекта**: `<ваш-проект>/.agents/plugins/neo-claude-mem`
2. Убедитесь, что `python` (Python 3.9+) доступен в `PATH`.
3. Включите плагин **Neo claude-mem** в интерфейсе **Customizations -> Plugins** (по умолчанию он поставляется с `"disabled": true`) или командой:
   ```bash
   agy plugin enable neo-claude-mem
   ```

### Где хранится база данных

1. Переменная окружения `NEO_MEM_DB` (если задана).
2. `$PLUGIN_DATA/memory.db` (передаётся Antigravity автоматически для установленных плагинов).
3. Резервный путь по умолчанию: `~/.gemini/config/plugin-data/neo-claude-mem/memory.db`.

### Примеры команд CLI

```bash
# Поиск по базе знаний (SQLite FTS5)
python scripts/mem_cli.py search "авторизация" --workspace /path/to/repo

# Хронология событий вокруг записи #42
python scripts/mem_cli.py timeline --anchor 42 --before 3 --after 3

# Полные детали выбранных записей
python scripts/mem_cli.py get 42 45

# Явное сохранение важного решения
python scripts/mem_cli.py save \
  --workspace /path/to/repo \
  --tag decision \
  --importance 8 \
  --title "Хранение памяти в SQLite WAL" \
  --content "Режим WAL и busy_timeout=5000 исключают ошибки блокировки при параллельных хуках."

# Статистика, экспорт и очистка шума
python scripts/mem_cli.py stats
python scripts/mem_cli.py export --output backup.json
python scripts/mem_cli.py prune --days 30 --max-importance 3
```

### Запуск тестов

```bash
python -m unittest discover -s tests -v
```

### Авторство и лицензия

- Основано на идеях и архитектуре памяти [`thedotmack/claude-mem`](https://github.com/thedotmack/claude-mem) (Alex Newman, Apache-2.0).
- Распространяется под лицензией **Apache License 2.0** (см. [LICENSE](LICENSE) и [NOTICE](NOTICE)).
