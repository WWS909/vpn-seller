# Android app distribution / APK в Telegram

Владелец (`ADMIN_TELEGRAM_IDS`) может активировать уже подписанный APK. Сам магазин не собирает APK, не проверяет его подпись и не читает содержимое файла. Ключ подписи никогда не нужен боту.

1. Подготовьте APK, подписанный тем же оригинальным ключом, что и ранее установленные версии. Проверьте обновление поверх старого приложения сами.
2. В личном чате с ботом отправьте его **как документ** с подписью `/apk_publish 0.8.0` (подставьте фактическую версию). Файл должен называться `*.apk` и быть не больше 50 МиБ. Бот сохраняет только Telegram `file_id`, название и размер. Обычная отправка файла без команды ничего не публикует.
3. Команда `/android_app` выдаёт файл по запросу клиента. Кнопка скачивания появится в Mini App и приветствии бота. Бот не делает массовую рассылку.
4. Если нужен резервный вариант, в **Настройки → Приложение Android** сохраните номер той же версии и публичную HTTPS-ссылку на ваш официальный `*.apk` без параметров или токенов. Ссылка не проверяется и не скачивается сервером. При смене номера версии старый Telegram-файл не используется.
5. Для отключения выполните `/apk_off` или нажмите «Отключить скачивание» в настройках. После смены бота загрузите файл заново: Telegram `file_id` принадлежит только тому боту, который получил документ.

В карточке «Приложение Android» показываются состояние документа в текущем боте, наличие кнопки Mini App и HTTPS-ссылки. «Обновить статус» не сбрасывает несохранённую версию и ссылку. При временной ошибке получения имени бота команда `/android_app` может работать раньше, чем появится кнопка; фоновая задача повторит запрос. «Проверить в боте» открывает именно текущую выдачу. Ни один статус не подтверждает подпись или доставку APK.

Owner-only: send the already signed APK as a document to your bot, with caption `/apk_publish 0.8.0` (your real version). Users request it via `/android_app`. The owner may also configure a public HTTPS APK URL in Settings as a fallback. `/apk_off` disables delivery. Files are not downloaded, inspected, signed or executed by the shop. Never send the signing key. The Settings card distinguishes registered documents, bot identity, Mini App configuration and HTTPS fallback; refresh preserves unsaved fields. Check the actual file through the bot.
