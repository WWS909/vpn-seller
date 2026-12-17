# Проверка Android-примера — 17 декабря 2026

## Выполнено

* Все Kotlin-файлы `app/src/main` и `app/src/test` скомпилированы настоящим Kotlin
  compiler **2.1.20** с **Android SDK 35 android.jar**, `-jvm-target 17`.
  Результат: **exit 0**. Хост: OpenJDK runtime **21.0.13.1**.
* Выполнены `ProtocolTest` и `FuraiAuthTest` через **JUnit 4.13.2**.
  Результат: **21 tests, 0 failures**, exit 0.
* В сетевых тестах применяется локальный in-memory `MobileApi`; обращения к рабочему
  FURAI, Telegram и другим внешним API не выполнялись.

Проверены S256 по контрольному вектору RFC 7636, допустимые origin/Telegram-ссылки,
отсутствие verifier в handoff, одноразовый обмен, TTL и polling interval, `409` и `429`,
один refresh при 20 параллельных запросах профиля, потерянный ответ refresh/exchange,
ошибка сохранения нового refresh, logout без сети, logout без сохранённой сессии,
self-revoke и сохранение сессии при `503` загрузки подписки.

Компиляция дала два ожидаемых предупреждения о `systemWindowInsetTop` и
`systemWindowInsetBottom` в небольшом UI-примере: API сохранён для поддержки
Android 8–10. Ошибок компиляции нет.

## Как выполнялась проверка

Временный каталог вне репозитория содержал официальные артефакты Kotlin compiler,
Android platform 35, kotlin-stdlib, coroutines core/android, OkHttp, Okio, JUnit,
Hamcrest и JVM org.json. Эти инструменты и скомпилированные `.class` не входят
в поставку исходников. Схема фактически выполненных команд:

```bash
java -cp '<compiler jars>' org.jetbrains.kotlin.cli.jvm.K2JVMCompiler \
  -no-stdlib -no-reflect -jvm-target 17 \
  -classpath '<Android SDK 35 android.jar and pinned runtime/test jars>' \
  -d '<temporary classes directory>' \
  <all Kotlin sources from app/src/main and app/src/test>

java -cp '<classes and pinned runtime/test jars; without android.jar>' \
  org.junit.runner.JUnitCore \
  cfd.furai.authsample.ProtocolTest \
  cfd.furai.authsample.FuraiAuthTest
```

Наблюдавшийся итог тестов:

```text
JUnit version 4.13.2
.....................
Time: 0.184

OK (21 tests)
```

## Границы проверки

**Gradle-сборка APK, Android Lint, запуск на телефоне/эмуляторе и фактическая работа
Android Keystore здесь не проверялись.** Компиляция всех Kotlin-исходников с SDK
и JVM-тесты не заменяют эти проверки. `AndroidManifest.xml` и Gradle-проект
подготовлены для обычной сборки через включённый wrapper:

```bash
./gradlew :app:testDebugUnitTest :app:assembleDebug
```

Для проверки перед интеграцией: тестовый HTTPS backend и отдельный Telegram-бот;
поворот/пересоздание Activity при refresh; остановка процесса и повторный вход;
повреждение/удаление ciphertext; восстановление телефона из backup;
нормальный logout и отзыв через `/mobile_sessions`; ошибки сети во время выдачи
токенов; передача полученной подписки валидатору реального VPN-ядра.

Это не готовый APK и не результат внешнего аудита безопасности.
