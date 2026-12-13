<div align="center">

**Русский** · [English](README.en.md)　|　[Установка](#установка) · [Галерея](#галерея) · [Руководство](docs/guide.md) · [Что нового](CHANGELOG.md)

</div>

<a href="docs/gallery/cover-ru.png"><img src="docs/gallery/cover-ru.png" alt="VPN Seller · Магазин в Telegram и панель владельца"></a>

# VPN Seller

**Запустите магазин VPN-подписок в своём Telegram-боте.** Покупатель выбирает тариф, оплачивает его и получает одну ссылку для всех доступных локаций. Когда вы добавите сервер, клиенту достаточно обновить подписку в VPN-приложении.

Владелец открывает панель в браузере или прямо в Telegram. Магазин, база данных и настройки оформления остаются на вашем сервере.

## Установка

Подготовьте VPS с Ubuntu или Debian и создайте бота в [@BotFather](https://t.me/BotFather). Для знакомства можно использовать временный адрес. Для постоянного магазина нужен стабильный адрес.

Скачайте [архив проекта](https://github.com/WWS909/vpn-seller/archive/refs/heads/main.zip) и распакуйте на чистом сервере. Из папки с проектом запустите установщик.

```bash
sudo bash install.sh
```

1. Укажите токен бота, Telegram ID владельца, адрес, пароль, валюту и базу данных.
2. Откройте панель по адресу, который покажет установщик. В разделе **Запуск** добавьте сервер, тариф и способ оплаты.
3. Откройте бота с тестовой учётной записи. Проверьте покупку и импорт подписки на устройстве.

**Выбор сервера.** Подключите [VPN Seller Node](docs/node.md) или существующую панель [3x-ui](docs/guide.md#серверы-3x-ui), [Marzban](docs/guide.md#серверы-marzban) или [Remnawave](docs/guide.md#серверы-remnawave). В одном магазине можно использовать несколько типов серверов.

## Галерея

### Что видит покупатель

<p align="center">
<a href="docs/gallery/home-ru.png"><img src="docs/gallery/home-ru.png" width="32%" alt="Главная страница подписки"></a>
<a href="docs/gallery/locs-ru.png"><img src="docs/gallery/locs-ru.png" width="32%" alt="Карта локаций"></a>
<a href="docs/gallery/sub-ru.png"><img src="docs/gallery/sub-ru.png" width="32%" alt="Выбор срока и тарифов"></a>
</p>

На главном экране видны срок, устройства и скидка. На карте можно найти страну и добавить её в избранное. При продлении клиент видит итоговую цену и новую дату окончания до оплаты.

### Как работает владелец

<a href="docs/gallery/network-ru.png"><img src="docs/gallery/network-ru.png" alt="Сеть и трафик по локациям"></a>

- **Сервер перегружен.** Выберите локацию, посмотрите почасовой пик и откройте список клиентов с наибольшим расходом трафика.
- **Нужно продлить доступ группе.** Отметьте до 100 клиентов и проверьте новые даты. Если сервер недоступен, повторите синхронизацию через журнал операций.
- **Клиент оплатил, но не получил доступ.** Из обзора откройте очередь выдачи, проверьте ошибку и повторите выдачу без нового заказа.

<details>
<summary>Продажи, тарифы и средний чек</summary>

<a href="docs/gallery/overview-ru.png"><img src="docs/gallery/overview-ru.png" alt="Продажи, активные подписки и загрузка серверов"></a>

</details>

<details>
<summary>Панель на телефоне и массовые действия</summary>

<p align="center">
<a href="docs/gallery/stats-ru.png"><img src="docs/gallery/stats-ru.png" width="32%" alt="Обзор на телефоне"></a>
<a href="docs/gallery/nodes-ru.png"><img src="docs/gallery/nodes-ru.png" width="32%" alt="Мониторинг с телефона"></a>
<a href="docs/gallery/batch-ru.png"><img src="docs/gallery/batch-ru.png" width="32%" alt="Проверка массового продления"></a>
</p>

</details>

<details>
<summary>Устройства, лояльность и продление</summary>

<p align="center">
<a href="docs/gallery/devs-ru.png"><img src="docs/gallery/devs-ru.png" width="32%" alt="Подключённые устройства"></a>
<a href="docs/gallery/loyalty-ru.png"><img src="docs/gallery/loyalty-ru.png" width="32%" alt="Уровни и скидки"></a>
<a href="docs/gallery/sub-ru.png"><img src="docs/gallery/sub-ru.png" width="32%" alt="Выбор срока и тарифов"></a>
</p>

</details>

### Оформление магазина

<a href="docs/gallery/look-ru.png"><img src="docs/gallery/look-ru.png" alt="Конструктор тем с предпросмотром"></a>

Выберите готовый стиль или загрузите тему в JSON. В редакторе есть задание для ИИ и предпросмотр для разных состояний подписки. Тему можно передать другому магазину без токенов и платёжных настроек.

*На скриншотах показан тестовый магазин. Нажмите на изображение, чтобы открыть его в полном размере.*

## Руководство

| Задача | Где посмотреть |
| --- | --- |
| Настроить оплату, пробный период и скидки | [Способы оплаты](docs/guide.md#платёжные-системы) · [Клиенты и тарифы](docs/guide.md#работа-с-клиентами-и-серверами) |
| Выдать доступ вручную или разделить локации | [Выдача подписки](docs/guide.md#выдача-доступа-и-массовые-действия) · [Группы доступа](docs/guide.md#сеть-и-группы-доступа) |
| Настроить витрину и помощь клиентам | [Темы из файла](docs/guide.md#темы-из-файла) · [Поддержка](docs/guide.md#поддержка-в-боте) |
| Обслуживать магазин | [Резервные копии](docs/guide.md#резервные-копии) · [Обновление](docs/guide.md#обновление) · [Безопасность](SECURITY.md) |

Python 3.12 · FastAPI · SQLite или PostgreSQL · Docker Compose

[Вклад в проект](CONTRIBUTING.md) · [Лицензия MIT](LICENSE)
