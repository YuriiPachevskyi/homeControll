#!/usr/bin/env python3
"""Rebuild the "Guide" view of the Overview dashboard: how the power load
cascade, the Deye states and the Selling mode work (Ukrainian text, live
values via Jinja in markdown cards). The view is found by its path and
replaced in place, inserted before the "diagram" (Other) view the first time.

Numbers hard-coded in the text mirror packages/energy/power_cascade.yaml
(power_load_cascade_step), packages/energy/deye_schedule.yaml
(deye_state_controller), packages/boiler.yaml (boiler mode) and
packages/energy/deye_protection.yaml (fans): update them together.

Edits go through the HA WebSocket API, never .storage directly. Idempotent.
Run: ../statistics/oselya/.venv/bin/python build_view.py
"""
import json
from pathlib import Path

import websocket

TOKEN = (Path.home() / ".secrets" / "ha_token").read_text().strip()
VIEW_PATH, BEFORE = "guide", "diagram"
CASCADE_HOW = """\
Кожен запуск робить **один крок**: або додає навантаження (**Enable**), коли є надлишок PV, або знімає його (**Disable**), коли батарея чи мережа перевантажені.

**Коли крок:** звичайний такт — кожні 30 с. Нове перевантаження або надлишок, що тримається 5 с, запускає крок одразу. Поки стан триває, наступні кроки йдуть кожні 15 с, але не раніше ніж через 15 с після попередньої зміни (Deye оновлюється кожні 5 с, тож наступний крок уже бачить ефект попереднього).

**Перевантаження** (`Any device high power`), якщо будь-що з цього більше за *High load threshold* (зараз **{{ (states('input_number.deye_load_off_power_threshold')|float(0)*1000)|int }} W**):
- імпорт 5kW з мережі
- розряд батареї 5kW або 6kW
- у режимі **Force selling**: також коли 5kW заряджається повільніше за половину *surplus threshold*

Під час нічного нагріву бойлера (режим **Night**) імпорт з мережі перевантаженням не вважається, рахується лише розряд батарей.

**Надлишок PV**, якщо будь-що з цього:
- 5kW заряджається сильніше за *Deye 5kW surplus power threshold* (зараз **{{ states('input_number.deye_5kw_surplus_power_threshold') }} kW**) або 6kW віддає стільки ж у 5kW
- PV1 5kW нижче 95 % від PV1 6kW (5kW обрізає панелі, бо енергію нікуди дівати)
- для бойлера ще: мережі немає, а 6kW швидко заряджається

**Зараз:** {{ 'перевантаження' if is_state('binary_sensor.any_device_high_power','on') else 'надлишок' if is_state('binary_sensor.battery_charge_and_export_power_limit','on') or is_state('binary_sensor.pv1_5kw_lower_than_6kw','on') else 'рівновага' }} · каскад {{ 'увімкнений' if is_state('automation.power_load_cascade','on') else '**вимкнений**' }}
Останній запис у логу: *{{ states('input_text.last_script_trigger') }}*
"""

CASCADE_STEPS = """\
Enable іде зверху вниз, Disable — у зворотному порядку. Береться перший крок, умови якого виконуються. Де стоїть експорт 5.5 kW — до чи після бойлера — вибирає *Cascade model* на Home (зараз **{{ 'експорт перед бойлером' if 'Ex5.5->Bo' in states('input_select.cascade_model') else 'бойлер перед експортом' }}**).

| # | Enable (надлишок) | Disable (перевантаження) |
|---|---|---|
{% if 'Ex5.5->Bo' in states('input_select.cascade_model') %}| 1 | Заряд 6kW 0.75 kW | Бойлер 2.0 → 1.2 |
| 2 | Заряд 6kW 1.5 kW | Бойлер 1.2 → 0.8 |
| 3 | Заряд 6kW 2.25 kW | Бойлер 0.8 OFF |
| 4 | Експорт 5kW 5.5 kW ¹ / у Save +300 W ³ | Експорт 5kW → значення стану |
| 5 | Бойлер 0.8 kW | Заряд 6kW → 1.5 |
| 6 | Бойлер 1.2 kW (замість 0.8) | Заряд 6kW → 0.75 |
| 7 | Бойлер 2.0 kW (1.2 + 0.8) | Заряд 6kW → 0 |
{% else %}| 1 | Заряд 6kW 0.75 kW | Експорт 5kW → значення стану |
| 2 | Заряд 6kW 1.5 kW | Бойлер 2.0 → 1.2 |
| 3 | Заряд 6kW 2.25 kW | Бойлер 1.2 → 0.8 |
| 4 | Бойлер 0.8 kW | Бойлер 0.8 OFF |
| 5 | Бойлер 1.2 kW (замість 0.8) | Заряд 6kW → 1.5 |
| 6 | Бойлер 2.0 kW (1.2 + 0.8) | Заряд 6kW → 0.75 |
| 7 | Експорт 5kW 5.5 kW ¹ / у Save +300 W ³ | Заряд 6kW → 0 |
{% endif %}| 8 | Кондиціонер Bedroom ² | Big Bedroom OFF (6kW ≤ 70 %) |
| 9 | Кондиціонер Big Bedroom ² | Bedroom OFF (6kW ≤ 50 %) |

🟩 заряд 6kW · 🟧 бойлер · 🟦 експорт 5kW · 🟪 кондиціонери

- Найперше при перевантаженні вимикається опалення (основний контур і обидва ТЕНи). Назад його вмикають тільки вручну.
- Бойлер і заряд 6kW — «драбини»: за один крок лише на одну сходинку. Перша сходинка бойлера (0.8 kW) вмикається одразу при надлишку, наступні — коли надлишок тримається 30 с (обрізання PV1: 30 с, далі 15 с), щоб побачити, що зробив інвертор.
- Кроки заряду 6kW працюють лише поки 6kW < 95 %. Заряд понад 1.5 kW (наприклад, 3 kW після зникнення мережі) при перевантаженні одразу падає до 1.5.
- Поки 6kW у No Battery (нічний Standby, ще не прокинувся), кроки заряду 6kW пропускаються (вони тоді нічого не дають), а бойлер не вмикається через те, що 5kW заряджається на межі: цей лишок 5kW і так віддає в мережу. Бойлер тоді вмикається лише коли 5kW справді обрізає PV або немає мережі.
- У моделі «експорт перед бойлером» бойлер не вмикається, поки експорт ще можна підняти до 5.5 kW; коли підняти не можна (Idle; Save і нічні режими, поки 5kW не справді повна і не обмежує заряд ³), бойлер іде одразу після заряду 6kW, як і раніше.
- ¹ Лише в станах продажу (коли межа експорту стану > 1000 W). В Idle не спрацьовує, у Save-режимах — поки 5kW не справді повна (тоді працює ³).
- ³ У Save-режимах, поки 5kW ще не справді повна (експорт стану 100 W), у Morning Export і Max Solar: коли батарея сама обмежує заряд (напруга з поправкою на струм ≥ 55.3 V або PV1 обрізаний), експорт плавно росте на 300 W за крок до межі стану. Так батарея заряджається далі, а лишок продається. Якщо напруга падає нижче 54.8 V або батарея розряджається, то ще до будь-якого Enable експорт знижується на 500 W за крок назад до 100 W. На 100 % SOC не дивимось, бо BMS показує 100 % зарано. Не працює, поки в Save + Day 6kW charge першим заряджається 6kW.
- ² Лише коли 6kW заряджена на 100 % і для кондиціонера на вкладці Climate вибрано режим (не *off*). Вимикаються останніми й тільки при низькому заряді 6kW: комфорт важливіший за продаж.
- Вручну ввімкнений бойлер чи кондиціонер каскад теж може вимкнути при перевантаженні.
"""

STATES = """\
**Стан** визначає, *коли* і скільки продаємо. Його ставить розклад:

| Стан | З | До |
|---|---|---|
| Morning Export | {{ states('input_datetime.deye_morning_export_start_time')[:5] }} | {{ states('input_datetime.deye_max_solar_start_time')[:5] }} |
| Max Solar | {{ states('input_datetime.deye_max_solar_start_time')[:5] }} | {{ states('input_datetime.deye_evening_export_start_time')[:5] }} |
| Evening Export | {{ states('input_datetime.deye_evening_export_start_time')[:5] }} | {{ states('input_datetime.deye_night_idle_start_time')[:5] }} |
| Idle | {{ states('input_datetime.deye_night_idle_start_time')[:5] }} | {{ states('input_datetime.deye_morning_export_start_time')[:5] }} |

Що виставляється в кожному стані:

| Стан | 5kW min SOC | 5kW розряд | Експорт 5kW | 6kW min SOC / розряд |
|---|---|---|---|---|
| Morning Export | слайдер | smart limit | 5050 W | 40 % ⁴ / 0.9 kW |
| Max Solar | слайдер | 0.35 kW | 5080 W | 40 % ⁴ / 1 kW |
| Evening Export | слайдер | smart limit | 5000 W | ³ ⁴ |
| Idle | 35 (Save: слайдер) | 1 kW | 100 W | 35 % ⁴ / 1.3 kW |

- **min SOC** — до якого рівня батарея може *розряджатися*. Він не змушує батарею заряджатися: у режимі Export First Deye спершу продає PV і тільки залишок віддає в батарею.
- **Експорт** — максимум, який 5kW віддає в мережу. 100 W означає «не продавати», і тоді PV іде в батарею.
- **Слайдер** — *Deye 5kW export SOC* (зараз {{ states('input_number.deye_5kw_export_soc')|int(0) }} %). 100 = батарею не продаємо, але надлишок PV продається. У Save і нічні режими це нижня межа розряду 5kW у всіх станах, і в Idle теж.
- **smart limit** — потужність розряду з `Deye 5kW Smart Discharge Limit`, не більше 2.4 kW.
- ³ 6kW продає батарею лише ввечері і лише коли ввімкнено *Deye 6kW battery selling*: тоді peak shaving вимикається, а 6kW розряджається до *Deye 6kW export SOC* (зараз {{ states('input_number.deye_6kw_export_soc')|int(0) }} %). Коли дійде до нього, продаж вимикається автоматично. Перемикач сам вмикається за хвилину до Evening Export, якщо зараз літній сезон ({{ state_attr('binary_sensor.summer_season', 'start') }} до {{ state_attr('binary_sensor.summer_season', 'stop') }} (*Summer season* на Home)) і завтра очікується > 70 % сонця. Без продажу peak shaving лишається ввімкненим і 6kW тільки живить дім (той самий min SOC, 1.1 kW).
- ⁴ Узимку (*Summer season* вимкнений) 6kW min SOC — *Deye 6kW export SOC* (зараз {{ states('input_number.deye_6kw_export_soc')|int(0) }} %) у всіх станах, крім Force selling і продажу батареї 6kW. Уночі (після заходу сонця, не раніше 16:00) інвертори по черзі йдуть у Standby (*battery operation mode* = No Battery) і не витрачають ~40–60 W кожен на себе: спершу 5kW — тоді 6kW без мережі живить дім від своєї батареї, без мигання; коли 6kW дійде до цього SOC (або велике навантаження, нічний заряд, нічний нагрів бойлера, буст, продаж батареї 5kW, мережа зникла), 5kW повертається, а за кілька хвилин у Standby іде 6kW, і дім живиться від 5kW (тільки коли в рядку *Deye 6kW standby* ввімкнено At night; без нього 6kW усю ніч працює сам). Перехід 6kW на ~30 с знеструмлює будинок, разом із Raspberry з HA; якщо Bizon спав, після ввімкнення його знову приспить. Уранці 6kW у No Battery сам вмикається від сонця (без мигання): PV живить дім, а лишок іде в 5kW — не працює тільки батарея 6kW. У Capacity (знову ~30 с без світла) він повертається лише тоді, коли PV 6kW (або 5kW) тримається ≥ *Deye 6kW wake PV* ({{ states('input_number.deye_6kw_wake_pv') }} kW) 10 хв і прогноз на решту дня сонячніший за *Deye 6kW wake sunny* ({{ states('input_number.deye_6kw_wake_sunny')|int(0) }} %, зараз {{ states('sensor.deye_6kw_sunny_today') }} %), тож у похмурий день перемикань немає зовсім. Без мережі він сам не прокидається (дім живиться від 5kW), але якщо при цьому PV ≥ wake PV 10 хв — прокидається без огляду на прогноз, щоб сонце йшло в його батарею. У ніч на 1-ше число (23:10–06:30) 6kW прокидається і заряджається з мережі до 100 %, а батарея 5kW на цей час не розряджається. Коли панелі 6kW засипані снігом, вмикай Snow у рядку *Deye 6kW standby*: 6kW тоді в Standby і вдень, від сонця не прокидається; як панелі очистяться — вимкни Snow. Кнопки 5kW / 6kW (жовта — Normal, синя — Standby) перемикають інвертор вручну з підтвердженням; ручний Standby автоматика не скасовує до 05:00 (крім нічного нагріву бойлера, мінімального SOC 6kW, навантаження 6kW понад 4 kW, зникнення мережі чи 6kW, що не працює). Усі перемикання видно в logbook як *Deye night standby*.
- Налаштування повторно застосовуються щогодини, тож ручна зміна цих значень протримається не більше години. Щоб змінити поведінку, міняй слайдери, час або Selling mode.

**Зараз:** {{ states('input_select.deye_system_state') }} · експорт {{ states('input_number.export_deye_5kw_power')|int(0) }} W · 5kW min SOC {{ states('input_number.deye_5kw_min_soc')|int(0) }} % · 6kW min SOC {{ states('input_number.deye_6kw_min_soc')|int(0) }} %
"""

MODES = """\
**Selling mode** визначає, *як* продаємо. Його перемикаєш вручну.

**Normal selling** — усе за розкладом зі стану.

**Force selling** — працює тільки в Morning Export і Max Solar. 5kW: SOC 40, розряд 0.35 kW, експорт 5080 W; 6kW: SOC 55, 1 kW. Каскад додатково скидає навантаження, коли 5kW заряджається повільніше за половину *surplus threshold*. Поза вікном {{ states('input_datetime.deye_morning_export_start_time')[:5] }}–{{ states('input_datetime.deye_evening_export_start_time')[:5] }} сам повертається в Normal selling.

**Save** — спершу заряджає 5kW з PV, поки вона не стане **справді повною**: експорт 100 W, увесь PV 5kW іде в батарею, а нижче слайдера *Deye 5kW export SOC* її не розряджаємо (і в Idle теж). У Morning Export і Max Solar, щойно 5kW справді повна (напруга ≥ 55.5 V при заряді ≤ 15 A протягом 2 хв, *Deye 5kW battery full*), продається лише лишок PV (SOC 100, експорт стану), як у Save + Night normal/full charge; назад на заряд, коли 5kW < 95 %. Самим 100 % SOC не віримо: BMS показує 100 % задовго до повного заряду. Увечері експорт 100 W. Можна вибрати за будь-якого SOC. Улітку (з {{ state_attr('binary_sensor.summer_season', 'start') }} до {{ state_attr('binary_sensor.summer_season', 'stop') }} (*Summer season* на Home)) на початку Morning Export сам повертається в Normal, узимку лишається. Узимку Save і нічні режими щогодини ставлять заряд 6kW 1.5 kW, і каскад не опускає його нижче.

**Save + Night normal charge** (основний робочий режим) — удень як Save: експорт 100 W, 5kW не розряджається нижче слайдера *Deye 5kW export SOC*; у Morning Export і Max Solar, щойно 5kW **справді повна** (*Deye 5kW battery full*, а не 100 % SOC), продається лише лишок PV (назад на заряд, коли 5kW < 95 %). Увечері й у Idle експорт 100 W, батарея живить дім. Уночі з 23:05 до 06:55 **обидві** Deye заряджаються з мережі: 5kW до **85 %**, 6kW до **100 %** (grid charging, заряд 6kW щонайменше 1.5 kW). 6kW у цьому режимі вночі не присипається (і будиться о 23:05, якщо спав). Імпорт з мережі в цьому вікні не вважається перевантаженням каскаду. Автоматично не скидається.

**Save + Night full charge** — те саме, але вночі обидві Deye заряджаються до **100 %**. Сервісний повний заряд акумуляторів, ~2 рази на місяць на одну ніч. О 06:30 сам повертається в Save + Night normal charge.

**Save + Night 5kW charge** — як Night normal charge, але вночі з мережі до **85 %** заряджається **лише 5kW**, 6kW спить (можна разом з *Deye 6kW night standby*).

**Night standby і нічна зарядка обох** взаємно виключні: поки вибрано Night normal / full charge, *Deye 6kW night standby* не вмикається (сам вимкнеться назад, прийде сповіщення); якщо standby увімкнено, вибір Night normal / full charge сам стає Save + Night 5kW charge.

**Сонячне завтра** — узимку о 22:00, якщо прогноз на завтра (08:00–18:00) понад 50 % сонця, будь-який нічний режим перемикається в **Normal selling** (нічної зарядки не буде, прийде сповіщення). Назад сам не повертається.

**Ліміт імпорту вночі** — з 23:10 до 06:30 у будь-якому режимі сумарний імпорт з мережі не більше *Night grid import limit* (зараз {{ states('input_number.night_grid_import_limit') }} kW). Дім і бойлер мають пріоритет: кожні 30 с (і одразу при перевищенні) струми grid charge зменшуються — спершу 5kW, потім 6kW (максимум 5kW 60 A, 6kW 40 A). Якщо батареї вже на 0, а імпорт усе ще вище ліміту, це перевантаження каскаду: знімаються опалення і бойлер. Без мережі (напруга 5kW < 150 V) жодна Deye з мережі не заряджається, щоб 6kW не тягнув батарею 5kW.

**Save + Day 6kW charge** — як Save для 5kW (експорт 100 W, не нижче слайдера *Deye 5kW export SOC*, коли справді повна — продаж лишку), але вдень (Morning Export і Max Solar) спершу заряджається **6kW**: SOC 6kW 100, Battery First, grid charging 6kW через SMART-порт 5kW, заряд 6kW до **3.5 kW**. Тобто PV обох інверторів іде в 6kW, поки разом < 3.5 kW; лише надлишок заряджає 5kW. Регулятор раз на хвилину міняє струм grid charging 6kW так, щоб 5kW не тягнув з мережі й не розряджав свою батарею. На 100 % 6kW вимикається (знову нижче 97 %); не працює, коли 6kW у No Battery, немає мережі або йде щомісячна повна зарядка. Каскад заряд 6kW не чіпає (3.5 kW). Увечері й у Idle — як Save. Улітку на початку Morning Export сам повертається в Normal selling.

**Зараз:** {{ states('input_select.selling_mode') }}{{ ' · 5kW заряджається з PV, поки не стане справді повною, далі продаж лишку' if is_state('input_select.selling_mode','Save') else '' }}{{ (' · 6kW заряджається першим (grid charge ' ~ states('number.deye_6kw_battery_grid_charging_current') ~ ' A)' if is_state('binary_sensor.deye_6kw_priority_charge','on') else ' · 6kW-пріоритет зараз не активний') if is_state('input_select.selling_mode','Save + Day 6kW charge') else '' }}
"""

BOILER_FANS = """\
**Режим бойлера** (поле *Mode* у рядку Boiler на Home, тап — з підтвердженням):
- **Sun** — бойлер гріється тільки від надлишку сонця, через каскад.
- **Night** — удень так само від сонця, а вночі ще й від мережі: з 23:10 ТЕН 0.8 kW, з 05:00, якщо бойлер ще не нагрівся, додається 1.2 kW (разом 2 kW), о 06:30 вимикається. Поки він гріє, мінімальний SOC обох батарей дорівнює поточному SOC — батареї не розряджаються. Зникла мережа — ТЕНи одразу вимикаються, а батареї знову живлять дім; повернулась — нагрів продовжується за хвилину. Сповіщення «Бойлер нагрівся» вночі не надходить. Якщо 5kW у нічному Standby, то спершу він прокидається (навіть з ручного Standby), і лише коли 6kW знову бачить мережу (> 180 V на його вході), вмикається ТЕН. Так бойлер гріється від мережі, а не від батареї 6kW. Коли термостат бойлера розімкнувся (5 хв без споживання), ТЕНи вимикаються до ранку, о 05:00 не додаються, і 5kW може знову піти в Standby.

**Зараз:** {{ states('input_select.boiler_mode') }}{{ ' · гріє вночі від мережі' if is_state('binary_sensor.boiler_night_heating','on') else '' }}

**Вентилятори інверторів** вмикаються, коли температура тримається ≥ *Deye fan on temperature* ({{ states('input_number.deye_fan_on_temperature')|int(0) }} °C) хвилину, і вимикаються, коли 5 хв ≤ *Deye fan off temperature* ({{ states('input_number.deye_fan_off_temperature')|int(0) }} °C). Покази понад 100 °C — збій датчика, ігноруються.

**Зараз:** 5kW {{ states('sensor.deye_5kw_temperature') }} °C · 6kW {{ states('sensor.deye_6kw_temperature') }} °C
"""

# Step table cells tinted by device, so the reversed Disable order is visible:
# (column, first row, last row, colour). Rows follow CASCADE_STEPS, one set
# per input_select.cascade_model option; keep in sync.
GREEN, ORANGE, BLUE, PURPLE = "76, 175, 80", "255, 152, 0", "33, 150, 243", "156, 39, 176"
STEP_GROUPS = [
    (2, 1, 3, GREEN), (2, 4, 6, ORANGE), (2, 7, 7, BLUE), (2, 8, 9, PURPLE),
    (3, 1, 1, BLUE), (3, 2, 4, ORANGE), (3, 5, 7, GREEN), (3, 8, 9, PURPLE),
]
STEP_GROUPS_EXPORT_FIRST = [
    (2, 1, 3, GREEN), (2, 4, 4, BLUE), (2, 5, 7, ORANGE), (2, 8, 9, PURPLE),
    (3, 1, 3, ORANGE), (3, 4, 4, BLUE), (3, 5, 7, GREEN), (3, 8, 9, PURPLE),
]


def steps_css(groups):
    return "\n".join(
        f"tbody tr:nth-child(n+{first}):nth-child(-n+{last}) td:nth-child({col}) "
        f"{{ background: rgba({rgb}, 0.2); }}"
        for col, first, last, rgb in groups)


# card_mod renders the style as a template, so the colours follow the model
STEPS_CSS = ("table { border-collapse: collapse; }\n"
             "{% if 'Ex5.5->Bo' in states('input_select.cascade_model') %}\n" + steps_css(STEP_GROUPS_EXPORT_FIRST)
             + "\n{% else %}\n" + steps_css(STEP_GROUPS) + "\n{% endif %}")

# Both STATES tables list the states in the same order, so row N = the same
# state in each; tint whole rows (Morning Export, Max Solar, Evening Export, Idle).
STATE_COLOURS = ["255, 193, 7", "255, 87, 34", "233, 30, 99", "63, 81, 181"]
STATES_CSS = "table { border-collapse: collapse; }\n" + "\n".join(
    f"tbody tr:nth-child({n}) td {{ background: rgba({rgb}, 0.2); }}"
    for n, rgb in enumerate(STATE_COLOURS, 1))


def section(heading, icon, md, span=1, css=None):
    card = {"type": "markdown", "content": md}
    if css:
        card["card_mod"] = {"style": {"ha-markdown $": css}}
    return {"type": "grid", "column_span": span, "cards": [
        {"type": "heading", "heading": heading, "heading_style": "title", "icon": icon},
        card,
    ]}


view = {
    "type": "sections",
    "max_columns": 2,
    "title": "Guide",
    "path": "guide",
    "sections": [
        section("Каскад навантаження", "mdi:stairs", CASCADE_HOW),
        section("Порядок кроків", "mdi:format-list-numbered", CASCADE_STEPS, css=STEPS_CSS),
        section("Стани Deye", "mdi:clock-outline", STATES, css=STATES_CSS),
        section("Selling mode", "mdi:cash-sync", MODES),
        section("Бойлер і вентилятори", "mdi:water-boiler", BOILER_FANS),
    ],
}
def main():
    ws = websocket.create_connection("ws://localhost:8123/api/websocket", timeout=10)
    assert json.loads(ws.recv())["type"] == "auth_required"
    ws.send(json.dumps({"type": "auth", "access_token": TOKEN}))
    assert json.loads(ws.recv())["type"] == "auth_ok"

    def call(n, payload):
        ws.send(json.dumps({"id": n, **payload}))
        msg = json.loads(ws.recv())
        assert msg["success"], msg
        return msg["result"]

    config = call(1, {"type": "lovelace/config"})
    views = [v for v in config["views"] if v.get("path") != VIEW_PATH]
    i = next((n for n, v in enumerate(views) if v.get("path") == BEFORE), len(views))
    views.insert(i, view)
    config["views"] = views
    call(2, {"type": "lovelace/config/save", "config": config})
    print("saved:", [v.get("title") for v in views])


if __name__ == "__main__":
    main()
