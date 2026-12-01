[English](README.md) | **Български**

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
| `refresh_hours` | `6` | Минимум `3` |
| `window.days_ahead` | `35` | Колко дни напред се показват контести |
| `modes.include` | вижте `config.example.yaml` | Контестът остава, ако видовете му работа се пресичат с този списък (без значение главни/малки букви) |
| `bands.include` | вижте `config.example.yaml` | Контестът остава, ако обхватите му се пресичат с този списък |
| `exclude.name_patterns` | | Regex-и; съвпадащите контести отпадат преди каквато и да е заявка за детайли |
| `include.always` | | Regex-и; съвпадащите контести заобикалят изключенията и филтрите по вид работа/обхват (но не и времевия прозорец) |
| `tags.manual[].match` | | Regex върху името на контеста |
| `tags.manual[].label` | | Етикет, показван на страницата за контестите, съвпадащи с `match` |
| `display.timezone` | `Europe/Sofia` | Часова зона за показване |
| `display.title` | | Заглавие на страницата |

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
- `/status.json` статичен файл с времето на последното обновяване и броячи. Стойността `stale` в него
  е записана при обновяването, затова може да изостава от `/healthz`.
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

## 9. Източник и условия за ползване

Данните идват от [WA7BNM Contest Calendar](https://www.contestcalendar.com/) и се използват съгласно
неговите [Terms of Use](https://contestcalendar.com/terms.php). Публичната страница трябва винаги да
посочва източника. ICS feed-ът е само за лично ползване и никога не бива да се публикува като
публичен линк.

Направено с Worca на homelab-а.

## 10. Лиценз

MIT, вижте [LICENSE](LICENSE).
