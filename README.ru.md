# 1sell Connector SDK 0.1.1

[Лицензия MIT](LICENSE) · [English](README.md)

Клиент для разработчиков коннекторов на Python. Он работает с HTTP API ядра 1sell 0.1.37 и Connector API 1. SDK включает публичный клиент ядра `scripts/connector_client.py` из коммита `92cd27ac126aa07dce44a65444f30e900dd735bc`, позволяет передать свой HTTP-транспорт и добавляет обработку одного задания из очереди за вызов. Для работы нужны Python 3.10 или новее и HTTPX.

## Установка и локальная проверка

Для проверки используйте Python 3.11 и оболочку POSIX. Первая установка загружает зависимости. Тесты подставляют ответы HTTP, поэтому для них достаточно локальной копии репозитория.

```sh
git clone https://github.com/msrv-1sell/1sell-connector-sdk.git
cd 1sell-connector-sdk
python3.11 -m venv .venv
. .venv/bin/activate
python -m pip install httpx==0.28.1 .
python -I -m unittest discover -s tests -v
```

Для установки готового пакета скачайте wheel, исходный архив и файл `SHA256SUMS` из [выпуска v0.1.1](https://github.com/msrv-1sell/1sell-connector-sdk/releases/tag/v0.1.1) в одну пустую папку. В активном окружении выполните следующие команды.

```sh
sha256sum --check SHA256SUMS && python -m pip install ./onesell_connector_sdk-0.1.1-py3-none-any.whl
python -m pip check
```

## Обработка задания

Откройте `ConnectorClient(core_origin, job_key)` через `with` и вызовите `run_one(queue, handler, tenant=..., channel=..., job_type="pull_orders")`. Обработчик получает задание на время его аренды и возвращает небольшой JSON с результатом. Для временного сбоя используйте `JobRetry`, для некорректного задания — `JobRejected`. При неожиданном исключении аренда истечёт. Планирование повторов выполняет Core.

Сохраняйте результат операции со стабильным ключом идемпотентности до подтверждения успеха. После сбоя то же задание может прийти повторно. Выбирайте срок аренды с учётом времени выполнения обработчика.

| Маршрут Core | Действие |
| --- | --- |
| `GET /internal/v1/jobs` | Получить ожидающие задания и проверить привязку магазина и канала |
| `POST /internal/v1/jobs/{id}/ack` | Взять задание с уникальным ID захвата и ожидаемым номером попытки |
| `POST /internal/v1/jobs/{id}/result` | Передать результат с тем же ID захвата и номером попытки |

При потере ответа клиент повторяет запрос захвата или результата с прежним телом. Обычное обновление статуса отправляется один раз. Ответ 409 при захвате означает, что клиент пропускает это задание. Ответ 409 при записи результата возвращается вызывающему коду.

Для рабочего ядра используйте HTTPS. Стандартный транспорт проверяет TLS и отклоняет переадресации. Ключ очереди получает роль `connector:<channel>` для одного магазина. Для работы с данными выдайте отдельный ключ с минимальными правами на нужные операции. Клиент также поддерживает пакетную передачу данных, импорт и экспорт заказов и подписанные вебхуки. Задания в очередь ставит оператор.

Рабочий пример и инструкция по созданию своего канала доступны в [шаблоне коннектора 1sell](https://github.com/msrv-1sell/1sell-connector-template/blob/main/README.ru.md).

## Сборка без сети

Подготовьте Python 3.10 или новее и локальный каталог wheel с setuptools версии 77 или новее, HTTPX и их зависимостями. В `WHEELHOUSE` задайте абсолютный путь к этому каталогу, в `OUT` — абсолютный путь к результатам сборки. Выполните следующие команды из корня SDK.

```sh
umask 022
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-1797206400}"
python -m venv "$OUT/sdk-test"
"$OUT/sdk-test/bin/python" -m pip wheel --no-index --find-links "$WHEELHOUSE" \
  --no-deps --wheel-dir "$OUT/dist" .
"$OUT/sdk-test/bin/python" -m pip install --no-index --find-links "$WHEELHOUSE" \
  --find-links "$OUT/dist" onesell-connector-sdk==0.1.1
"$OUT/sdk-test/bin/python" -m pip check
"$OUT/sdk-test/bin/python" -m unittest discover -s tests -v
```

Для повторяемой сборки сохраняйте версии Python и зависимостей, права файлов и `SOURCE_DATE_EPOCH`. Чтобы собрать исходный архив, установите в сборочном окружении PyPA `build` и его зависимости из того же каталога. Затем выполните команду сборки.

```sh
PIP_NO_INDEX=1 PIP_FIND_LINKS="$WHEELHOUSE" python -m build --sdist --outdir "$OUT/dist"
```

Повторите сборку wheel из полученного архива. Проверьте наличие лицензии MIT в wheel и тестов в исходном архиве.
