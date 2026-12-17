# poe2lab · Path of Exile 2

**RU** Локальный помощник для новичков и авторов билдов. Показывает, откуда берутся урон и защита, и помогает сравнить улучшения до покупки. Расчёты выполняет Path of Building.

**EN** A local build planner for new players and guide authors. See what drives your damage and defences, then compare upgrades before buying them. Powered by Path of Building.

[Скачать ZIP · Download ZIP](https://github.com/JavelinSx/poe2lab/archive/refs/heads/master.zip) · [Руководство](GUIDE.md) · [Установка, CLI и MCP](docs/SETUP.md) · [Галерея · Screenshots](docs/SCREENSHOTS.md)

**Windows** — Распакуйте в короткий путь, например `C:\poe2lab`, и запустите **`start.bat`**. Интерфейс откроется в браузере.

Extract to a short path such as `C:\poe2lab` and run **`start.bat`**. The app opens in your browser.

![Обзор билда · Build overview](docs/img/01-overview.png)

## Импорт · Import

**RU** Вставьте код PoB или ссылку pobb.in / Maxroll. Для импорта из игры нажмите **Связать с PoB**, пройдите авторизацию через отдельное окно PoB и браузер, выберите персонажа и нажмите **Импорт**. Для локальных сборок можно связать файл PoB и обновлять билд после сохранения.

**EN** Paste a PoB code or a pobb.in / Maxroll link. To load a character, connect to PoB, sign in through the separate PoB window and browser, select a character and click **Import**. You can also link a local PoB file to sync saved changes.

![Стартовая панель · Import bar](docs/img/11-connect.png)

![Пример выбора персонажа · Example character list](docs/img/12-characters.png)

## Возможности · Features

| Русский | English |
| --- | --- |
| **Разбор билда** — источники DPS, защита, слабые места и механики умений | **Build analysis** — DPS breakdown, defences, weak spots and skill mechanics |
| **Скиллы** — связи камней, поддержки, триггеры и условия срабатывания | **Skills** — gem links, supports, triggers and conditions |
| **Экипировка** — сравнение предметов, крафт и поиск улучшений на торговле | **Gear** — item comparisons, crafting and trade searches |
| **Дерево** — пассивные умения, восхождение и маршруты за заданное число очков | **Tree** — passives, ascendancies and paths within a point budget |
| **Прокачка и конструктор** — от первых уровней до финальной сборки, заметки и обмен гайдами | **Leveling and guide editor** — plan early levels through endgame, annotate and share builds |
| **Эндгейм** — Атлас, фарм, фильтр добычи и сравнение с игроками poe.ninja | **Endgame** — Atlas, farming, loot filters and poe.ninja comparisons |
| **Ассистент** — необязательный локальный или облачный ИИ, подключение через MCP | **Assistant** — optional local or cloud AI and MCP integration |

| Урон · Damage | Экипировка · Gear |
| --- | --- |
| ![DPS](docs/img/02-damage.png) | ![Gear](docs/img/03-gear.png) |
| **Дерево · Passive tree** | **Механики · Mechanics** |
| ![Tree](docs/img/05-tree.png) | ![Mechanics](docs/img/08-mechanics.png) |

## Манекен · Training dummy

**RU** Расставьте неподвижные цели, раскройте настройки нужного умения и сравните два варианта по карте урона и повтору боя.

**EN** Place stationary targets, expand a skill to tune its settings and compare two setups using the damage heatmap and combat replay.

![Манекен и умения · Training dummy and skills](docs/img/13-arena.png)

## License · Лицензия

poe2lab's own code is under the [MIT License](LICENSE). Path of Building (the `pob2/` submodule) has its own license
([pob2/LICENSE.md](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/blob/dev/LICENSE.md)).

Код poe2lab — под лицензией [MIT](LICENSE). У Path of Building (подмодуль `pob2/`) своя лицензия.

This product isn't affiliated with or endorsed by Grinding Gear Games in any way. Path of Exile and its art belong
to Grinding Gear Games; the game data and pictures are read from the installed game or from Path of Building, and
are not covered by this project's license.
