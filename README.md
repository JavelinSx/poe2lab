# poe2lab · Path of Exile 2

**RU** Локальный помощник для Windows. Импортируйте персонажа, найдите слабые места и проверьте в Path of Building, что даст замена вещи, камня или пассивного умения.

**EN** A local Windows app for Path of Exile 2. Import your character, find weak spots and use Path of Building to compare gear, gems and passives before you commit.

**[Скачать ZIP · Download ZIP](https://github.com/JavelinSx/poe2lab/archive/refs/heads/master.zip)** · [Руководство](GUIDE.md) · [Галерея RU](docs/SCREENSHOTS.md) · **[English screenshots](docs/SCREENSHOTS.en.md)** · [Установка, CLI и MCP](docs/SETUP.md)

![Обзор персонажа и рекомендации · Character overview and recommendations](docs/img/tour/01-overview.png)

## Первый запуск · Quick start

| Шаг | Русский | English |
| --- | --- | --- |
| 1 | Распакуйте ZIP в короткий путь, например `C:\poe2lab`. Запустите **`start.bat`**. | Extract the ZIP to a short path such as `C:\poe2lab`. Run **`start.bat`**. |
| 2 | В браузере вставьте код PoB, ссылку pobb.in или Maxroll. Для импорта из игры нажмите **Связать с PoB**. | In the browser, paste a PoB code, pobb.in link or Maxroll link. For a character from the game, choose **Connect to PoB**. |
| 3 | Если PoB запросит вход, авторизуйтесь в браузере. Оставьте PoB открытым, выберите героя и нажмите **Импорт**. | If PoB requests sign-in, authorize it in your browser. Keep PoB open, select your character and click **Import**. |
| 4 | В **Обзоре** нажмите **Проверить билд**. Отметьте полученные награды за квесты и нажмите **Пересчитать** один раз. | In **Overview**, click **Check build**. Mark the quest rewards you have collected, then click **Recalculate** once. |

![Импорт билда и подключение PoB · Build import and PoB connection](docs/img/tour/11-connect.png)

<details>
<summary><b>Персонаж и гайд · Character and guide</b></summary>

**RU** Чтобы сравнить персонажа с гайдом, откройте гайд и добавьте героя через меню билда. При следующем обновлении нажмите **Обновить из PoB**. Программа запомнит имя и лигу для этого билда. Сохранённый гайд останется прежним. Локальный файл PoB можно привязать к билду для обновления после сохранения.

**EN** To compare a character with a guide, open the guide and add your character from its build menu. Use **Update from PoB** next time. The app remembers the name and league for this build and keeps the original guide. You can also link a local PoB file to sync changes after saving.

![Пример выбора героя · Example character selection](docs/img/tour/12-characters.png)

</details>

## Снаряжение · Gear

**RU** Введите бюджет, выберите валюту и способ покупки. По умолчанию поиск показывает **мгновенный выкуп**. Для обмена через чат выберите продавцов онлайн. Нажмите **Подобрать замену**, затем **Распределить бюджет**, чтобы PoB проверил несколько вещей вместе.

**EN** Enter a budget, choose a currency and select a purchase method. **Instant buyout** is the default. Choose online sellers for in-person trades. Click **Find upgrades**, then **Allocate budget** to evaluate combinations in PoB.

![Пример бюджета на 50 божественных сфер. Оружие 30, броня 10, бижутерия 10 · Example budget of 50 Divine Orbs. Weapons 30, armour 10, jewellery 10](docs/img/budget.svg)

**RU** Лимит категории действует на все её слоты вместе. В этом примере на оба кольца, амулет и пояс можно потратить до 10 сфер суммарно. Можно задать свои суммы или использовать единый бюджет.

**EN** Each category shares one limit across its slots. In this example both rings, the amulet and the belt share 10 Divine Orbs. You can edit the split or use one shared budget.

| Подбор экипировки · Gear upgrades | Сравнение вещей · Item comparison |
| --- | --- |
| [![Снаряжение · Gear](docs/img/tour/03-gear.png)](docs/img/tour/03-gear.png) | [![Сравнение · Comparison](docs/img/tour/04-compare.png)](docs/img/tour/04-compare.png) |

### Что носят похожие персонажи · Similar builds on poe.ninja

**RU** Программа определит возвышение по билду. Выберите основное умение в фильтре. В разделе **«Уники под твои скиллы»** частота показывает, сколько похожих персонажей носит предмет. Изменения DPS и защиты PoB рассчитывает для вашего билда. Для разбора пар уников, редких баз и свойств выберите сортировку по уровню или DPS. Подробный разбор ограничен 10 доступными профилями.

**EN** The app reads your ascendancy from the build. Select a main skill to narrow the results. **Uniques for your skills** shows how common each item is among similar characters, alongside PoB's estimate for your own damage and defences. Sort by level or DPS to inspect unique pairs, rare bases and modifiers in up to 10 available profiles.

## Умения и манекен · Skills and training dummy

**RU** На канвасе назначьте роли умениям и проверьте связи между ними. Пунктир показывает предполагаемые взаимодействия. На манекене выберите конкретное умение или всю ротацию. Сравните первые 3 секунды боя с периодом 10–20 секунд и проверьте, где не хватает маны или зарядов.

**EN** Assign skill roles on the canvas and inspect the links. Dashed arrows indicate suggested interactions. On the dummy, select a single skill or the full rotation. Compare the opening 3 seconds with seconds 10–20 and inspect waits for mana, charges and reloads.

![Манекен с неподвижными целями · Training dummy with stationary targets](docs/img/tour/13-arena.png)

> **RU** Манекен моделирует бой. Эффекты без точного времени попаданий учитываются по среднему урону.
> **EN** The dummy simulates combat. Effects without hit timestamps contribute their average damage.

## Дерево и прокачка · Passive tree and leveling

![Подсказки на дереве пассивных умений · Passive tree with DPS and defence estimates](docs/img/tour/14-passive-tree.png)

**RU** Включите **«Подсказки»**. Программа автоматически рассчитает эффект пути до каждой предложенной ноды для вашего билда. На выделенном пути мечи показывают **+7,2% DPS**, щит — **+15,8% защиты**. Обычно щит показывает эффективный запас здоровья (EHP). Если EHP почти не меняется, вместо него может отображаться прирост максимального выдерживаемого удара или восстановления. Наведите курсор на ноду, чтобы увидеть подробности.

[View this tree feature in the English interface](docs/SCREENSHOTS.en.md#passive-tree)

**EN** Turn on **Hints** to automatically estimate each suggested path for your build. The highlighted path shows **+7.2% DPS** (swords) and **+15.8% defence** (shield). The shield normally shows effective health (EHP). If EHP barely changes, it can show a gain in maximum hit taken or recovery instead. Hover over the node for details.

**RU** Задайте число доступных очков, сравните пути по приросту DPS за очко и защитите важные узлы от снятия. Посмотрите результат оптимизации до применения в плане.

**EN** Set a point budget, rank paths by DPS per point and protect key passives. Preview the changes before applying them to your plan.

| Дерево · Passive tree | План изменений · Planned changes |
| --- | --- |
| [![Пассивные умения · Passives](docs/img/tour/05-tree.png)](docs/img/tour/05-tree.png) | [![План дерева · Tree plan](docs/img/tour/06-tree-plan.png)](docs/img/tour/06-tree-plan.png) |

<details>
<summary><b>Другие возможности · More features</b></summary>

| Русский | English |
| --- | --- |
| [Разбор урона](docs/img/tour/02-damage.png) — что усиливает выбранное умение | [Damage breakdown](docs/img/tour/02-damage.png) — see which modifiers help your skill |
| [Механики](docs/img/tour/08-mechanics.png) — поддержки, триггеры и условия | [Mechanics](docs/img/tour/08-mechanics.png) — supports, triggers and conditions |
| [Профиль](docs/img/tour/09-profile.png) — награды и настройки расчёта | [Profile](docs/img/tour/09-profile.png) — rewards and calculation settings |
| [Конструктор](GUIDE.md#конструктор-объяснить-свой-билд-игрокам) — этапы прокачки и заметки к гайду | Guide editor — leveling stages and build notes |
| [Лут-фильтр](docs/img/tour/07-loot.png), Атлас и планирование фарма | [Loot filters](docs/img/tour/07-loot.png), Atlas and farming plans |
| [Ассистент](docs/img/tour/10-assistant.png) — локальные и облачные модели, интеграция MCP | [Assistant](docs/img/tour/10-assistant.png) — optional local or cloud AI and MCP |

</details>

**RU** Билды и последние расчёты хранятся локально. Для первого запуска, входа через PoB, рыночных данных и облачного ИИ нужен интернет. На части скриншотов показаны предыдущие версии интерфейса.

**EN** Builds and cached results stay on your computer. Initial setup, PoB sign-in, market data and cloud AI require internet access. Some screenshots show earlier layouts.

## License · Лицензия

poe2lab's own code is under the [MIT License](LICENSE). Path of Building (the `pob2/` submodule) has its own license
([pob2/LICENSE.md](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/blob/dev/LICENSE.md)).

Код poe2lab — под лицензией [MIT](LICENSE). У Path of Building (подмодуль `pob2/`) своя лицензия.

This product isn't affiliated with or endorsed by Grinding Gear Games in any way. Path of Exile and its art belong
to Grinding Gear Games; the game data and pictures are read from the installed game or from Path of Building, and
are not covered by this project's license.
