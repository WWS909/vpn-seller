# FURAI · Android-кабинет 0.2.0

Самостоятельный пример Android-клиента для `/api/mobile` в VPN Seller 1.2.0.
Показывает вход, профиль/лояльность, получение подписки, список и отзыв сессий.
Это пример интеграции авторизации; VPN-ядро, `VpnService`, платежи и основной интерфейс
FURAI сюда не входят. Никакие ключи бота или сервера в APK не встраиваются.

## Как собрать и попробовать

Требования: JDK 17, Android SDK 35 / Build Tools 35.0.0. Проект фиксирует
Gradle 8.11.1, Android Gradle Plugin 8.9.2, Kotlin 2.1.20, coroutines 1.10.2,
OkHttp 4.12.0. Wrapper включён; SHA-256 дистрибутива Gradle закреплён в properties.

1. Откройте эту директорию в Android Studio или укажите путь SDK в локальном
   `local.properties`: `sdk.dir=/absolute/path/to/android-sdk`.
2. Задайте HTTPS-адрес стенда параметром сборки `-PfuraiOrigin`. По умолчанию используется
   `https://furai.cfd/`. Наличие обновлений на этом сервере не проверялось.
3. На стенде включите `MOBILE_AUTH_ENABLED=1`, настройте `PUBLIC_URL`, `BOT_TOKEN`
   и существующий webhook бота. Для испытаний используйте отдельного тестового бота:
   регистрация webhook того же бота на другом стенде переключила бы его с рабочего сервера.
4. Выполните из этой директории:

   ```bash
   ./gradlew -PfuraiOrigin=https://shop.example.org/ :app:testDebugUnitTest :app:lintDebug :app:assembleDebug
   ```

5. Установите debug APK на тестовый телефон API 26+, откройте приложение и нажмите
   «Войти через Telegram». Сравните восемь цифр на экране с кодом в боте.
   При совпадении подтвердите вход и вернитесь в приложение.
6. После возврата из Telegram приложение проверит вход до трёх раз с учётом
   интервала сервера. Можно также нажать «Проверить вход». В фоне проверок нет.
7. В разделе «Устройства» проверка выдачи настроек после подтверждения может занять
   место в тарифе. На экране отображается только результат. В разделе «Сеансы»
   можно завершить выбранный вход или все сразу. Ранее выданные VPN-ключи при этом
   остаются действительными. Для смены ключей откройте Mini App.

Минимальный вызов из другого Android-интерфейса:

```kotlin
val auth = (application as FuraiExampleApplication).auth // один экземпляр на процесс
val prompt = auth.beginLogin("FURAI Android")
// Сначала показать prompt.verificationCode, затем открыть prompt.telegramUrl через ACTION_VIEW.
// После явного подтверждения в Telegram:
when (val result = auth.checkLogin()) {
    LoginCheck.SignedIn -> {
        val profile = auth.profile()       // plan, loyalty, traffic, devices, ...
        val subscription = auth.subscription()
        // Передать subscription валидатору VPN-ядра, затем атомарно заменить профиль.
    }
    is LoginCheck.Pending -> {
        // Следующая проверка разрешена через result.retryInSeconds.
    }
}
```

Этот фрагмент запускается в coroutine, как в `MainActivity`. Не копируйте verifier,
токены или subscription в `Intent`, URL, `Bundle`, логи, аналитику и clipboard.

## Что делает клиент для безопасности

* Генерирует новый случайный 256-битный `code_verifier` на каждую попытку и передаёт
  при старте только SHA-256/S256. Verifier хранится в объекте приложения в памяти.
  Завершение процесса означает новый вход; восстановление попытки из `savedInstanceState`
  или backup не предусмотрено.
* Проверяет HTTPS origin API, запрещает redirects и передаёт авторизацию только на
  константные `/api/mobile/*` пути. Telegram-ссылка проверяется отдельно: ровно
  `https://t.me/<bot>?start=furai_<login_id>`. Вернуться нужно вручную, поэтому токен
  не передаётся через перехватываемую custom scheme.
* Отключает сетевые автоповторы. Все JSON POST имеют `RequestBody.isOneShot() = true`;
  это дополняет `retryOnConnectionFailure(false)` и исключает повтор consuming POST
  после HTTP 408/503 внутри OkHttp.
* Хранит access token только в памяти. Refresh token шифруется AES-256-GCM с новым
  IV; неэкспортируемый AES-ключ находится в Android Keystore. В `noBackupFilesDir`
  записывается только ciphertext. `AtomicFile` и mutex защищают запись следующего
  refresh token. В AAD входят package name и серверный origin, а alias/file name
  разделены по origin. Изменение origin не переносит токен на другой сервер.
* Сериализует refresh через один mutex. Успешная замена refresh сначала записывается
  на диск, и только после этого новый access становится доступен остальным запросам.
  Операция обмена/refresh ограничена timeout и завершается в `NonCancellable`, чтобы
  смена Activity не оставила старый refresh после уже успешной серверной ротации.
* Сохраняет случайный UUID установки отдельно от токенов в `noBackupFilesDir`.
  Это не Android ID, IMEI, серийный номер и не аппаратная аттестация. Сервер связывает
  сессию с производным HWID; заголовок `X-HWID` приложение не выбирает при подписке.
* Очищает сессию после отказа авторизации или неопределённого результата refresh.
  Повтор старого refresh опасен, поскольку сервер отзывает всю его семью при replay.
  Потерянный ответ exchange также требует новой попытки входа.
* Учитывает `429`/`Retry-After` без удаления действующей сессии. Backend гарантирует
  такой отказ до consuming операции. `409 session_limit_reached` сохраняет попытку:
  можно отправить `/mobile_sessions` боту FURAI, отозвать старую сессию и проверить
  вход до истечения TTL. Отзыв доступен также в этом примере на другом вошедшем устройстве.
* При `503` получения VPN-подписки сохраняет авторизацию. Рабочая конфигурация должна
  оставаться у VPN-ядра до успешной проверки новой. Этот пример её не записывает,
  поэтому не может затереть прежний профиль пустым или ошибочным ответом.
* Logout удаляет локальные токены в любом случае. Если сервер не ответил, интерфейс
  прямо сообщает, что удалённый отзыв не подтверждён. Пустой локальный store не выдаётся
  за выполненный серверный отзыв.

Встроенные массивы с plaintext по возможности обнуляются после шифрования, но строки
JVM нельзя гарантированно стереть из памяти. Android Keystore снижает риск извлечения
ключа; он не делает безопасным уже скомпрометированный процесс приложения. Для
приложения с несколькими Android-процессами нужен единый владелец сессии через IPC:
mutex этого примера работает в пределах одного процесса.

## Поведение при ошибках

| Ситуация | Действие клиента |
| --- | --- |
| `202` обмена | Оставить попытку и дождаться следующего разрешённого запроса |
| `429` | Соблюсти `Retry-After`; grant/refresh ещё не погашен |
| `409` обмена | Освободить сессию через `/mobile_sessions` в боте; повторить до TTL |
| `401`, `403`, `410` обмена | Закрыть попытку; предложить новый вход |
| Потерянный ответ обмена | Новый вход; не повторять прежний exchange |
| Потерянный ответ refresh / ошибка записи его результата | Удалить локальную сессию, снова войти |
| `401` защищённого GET | Один refresh и один повтор безопасного GET |
| `503` подписки | Сохранить сессию и текущий VPN-профиль |
| Logout без сети | Локальный выход; отозвать удалённую сессию через `/mobile_sessions` в боте |

## Файлы

* `Protocol.kt`: PKCE, ограничения адресов, модели без вывода секретов через `toString`.
* `MobileApi.kt`: HTTPS transport, one-shot POST и ограниченный размер ответа.
* `FuraiAuth.kt`: обмен, refresh, profile/subscription, управление сессиями.
* `KeystoreCredentialStore.kt`: AES-GCM, Keystore и атомарное хранение.
* `MainActivity.kt`: вход, обновление данных и навигация.
* `Account.kt` и `AccountViews.kt` — данные и экраны кабинета на русском и английском.
* `app/src/test/...`: JVM-тесты протокола и жизненного цикла сессий.
* `VALIDATION.md`: что фактически проверено при подготовке прототипа.

## Официальные источники

* [RFC 7636: S256 и verifier](https://www.rfc-editor.org/rfc/rfc7636)
* [Telegram deep linking](https://core.telegram.org/bots/features#deep-linking)
* [Android Keystore](https://developer.android.com/privacy-and-security/keystore)
* [AtomicFile и требование взаимного исключения](https://developer.android.com/reference/android/util/AtomicFile)
* [Совместимость AGP 8.9 / Gradle 8.11.1 / SDK 35 / JDK 17](https://developer.android.com/build/releases/agp-8-9-0-release-notes)
* [Опубликованные исходники OkHttp 4.12](https://repo.maven.apache.org/maven2/com/squareup/okhttp3/okhttp/4.12.0/okhttp-4.12.0-sources.jar):
  `okhttp3/internal/http/RetryAndFollowUpInterceptor.kt` и `okhttp3/RequestBody.kt`
* [Исходники wrapper Gradle 8.11.1](https://github.com/gradle/gradle/tree/v8.11.1/gradle/wrapper)

Это собственный Telegram-протокол с S256, не заявление о совместимости с OAuth/OIDC.
Сравнение кода и явное подтверждение уменьшают риск ошибочного входа; пользователь
по-прежнему должен отклонять чужие просьбы подтвердить вход.
