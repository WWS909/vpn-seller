# Как внести изменения

[English](#english)

1. Подготовьте окружение по [руководству](docs/guide.md#разработка). Для проверки используйте тестовые данные.
2. Добавьте тест для нового поведения, обновите русские и английские тексты интерфейса и описания изменений.
3. Запустите `python -m pytest`. Для проверки интерфейса укажите путь к Chromium в `CHROME_PATH`.
4. Перед отправкой проверьте состав изменений. Исключите ключи, токены, базы данных и настройки конкретного магазина.

Порядок сообщения об уязвимостях описан в [SECURITY.md](SECURITY.md).

## English

1. Follow the [development guide](docs/guide.en.md#development) and use test data.
2. Add regression coverage. Update the Russian and English interface text and changelogs.
3. Run `python -m pytest`. Set `CHROME_PATH` to a Chromium executable to run browser tests.
4. Review the changes and exclude credentials, databases and per-store configuration.

Read the [security policy](SECURITY.md) before reporting vulnerabilities.
