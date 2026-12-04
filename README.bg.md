[English](README.md) | **Български**

[![CI](https://github.com/RBSotirov/lz-contest-calendar/actions/workflows/ci.yml/badge.svg)](https://github.com/RBSotirov/lz-contest-calendar/actions/workflows/ci.yml)

# lz-contest-calendar

## 1. Какво е и за кого

Филтриран календар на контестите за радиолюбители. Сервира публична двуезична страница (на български
и английски) и частен iCal feed, който можете да абонирате в календара си. В него влизат само
контестите, които съвпадат с вашите видове работа, обхвати и филтри по име.

Направен е за LZ3RBS (KN12ln) и работи на homelab, но всеки оператор може да си го пусне със свой
`config.yaml`.

- Спецификация: [SPEC.md](SPEC.md)
- Правила за агентите: [CLAUDE.md](CLAUDE.md)

## 2. WA7BNM Contest Calendar

Всички данни за контестите идват от [WA7BNM Contest Calendar](https://www.contestcalendar.com/) —
дългогодишния календар на радиолюбителските контести, който Bruce Horn, WA7BNM, поддържа. Проектът
го чете възпитано (обновяване най-много веднъж на няколко часа, кеширани отговори, User-Agent с
вашата позивна и URL за контакт) и посочва източника на публичната страница.

## 3. Бърз старт за друг оператор

```
git clone <url-of-this-repository>
cd lz-contest-calendar
cp config.example.yaml config.yaml
echo "ICS_TOKEN=$(openssl rand -hex 24)" > .env
```

Преди да пуснете каквото и да е, редактирайте `config.yaml`. `config.example.yaml` е пример за LZ
(в него е LZ3RBS), така че го нагласете за себе си:

- Попълнете `operator.callsign` и `operator.contact_url`. И двете са задължителни; влизат в
  User-Agent-а, който се праща към contestcalendar.com, затова трябва да идентифицират вас, а не
  примерния оператор. URL-ът за контакт трябва да е ASCII (за IDN използвайте punycode).
- Нагласете филтрите, `display.title` и часовата зона.
- По желание задайте `operator.qrz_url` и `display.links` за линковете в хедъра (само https) и
  `display.intro` за кратък текст под заглавието.

След това стартирайте услугата:

```
docker compose up -d --build
```

1. Отворете `http://<host>:8090/` за публичната страница.
2. Абонирайте се за `http://<host>:8090/<ICS_TOKEN>/contests.ics` в календара си (за лично ползване).

`config.yaml` и `.env` не се commit-ват и не бива никога да се commit-ват.

## 4. Справка за конфигурацията

### `config.yaml`

| Ключ | По подразбиране | Бележки |
| --- | --- | --- |
| `operator.callsign` | няма, задължителен | Вашата позивна; праща се в User-Agent-а |
| `operator.contact_url` | няма, задължителен | URL, на който WA7BNM може да се свърже с вас; праща се в User-Agent-а |
| `operator.qrz_url` | | По желание https линк в линковете на хедъра като `<callsign> в QRZ` |
| `refresh_hours` | `6` | Минимум `3` |
| `window.days_ahead` | `35` | Колко дни напред се показват контести |
| `modes.include` | вижте `config.example.yaml` | Контестът остава, ако видовете му работа се пресичат с този списък (без значение главни/малки букви) |
| `bands.include` | вижте `config.example.yaml` | Контестът остава, ако обхватите му се пресичат с този списък |
| `exclude.name_patterns` | | Regex-и; съвпадащите контести отпадат преди каквато и да е заявка за детайли |
| `include.always` | | Regex-и; съвпадащите контести заобикалят изключенията и филтрите по вид работа/обхват (но не и времевия прозорец) |
| `tags.manual[].match` | | Regex върху името на контеста |
| `tags.manual[].label` | | Етикет, показван на страницата за контестите, съвпадащи с `match` |
| `display.timezone` | `Europe/Sofia` | Часовата зона на сайта; посетителите по подразбиране виждат своята зона и могат да превключат към тази |
| `display.title` | | Заглавие на страницата |
| `display.intro.en` | | По желание кратък обикновен текст под заглавието; задължителен, когато `display.intro` е зададен, и резервен, когато липсва `bg` |
| `display.intro.bg` | | По желание текст на български; на тесни екрани се показва само първото изречение |
| `display.links[].url` | | По желание линкове в хедъра по ред, след WA7BNM и QRZ; само https, отварят се в нов таб |
| `display.links[].label.{bg,en}` | | Текст на линка по език; `en` е задължителен и е резервен, когато липсва `bg` |

Допълнителният текст изглежда така (текстът `en` е задължителен, `bg` се връща към него):

```
display:
  intro:                  # optional short text under the title; plain text only, bg falls back to en
    en: "A calendar of ham radio contests for the next 5 weeks. For all radio amateurs who take part in contests or simply want to know what's on the air. For each contest: start and end times (local and UTC), modes, bands and a link to the rules, plus one-click adding to your calendar. Data comes from the WA7BNM Contest Calendar and is updated automatically, plus local BFRA and club contests."
    bg: "Календар на радиолюбителските контести за следващите 5 седмици. За всички радиолюбители, които участват в контести или просто искат да знаят какво има в ефира. За всеки контест: кога започва и свършва (местно време и UTC), видове работа, обхвати и линк към правилата, с възможност да го добавиш в календара си. Данните идват от WA7BNM Contest Calendar и се обновяват автоматично, плюс местни контести на БФРЛ и клубовете."
```

Класът по мощност (QRP, low power) липсва в изходните данни, затова не се отгатва; ползвайте
`tags.manual`, за да си етикетирате контестите сами. Точните правила за филтриране са в
[SPEC.md](SPEC.md).

### Променливи на средата

| Променлива | По подразбиране | Бележки |
| --- | --- | --- |
| `ICS_TOKEN` | няма, задължителна | 32+ знака от `[A-Za-z0-9_-]`; стои само в `.env` |
| `OUTPUT_DIR` | `/data/public` | |
| `CACHE_DIR` | `/data/cache` | |
| `PORT` | `8090` | |
| `TZ` | | часова зона на контейнера |
| `CONFIG_FILE` | `/config/config.yaml` | добавена за локална разработка |

## 5. Endpoints

- `/` публична страница (bg), `/en/` публична страница (en). Докато първото обновяване не приключи,
  отговарят с `503` и `Retry-After: 60` и страница „първото обновяване е в ход“. `/en` без наклонена
  черта пренасочва към `/en/`.
- `/<ICS_TOKEN>/contests.ics` частен ICS feed.
- `/favicon.svg`, `/favicon.ico` и `/robots.txt` (разрешава всичко) се сервират от кода, а не от изходната директория.
- `/status.json` статичен файл с времето на последното обновяване и броячи. Стойността `stale` в него
  е записана при обновяването, затова може да изостава от `/healthz`. В него има и `warnings`, например прескочен запис от
  `data/extra_contests.yaml`.
- `/healthz` отговаря `200`, когато данните са свежи, и `503`, когато са остарели. Остарели значи, че
  последното успешно обновяване е по-старо от 2 × `refresh_hours`. Преди първия успех гратисният
  период се брои от стартирането на процеса. Затова след рестарт след дълъг престой `/healthz` е `503`,
  докато първото обновяване не успее. Docker `HEALTHCHECK` прави контейнера `unhealthy` при `503`.
  `/healthz` е `503` и когато `status.json` липсва, не може да се прочете или е повреден.
- Страницата за първото стартиране стои, докато първото обновяване не успее (например когато
  contestcalendar.com е недостъпен); вижте лога на контейнера.

## 6. Разработка и тестове

Тестовете работят офлайн; никога не излизат в мрежата.

Локално:

```
pip install -e ".[test,lint]"      # or: pip install -r requirements-dev.txt
pytest
ruff check .
ruff format --check .
```

В контейнер (услугата `lzcc-test` е в compose профила `test` и работи без мрежа; достатъчно е да я
посочите в `docker compose run`, за да бъде избрана). `docker compose` иска да има `.env` (вижте
раздел 3); иначе ползвайте пътя с `docker build --target test` по-долу:

```
docker compose run --rm --build lzcc-test
docker compose run --rm lzcc-test ruff check .
docker compose run --rm lzcc-test ruff format --check .
```

Или без compose:

```
docker build --target test -t lzcc-test .
docker run --rm --network none lzcc-test
```

## 7. Обновяване на зависимостите (lock файлове)

`requirements.txt` и `requirements-dev.txt` са lock файлове с хешове във формата на pip-tools,
генерирани от `pyproject.toml`. Image-ът ги инсталира с обикновен `pip --require-hashes`, така че не
му трябва допълнителен инструмент. Генерирайте ги наново с [uv](https://docs.astral.sh/uv/):

```
uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes -o requirements.txt
uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes --extra test --extra lint -c requirements.txt -o requirements-dev.txt
```

Без локален Python или uv:

```
docker run --rm -v "$PWD":/src -w /src python:3.12-slim sh -c "pip install uv && \
  uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes -o requirements.txt && \
  uv pip compile pyproject.toml --universal --python-version 3.12 --generate-hashes --extra test --extra lint -c requirements.txt -o requirements-dev.txt"
```

`pip-compile` дава равностоен резултат само под Python 3.12, защото не е universal.

След обновяване пребилдете image-а и пуснете тестовете (раздел 6).

## 8. Преминаване от 1.0

Промени в 1.1, които се виждат при deploy:

1. В `config.yaml` трябва да се добавят `operator.callsign` и `operator.contact_url`. Без тях услугата
   излиза с код 2 и `error: config: operator.… is required`; контейнерът влиза в цикъл от рестарти.
2. User-Agent-ът става `lz-contest-calendar/1.1.0 (<callsign>; +<contact_url>)`.
3. `/healthz` връща `503` (контейнерът е `unhealthy`), когато последният успех е по-стар от
   2 × `refresh_hours`, включително веднага след рестарт след дълъг престой, докато първото
   обновяване не успее. Повреден `status.json` вече дава `503` вместо `200`.
4. Тялото на отговора от `/healthz` и `status.json` получават полето `stale`.
5. Преди първото обновяване `/` и `/en/` отговарят с `503` и `Retry-After: 60` (преди беше `404`);
   `/en` пренасочва към `/en/`.
6. Image-ът се билдва от target-а `runtime` и вече не съдържа pytest. Ползвайте
   `docker compose run --rm lzcc-test`, а не `docker compose run --rm lzcc pytest`.
7. Пребилдете с `docker compose up -d --build`. Версиите на зависимостите вече са фиксирани от lock
   файловете.

От 1.1 нататък: не се иска промяна в `config.yaml`, `operator.qrz_url` и `display.links` са по
желание. Пребилдете image-а (`docker compose up -d --build`), за да съдържа
`data/extra_contests.yaml`. `status.json` и тялото на `/healthz` получават `warnings` и
`counts.extra_loaded` / `counts.extra_included`.

## 9. Добавяне на местен контест

Контестите, които WA7BNM не изброява (например на БФРЛ), се поддържат ръчно в
`data/extra_contests.yaml`. За да добавите такъв, отворете pull request:

1. Добавете запис в `data/extra_contests.yaml`, например:

```
- name: Example Local Contest
  organizer: Radio Club Example (LZ0XXX)
  start: "2027-01-30T15:30+02:00"       # ISO 8601 with a UTC offset; LZT is +02:00 winter, +03:00 summer
  end: "2027-01-30T18:30+02:00"
  source_url: https://example.org/lz    # required: where the date was confirmed (https)
  modes: [CW, SSB]                      # optional
  bands: [80m]                          # optional
  rules_url: https://example.org/rules  # optional (https)
  log_deadline: 48h                     # optional: 48h or 7d after the end
  notes: Free text shown on the card.   # optional
```

2. Само потвърдени бъдещи дати и винаги със `source_url` (страницата, която потвърждава датата). Без
   заместители и без записи от минали години: запис, който вече е приключил, се прескача, а такъв
   след повече от 400 дни се отхвърля като вероятно грешна година. `start` и `end` трябва да имат
   UTC отместване. Пропуснете `modes` или `bands`, когато източникът не ги дава; контестът тогава се
   показва като непълен.
3. Пуснете `pytest`, `ruff check .` и `ruff format --check .` (вижте раздел 6). Реалистичните
   тестови данни са в `tests/fixtures/extra_contests_sample.yaml`, никога в `data/`.

Подбраните контести заобикалят филтрите по вид работа и обхват, но спазват `window.days_ahead` и
`exclude.name_patterns`, получават етикета `LZ` и показват организатора. Ако WA7BNM изброява същия
контест (същото начало, същото име без значение главни/малки букви и пунктуация), остава записът от
WA7BNM и към него се добавят само `notes`. Повреден запис се прескача с предупреждение в лога и в
`status.json`; той никога не спира услугата.

## 10. Източник и условия за ползване

Данните идват от [WA7BNM Contest Calendar](https://www.contestcalendar.com/) и се използват съгласно
неговите [Terms of Use](https://contestcalendar.com/terms.php). Публичната страница трябва винаги да
посочва източника. ICS feed-ът е само за лично ползване и никога не бива да се публикува като
публичен линк.

Направено с Worca на homelab-а.

## 11. Лиценз

MIT, вижте [LICENSE](LICENSE).
